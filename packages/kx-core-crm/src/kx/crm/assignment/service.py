"""Deal assignment (the SRS §9, §3, §24; D5).

0. When (27 Dec, Hamthan): at the buyer's first message, without telling anyone (`assign_quietly`), so every
   chat, "even hi", has its salesperson in the Visitors list. They are told once there is a name, a product
   or a contact detail (`alert_when_known`); by then we may know the buyer or their language, so rules 2 and
   6 are looked at again before the first alert, and once more when the deal qualifies.
1. Default: round-robin across active salespersons.
2. Optional rules (setting `assignment.rules`, off by default), checked in the order listed: the
   salesperson's languages contain the buyer's language; their countries contain the delivery country;
   their categories contain the product category. Each rule narrows the pool; a rule nobody matches is
   skipped. If several match, round-robin among them.
3. Away or holiday: an away salesperson is skipped, their backup takes their place; if nobody is left the
   deal goes to the manager (§24 "Several salespersons are away -> deals go to backups; if none, to the
   manager").
4. Reassign: the manager or MD can reassign any deal; both salespersons are notified, the timeline records it.
5. MD takeover: the MD takes the deal (the AI pauses, approvals go to the MD, the salesperson is read-only)
   and hands it back.
6. Returning customer: goes to the salesperson who handled their last deal, if that person is active.

Round-robin is atomic: one transaction-level advisory lock serialises assignments, then the chosen user's
`round_robin_seq` takes the next value of `crm.assignment_seq`, so concurrent assignments never pick the
same "next" salesperson twice.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.auth import Principal, Role
from kx.core.db import get_or_404
from kx.core.errors import Forbidden, RuleViolation
from kx.core.event_payloads import DealAssigned, StaffContact
from kx.core.logging import get_logger
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import AssignmentRule
from kx.crm.approvals import api as approvals
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import AuditEvent, Contact, Deal, DealRequirement, Product, User

log = get_logger(__name__)
Reason = Literal[
    "round_robin", "rule", "returning_customer", "backup", "manager", "reassigned", "takeover", "hand_back"
]
_LOCK: Final = "crm.assignment"
_CLOSED: Final = ("WON", "LOST")
_PEOPLE: Final = ("sales", "manager", "md")


# ---------------------------------------------------------------- pure selection (unit-tested)
@dataclass(frozen=True, slots=True)
class Candidate:
    user_id: uuid.UUID
    languages: frozenset[str] = frozenset()
    countries: frozenset[str] = frozenset()
    categories: frozenset[str] = frozenset()
    is_away: bool = False
    backup_id: uuid.UUID | None = None
    seq: int | None = None  # last round-robin turn (None = never assigned)


@dataclass(frozen=True, slots=True)
class BuyerFacts:
    language: str | None = None
    country: str | None = None
    category: str | None = None


def _matches(c: Candidate, rule: AssignmentRule, b: BuyerFacts) -> bool:
    match rule:
        case "language":
            return b.language is not None and b.language.split("-")[0].lower() in c.languages
        case "country":
            return b.country is not None and b.country.upper() in c.countries
        case "category":
            return b.category is not None and b.category in c.categories


def rule_pool(
    candidates: Sequence[Candidate], buyer: BuyerFacts, rules: Iterable[AssignmentRule]
) -> list[Candidate]:
    """§9.2: narrow by each listed rule in order; a rule nobody matches does not empty the pool."""
    pool = list(candidates)
    for rule in rules:
        matched = [c for c in pool if _matches(c, rule, buyer)]
        if matched:
            pool = matched
    return pool


def available(pool: Sequence[Candidate], everyone: dict[uuid.UUID, Candidate]) -> list[Candidate]:
    """§9.3: away salespersons are replaced by their backup (if the backup is there and not away)."""
    out: dict[uuid.UUID, Candidate] = {}
    for c in pool:
        if not c.is_away:
            out.setdefault(c.user_id, c)
        elif c.backup_id is not None and (b := everyone.get(c.backup_id)) is not None and not b.is_away:
            out.setdefault(b.user_id, b)
    return list(out.values())


def next_in_turn(pool: Sequence[Candidate]) -> Candidate | None:
    """Round-robin: whoever had the last turn longest ago (never-assigned first; ties by id)."""
    if not pool:
        return None
    return min(pool, key=lambda c: (c.seq is not None, c.seq or 0, c.user_id))


def choose(
    candidates: Sequence[Candidate], buyer: BuyerFacts, rules: Iterable[AssignmentRule]
) -> tuple[Candidate | None, bool]:
    """The salesperson for a new deal (None = the manager) and whether a rule decided it."""
    everyone = {c.user_id: c for c in candidates}
    rules = tuple(rules)
    pool = rule_pool(candidates, buyer, rules)
    narrowed = len(pool) < len(candidates) and bool(rules)
    return next_in_turn(available(pool, everyone)), narrowed


# ---------------------------------------------------------------- database
def _candidate(u: User) -> Candidate:
    return Candidate(
        user_id=u.id,
        languages=frozenset(x.lower() for x in u.languages),
        countries=frozenset(x.upper() for x in u.countries),
        categories=frozenset(u.category_codes),
        is_away=u.is_away,
        backup_id=u.backup_user_id,
        seq=u.round_robin_seq,
    )


async def _buyer_facts(session: AsyncSession, deal: Deal) -> BuyerFacts:
    contact = await session.get(Contact, deal.primary_contact_id)
    row = (
        await session.execute(
            select(DealRequirement.delivery_country, Product.category_code)
            .outerjoin(Product, Product.id == DealRequirement.product_id)
            .where(DealRequirement.deal_id == deal.id)
            .order_by(DealRequirement.created_at)
            .limit(1)
        )
    ).first()
    return BuyerFacts(
        language=contact.language if contact else None,
        country=row[0] if row else None,
        category=row[1] if row else None,
    )


async def _last_owner(session: AsyncSession, deal: Deal) -> User | None:
    """§9.6: the salesperson of the contact's previous deal, if active. A visitor who typed a saved buyer's
    phone or email goes to that buyer's salesperson, who sees the two together (28 Dec)."""
    contact = await session.get(Contact, deal.primary_contact_id)
    buyer = deal_svc.buyer_id_of(contact) if contact is not None else deal.primary_contact_id
    owner_id = await session.scalar(
        select(Deal.owner_user_id)
        .where(
            deal_svc.deals_of(buyer),
            Deal.id != deal.id,
            Deal.owner_user_id.is_not(None),
        )
        .order_by(Deal.created_at.desc())
        .limit(1)
    )
    if owner_id is None:
        return None
    user = await session.get(User, owner_id)
    return user if user is not None and user.is_active and user.role == "sales" else None


async def _take_turn(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        text("UPDATE crm.users SET round_robin_seq = nextval('crm.assignment_seq') WHERE id = :u"),
        {"u": user_id},
    )


async def _choice(
    session: AsyncSession, deps: CrmDeps, deal: Deal, *, keep: uuid.UUID | None = None
) -> tuple[User, Reason]:
    """Who the deal belongs to by the rules above (§9). `keep`: the salesperson it already has stays when the
    rules allow them (their turn was taken when they were chosen)."""
    returning = await _last_owner(session, deal)
    if returning is not None and not returning.is_away:
        return returning, "returning_customer"
    if returning is not None and (backup := await staff.backup_of(session, returning)) is not None:
        return backup, "backup"
    stmt = select(User).where(User.role == "sales", User.is_active).order_by(User.id)
    rows = {u.id: u for u in (await session.execute(stmt)).scalars()}
    people = [_candidate(u) for u in rows.values()]
    facts, rules = await _buyer_facts(session, deal), (await deps.settings.get(session)).assignment_rules
    picked, by_rule = choose(people, facts, rules)
    if picked is None:
        return await staff.manager_user(session), "manager"
    pool = rule_pool(people, facts, rules)
    allowed = {c.user_id for c in available(pool, {c.user_id: c for c in people})}
    user = rows[keep if keep is not None and keep in allowed else picked.user_id]
    if user.id not in {c.user_id for c in pool}:  # they cover for a colleague who is away
        return user, "backup"
    return user, "rule" if by_rule else "round_robin"


async def _give(session: AsyncSession, deps: CrmDeps, deal: Deal) -> tuple[User, Reason]:
    """Set the deal's salesperson by the rules (nobody is told here)."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _LOCK})
    user, reason = await _choice(session, deps, deal, keep=deal.owner_user_id)
    if user.id != deal.owner_user_id:
        if reason != "manager":
            await _take_turn(session, user.id)
        deal.owner_user_id = user.id
        await session.flush()
    return user, reason


async def assign_quietly(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> None:
    """27 Dec (Hamthan): the salesperson from the buyer's first message, on the timeline and in the Visitors
    list; no alert yet (one for every "hi" on the website would bury the real ones)."""
    if deal.owner_user_id is not None:
        return
    if not await session.scalar(select(exists().where(User.role.in_(_PEOPLE), User.is_active))):
        log.warning(  # a new installation: a buyer's message never fails for it
            "assignment.nobody",
            deal_ref=str(deal.id),
            cause="no active salesperson, manager or MD in the CRM",
            fix="add the staff accounts (Settings, Users)",
        )
        return
    user, reason = await _give(session, deps, deal)
    what = (
        f"Salesperson: {user.full_name} ({_said(reason)}), "
        "told once the buyer gives a name, a product or a contact detail"
    )
    await record(
        session,
        actor,
        "deal.assigned",
        "deal",
        deal.id,
        before={"owner_user_id": None},
        after={"owner_user_id": user.id, "reason": reason, "told": False},
        timeline=Timeline("assignment", what, deal.id, deal.primary_contact_id),
    )


async def alert_when_known(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> None:
    """27 Dec: the deal left the Visitors list (a name, a product, a contact detail, work on it): its
    salesperson is told, once."""
    if deal.owner_user_id is None or deal.owner_alerted_at is not None:
        return
    await session.flush()
    still = select(Deal.id).where(Deal.id == deal.id, deal_svc.only_a_visit())
    if await session.scalar(still) is None:
        await assign(session, deps, deal, actor)


async def assign(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> User:
    """§5 step 4: the deal's salesperson, who is alerted (DEAL_ASSIGNED) if they were not yet."""
    if deal.owner_user_id is not None and deal.owner_alerted_at is not None:
        owner = await session.get(User, deal.owner_user_id)
        assert owner is not None
        return owner
    user, reason = await _give(session, deps, deal)
    await _announce(session, deal, to=user, previous=None, reason=reason, actor=actor, now=deps.now())
    return user


async def settle_at_qualification(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> None:
    """§5 step 4 / §9.2: at QUALIFIED the language, the country and the product are known. With assignment
    rules on, a deal given out earlier by turn goes to the salesperson the rules name, both told; one a
    person moved stays where they put it."""
    if deal.owner_user_id is None or deal.owner_alerted_at is None:
        await assign(session, deps, deal, actor)
        return
    if deal.taken_over_by is not None or not (await deps.settings.get(session)).assignment_rules:
        return
    by_hand = select(AuditEvent.id).where(
        AuditEvent.entity_type == "deal",
        AuditEvent.entity_id == str(deal.id),
        AuditEvent.action.in_(("deal.reassigned", "deal.hand_back")),
    )
    previous = await session.get(User, deal.owner_user_id)
    if previous is None or previous.role != "sales" or await session.scalar(by_hand.limit(1)) is not None:
        return
    user, reason = await _give(session, deps, deal)
    if user.id != previous.id:
        await _announce(session, deal, to=user, previous=previous, reason=reason, actor=actor, now=deps.now())


def _said(reason: Reason) -> str:
    return reason.replace("_", " ")


async def _announce(
    session: AsyncSession,
    deal: Deal,
    *,
    to: User,
    previous: User | None,
    reason: Reason,
    actor: Actor,
    now: datetime,
    notify: Sequence[User] = (),
) -> None:
    deal.owner_alerted_at = deal.owner_alerted_at or now
    contacts: dict[uuid.UUID, StaffContact] = {}
    for u in (*notify, *((previous,) if previous else ())):
        if u.id != to.id:
            contacts.setdefault(u.id, staff.staff_contact(u))
    what = {
        "takeover": f"The MD ({to.full_name}) took the deal over",
        "hand_back": f"Deal handed back to {to.full_name}",
        "reassigned": f"Deal reassigned to {to.full_name}"
        + (f" (was {previous.full_name})" if previous else ""),
    }.get(reason, f"Deal assigned to {to.full_name} ({_said(reason)})")
    await record(
        session,
        actor,
        f"deal.{reason}" if reason in ("takeover", "hand_back", "reassigned") else "deal.assigned",
        "deal",
        deal.id,
        before={"owner_user_id": previous.id if previous else None},
        after={"owner_user_id": deal.owner_user_id, "taken_over_by": deal.taken_over_by, "reason": reason},
        timeline=Timeline("assignment", what, deal.id, deal.primary_contact_id),
        emit=Emit(
            ev.DEAL_ASSIGNED,
            "deal",
            deal.id,
            DealAssigned(
                deal_ref=deal.id,
                deal_number=deal.number,
                assigned_to=staff.staff_contact(to),
                previous=staff.staff_contact(previous) if previous else None,
                notify=tuple(contacts.values()),
                reason=reason,
            ),
        ),
    )


async def _lock_deal(session: AsyncSession, deal_id: uuid.UUID) -> Deal:
    deal = await get_or_404(session, Deal, deal_id, f"deal {deal_id} not found", lock=True)
    return deal


async def reassign(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, to_user_id: uuid.UUID, p: Principal
) -> Deal:
    """§9.4: the manager or the MD reassigns; both salespersons are notified (and the manager, §17)."""
    if not p.has(Role.MANAGER):
        raise Forbidden("only the manager or the MD can reassign a deal")
    deal = await _lock_deal(session, deal_id)
    if deal.stage in _CLOSED:
        raise RuleViolation("a closed deal cannot be reassigned")
    to = await session.get(User, to_user_id)
    if to is None or not to.is_active or to.role not in ("sales", "manager"):
        raise RuleViolation("reassign to an active salesperson or the manager")
    previous = await session.get(User, deal.owner_user_id) if deal.owner_user_id else None
    if previous is not None and previous.id == to.id:
        return deal
    deal.owner_user_id = to.id
    await session.flush()
    actor = Actor.user(p)
    await _announce(
        session,
        deal,
        to=to,
        previous=previous,
        reason="reassigned",
        actor=actor,
        now=deps.now(),
        notify=(await staff.manager_user(session),),
    )
    await approvals.reroute_open(session, deps, deal, actor)
    await change_requests.reroute(session, deps, deal, actor)
    return deal


async def take_over(session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, p: Principal) -> Deal:
    """§3 / D5: the MD (or, #168 16 Dec, the manager) takes the deal: AI paused, approvals come to them,
    the salesperson keeps view access only. The salesperson is notified, and the manager (or, for the
    manager's own takeover, the MD) (§17)."""
    if p.role not in (Role.MD, Role.MANAGER) or p.user_id is None:
        raise Forbidden("only the MD or the manager can take a deal over")
    deal = await _lock_deal(session, deal_id)
    if deal.taken_over_by is not None:
        return deal
    md = await get_or_404(session, User, p.user_id, "the staff user taking the deal over was not found")
    deal.taken_over_by, deal.taken_over_at = md.id, deps.now()
    await session.flush()
    actor = Actor.user(p)
    # the MD negotiates personally (§23 scenario 8): every buyer channel (never the website chat, #113)
    await deal_svc.take_over(session, deal, None, actor, "md_takeover", now=deps.now())
    owner = await session.get(User, deal.owner_user_id) if deal.owner_user_id else None
    await _announce(
        session,
        deal,
        to=md,
        previous=owner,
        reason="takeover",
        actor=actor,
        now=deps.now(),
        notify=(await (staff.md_user if p.role is Role.MANAGER else staff.manager_user)(session),),
    )
    await approvals.reroute_open(session, deps, deal, actor)
    await change_requests.reroute(session, deps, deal, actor)
    return deal


async def hand_back(session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, p: Principal) -> Deal:
    """The person who took the deal over (the MD or, #168, the manager), or the MD, hands it back to the
    salesperson (for payment and the order, §23 scenario 8). The AI stays as it is: the salesperson decides
    whether it resumes."""
    deal = await _lock_deal(session, deal_id)
    if deal.taken_over_by is None:
        raise RuleViolation("this deal is not taken over")
    if p.user_id != deal.taken_over_by and p.role is not Role.MD:
        raise Forbidden("only the person who took the deal over, or the MD, can hand it back")
    md = await session.get(User, deal.taken_over_by)
    deal.taken_over_by, deal.taken_over_at = None, None
    await session.flush()
    actor = Actor.user(p)
    owner = await staff.approver_for(session, deal)
    await _announce(
        session,
        deal,
        to=owner,
        previous=md,
        reason="hand_back",
        actor=actor,
        now=deps.now(),
        notify=(await staff.manager_user(session),),
    )
    await approvals.reroute_open(session, deps, deal, actor)
    await change_requests.reroute(session, deps, deal, actor)
    return deal


async def set_availability(
    session: AsyncSession,
    deps: CrmDeps,
    user_id: uuid.UUID,
    *,
    is_away: bool,
    backup_user_id: uuid.UUID | None,
    p: Principal,
) -> User:
    """§9.3 away / holiday. While away, new deals skip the salesperson. #23 (1 Dec): going Away with a backup
    gives the backup the open deals FOR GOOD (owner changed, both notified, on the timeline); they stay with
    the backup when the salesperson returns (the manager reassigns any that should go back). Without a backup
    the approvals and change requests go to the manager."""
    if not (p.has(Role.MANAGER, Role.ADMIN) or p.user_id == user_id):
        raise Forbidden("only the manager, an admin or the user can change availability")
    user = await get_or_404(session, User, user_id, f"user {user_id} not found", lock=True)
    if backup_user_id is not None and backup_user_id == user_id:
        raise RuleViolation("a user cannot be their own backup")
    before = {"is_away": user.is_away, "backup_user_id": user.backup_user_id}
    user.is_away, user.backup_user_id = is_away, backup_user_id
    await session.flush()
    actor = Actor.user(p)
    await record(
        session,
        actor,
        "user.availability_changed",
        "user",
        user.id,
        before=before,
        after={"is_away": is_away, "backup_user_id": backup_user_id},
    )
    open_deals = list(
        (
            await session.execute(
                select(Deal)
                .where(Deal.owner_user_id == user.id, Deal.stage.not_in(_CLOSED))
                .with_for_update()
            )
        ).scalars()
    )
    backup = await session.get(User, backup_user_id) if is_away and backup_user_id is not None else None
    if backup is not None and not (backup.is_active and backup.role in ("sales", "manager")):
        raise RuleViolation("the backup must be an active salesperson or the manager")
    for deal in open_deals:
        if backup is not None and deal.taken_over_by is None:
            deal.owner_user_id = backup.id
            await session.flush()
            await _announce(
                session,
                deal,
                to=backup,
                previous=user,
                reason="backup",
                actor=actor,
                now=deps.now(),
                notify=(await staff.manager_user(session),),
            )
        await approvals.reroute_open(session, deps, deal, actor)
        await change_requests.reroute(session, deps, deal, actor)
    return user

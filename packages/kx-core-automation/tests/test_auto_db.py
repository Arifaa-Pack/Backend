"""Schema fidelity, retention, event handlers, approval ladder, scraper, ingest jobs, outbox relay."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
import respx
from automation_fakes import Clock, FakeMedia, FakeScheduler
from sqlalchemy import text
from tenacity import wait_none
from test_auto_email import RAW_REPLY

from kx.automation import jobs
from kx.automation._shared.channels import HttpRetry
from kx.automation._shared.ladder import LadderTicket
from kx.automation._shared.settings import AutomationSettings, PriceSourceConfig
from kx.automation.alerts.service import ApprovalLadder, PauseAlerts, VoiceAlerts
from kx.automation.followups.service import FollowUps
from kx.automation.handlers import EventHandlers
from kx.automation.models import Base
from kx.automation.scraping.service import PriceScraper
from kx.core import events as ev
from kx.core.contracts import BuyerAddress, OutboundRequest
from kx.core.errors import RuleViolation
from kx.core.event_payloads import (
    ChangeRequested,
    ContactAnonymised,
    DealNextActionSet,
    NegotiationPaused,
    QuoteApproved,
    QuoteSubmitted,
    StaffContact,
    make_event,
)
from kx.core.events import Event
from kx.core.identity import recipient_hash
from kx.core.jobs import Job, JobRunner, JobSpec, JobStore
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
SETTINGS = AutomationSettings()


async def sql(db: Any, statement: str, **params: Any) -> list[Any]:
    async with db.transaction(LogicalDb.AUTOMATION) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


# ---------------------------------------------------------------- schema
async def test_orm_matches_ddl(auto_db: Any) -> None:
    rows = await sql(
        auto_db,
        "SELECT table_name, column_name, is_nullable, data_type FROM information_schema.columns "
        "WHERE table_schema = 'automation' AND table_name NOT LIKE 'procrastinate%'",
    )
    ddl = {(t, c): (n == "YES", ty) for t, c, n, ty in rows}
    orm = {(table.name, col.name): col for table in Base.metadata.tables.values() for col in table.columns}
    assert set(ddl) == set(orm)
    for key, col in orm.items():
        assert ddl[key][0] == col.nullable, key
    assert {t.name for t in Base.metadata.tables.values()} == {k[0] for k in ddl}


async def test_sql_recipient_hash_matches_python(auto_db: Any) -> None:
    from kx.automation.handlers import _SQL_RECIPIENT_HASH

    for address in ("+971501234567", "buyer@example.com"):
        (row,) = await sql(auto_db, f"SELECT {_SQL_RECIPIENT_HASH.format(col=':a')}", a=address)
        channel = "email" if "@" in address else "whatsapp"
        assert row[0] == recipient_hash(channel, address)


# ---------------------------------------------------------------- handlers
class RecordingSender:
    def __init__(self, error: RuleViolation | None = None) -> None:
        self.requests: list[OutboundRequest] = []
        self.error = error

    async def send(self, request: OutboundRequest) -> uuid.UUID:
        self.requests.append(request)
        if self.error:
            raise self.error
        return uuid.uuid4()


class Approvals:
    def __init__(self, pending: bool = True) -> None:
        self.pending = pending

    async def is_pending(self, approval_ref: uuid.UUID) -> bool:
        return self.pending


class Caller:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def place_call(self, to_e164: str, twiml: str, status_callback_url: str) -> str:
        self.calls.append((to_e164, twiml))
        return f"CA{len(self.calls)}"


# §16: the salesperson approves, the manager is the escalation
SALES = StaffContact(
    user_ref=uuid.uuid4(), name="Sara", phone="+971501111111", email=None, whatsapp="+971501111111"
)
MANAGER = StaffContact(
    user_ref=uuid.uuid4(), name="Faisal", phone="+971502222222", email=None, whatsapp="+971502222222"
)


def submitted(clock: Clock) -> QuoteSubmitted:
    return QuoteSubmitted(
        approval_ref=uuid.uuid4(),
        quote_ref=uuid.uuid4(),
        quote_version_ref=uuid.uuid4(),
        deal_ref=uuid.uuid4(),
        kind="commercial",
        required_role="sales",
        approver=SALES,
        escalate_to=MANAGER,
        due_at=clock.now + timedelta(minutes=120),
        quote_number="Q-1045",
        total_display="AED 11,390.20",
        remind_at=(clock.now + timedelta(minutes=30), clock.now + timedelta(minutes=60)),
    )


def ticket(clock: Clock) -> LadderTicket:
    return LadderTicket.for_approval(submitted(clock))


def build(
    db: Any, clock: Clock, sender: RecordingSender | None = None, approvals: Approvals | None = None
) -> tuple[EventHandlers, ApprovalLadder, FakeScheduler, Caller]:
    scheduler, caller, sender = FakeScheduler(), Caller(), sender or RecordingSender()
    voice = VoiceAlerts(db, SETTINGS, caller, clock)
    ladder = ApprovalLadder(
        databases=db,
        settings=SETTINGS,
        approvals=approvals or Approvals(),
        voice=voice,
        sender=sender,
        scheduler=scheduler,
        clock=clock,
    )
    return EventHandlers(db, SETTINGS, sender, ladder, scheduler, clock), ladder, scheduler, caller


async def test_handler_runs_once_per_event(auto_db: Any, clock: Clock) -> None:
    handlers, _, scheduler, _ = build(auto_db, clock)
    event = make_event(ev.QUOTE_SUBMITTED, "approval", uuid.uuid4(), submitted(clock))
    assert await handlers.dispatch(event)
    assert not await handlers.dispatch(event)
    assert not await handlers.dispatch(Event(event_type="unknown.v1", aggregate_type="x", aggregate_id="1"))
    (step,) = scheduler.named("ladder")
    assert step["step"] == 1 and step["at"] == clock.now and step["ticket"].kind == "approval"


async def test_transient_refusal_rolls_back_inbox_for_retry(auto_db: Any, clock: Clock) -> None:
    sender = RecordingSender(RuleViolation("off", reason="kill_switch"))
    handlers, *_ = build(auto_db, clock, sender)
    approved = QuoteApproved(
        approval_ref=uuid.uuid4(),
        quote_ref=uuid.uuid4(),
        quote_version_ref=uuid.uuid4(),
        deal_ref=uuid.uuid4(),
        contact_ref=uuid.uuid4(),
        kind="final",
        grant_ref=uuid.uuid4(),
        channel="whatsapp",
        to_address="+971501234567",
        pdf_s3_key="q.pdf",
        body="Quote",
        subject=None,
        content_sha256="a" * 64,
    )
    event = make_event(ev.QUOTE_APPROVED, "approval", approved.approval_ref, approved)
    with pytest.raises(RuleViolation):
        await handlers.dispatch(event)
    sender.error = None
    assert await handlers.dispatch(event)
    request = sender.requests[-1]
    assert (request.kind.value, request.grant_id, request.idempotency_key) == (
        "final_quote",
        approved.grant_ref,
        f"quote-approved:{approved.approval_ref}",
    )


async def test_next_action_and_pause_are_scheduled(auto_db: Any, clock: Clock) -> None:
    handlers, _, scheduler, _ = build(auto_db, clock)
    action = DealNextActionSet(
        deal_ref=uuid.uuid4(),
        contact_ref=uuid.uuid4(),
        due_at=clock.now - timedelta(hours=1),
        reason="followup_d2",
        buyer_timezone="Asia/Dubai",
    )
    await handlers.dispatch(make_event(ev.DEAL_NEXT_ACTION_SET, "deal", action.deal_ref, action))
    assert scheduler.named("followup")[0]["at"] == clock.now  # overdue -> now (window applied at send)
    clock.now = clock.now.replace(hour=19)  # 23:00 Dubai
    paused = NegotiationPaused(
        deal_ref=uuid.uuid4(),
        reason="below_range",
        alert=(SALES, MANAGER),
        respond_by=clock.now + timedelta(minutes=60),
    )
    await handlers.dispatch(make_event(ev.NEGOTIATION_PAUSED, "deal", paused.deal_ref, paused))
    assert scheduler.named("pause")[0]["at"].isoformat() == "2026-11-04T04:00:00+00:00"


async def test_followup_uses_contact_thread_address(auto_db: Any) -> None:
    contact = uuid.uuid4()
    await sql(
        auto_db,
        "INSERT INTO threads (channel_account_id, external_key, contact_ref) "
        "SELECT id, '+971509999999', :c FROM channel_accounts WHERE external_account_id = 'PNID1'",
        c=contact,
    )
    sender = RecordingSender()
    action = DealNextActionSet(
        deal_ref=uuid.uuid4(),
        contact_ref=contact,
        due_at=datetime.now(UTC),
        reason="followup_d5",
        buyer_timezone="Asia/Kolkata",
    )
    await FollowUps(auto_db, SETTINGS, sender).send(action)
    (request,) = sender.requests
    assert (request.to_address, request.template_name, request.kind.value) == (
        "+971509999999",
        "followup_2",
        "followup",
    )


async def test_a_reminder_the_buyer_asked_for_may_be_our_first_message_there(auto_db: Any) -> None:
    """#378 (26 Dec): a website buyer who only left a number has no thread yet: the CRM's own address is
    used; the day 2 / 5 / 10 follow-ups still need a thread."""
    action = DealNextActionSet(
        deal_ref=uuid.uuid4(),
        contact_ref=uuid.uuid4(),
        due_at=datetime.now(UTC),
        reason="custom",
        buyer_timezone="Asia/Dubai",
        address="+971508888888",
    )
    sender = RecordingSender()
    await FollowUps(auto_db, SETTINGS, sender).send(action)
    await FollowUps(auto_db, SETTINGS, sender).send(action.model_copy(update={"address": None}))
    assert [r.to_address for r in sender.requests] == ["+971508888888"]


class _Buyers:
    """The CRM's answer to "where do we write to this buyer today?"."""

    def __init__(self, now: BuyerAddress | None) -> None:
        self.now = now

    async def buyer_address(self, deal_id: uuid.UUID) -> BuyerAddress | None:
        return self.now


@pytest.mark.parametrize(
    ("now", "goes_to"),
    [
        (BuyerAddress(channel="email", address="rohi@buyer.ae"), ("email", "rohi@buyer.ae")),
        (BuyerAddress(channel="telegram", address="123456789"), ("telegram", "123456789")),
        # the channel it was planned for: in the thread we have with them, as before
        (BuyerAddress(channel="whatsapp", address="+971500000001"), ("whatsapp", "+971509999999")),
        (None, ("whatsapp", "+971509999999")),
    ],
)
async def test_a_follow_up_goes_where_the_buyer_wants_it_that_day(
    auto_db: Any, now: BuyerAddress | None, goes_to: tuple[str, str]
) -> None:
    """28 Dec (fix.md 46): five follow-ups stood on WhatsApp for a buyer who chose Telegram the same evening and
    then wrote "no no contact me email"."""
    contact = uuid.uuid4()
    await sql(
        auto_db,
        "INSERT INTO threads (channel_account_id, external_key, contact_ref) "
        "SELECT id, '+971509999999', :c FROM channel_accounts WHERE external_account_id = 'PNID1'",
        c=contact,
    )
    action = DealNextActionSet(
        deal_ref=uuid.uuid4(),
        contact_ref=contact,
        due_at=datetime.now(UTC),
        reason="followup_d10",
        buyer_timezone="Asia/Dubai",
    )
    sender = RecordingSender()
    await FollowUps(auto_db, SETTINGS, sender, buyers=_Buyers(now)).send(action)
    assert [(r.channel, r.to_address) for r in sender.requests] == [goes_to]


async def test_a_deleted_buyers_reminder_is_dropped_with_its_address(auto_db: Any, clock: Clock) -> None:
    contact = uuid.uuid4()
    for ref in (contact, uuid.uuid4()):
        await sql(
            auto_db,
            "INSERT INTO scheduled_jobs (id, task, args, dedup_key, run_at) VALUES (gen_random_uuid(), "
            "'automation.followup', jsonb_build_object('action', jsonb_build_object('contact_ref', "
            "CAST(:c AS text), 'address', '+971508888888')), :k, now())",
            c=str(ref),
            k=f"followup:{ref}:custom",
        )
    handlers, _, _, _ = build(auto_db, clock)
    gone = ContactAnonymised(contact_ref=contact, recipient_hashes=())
    await handlers.dispatch(make_event(ev.CONTACT_ANONYMISED, "contact", contact, gone))
    rows = await sql(auto_db, "SELECT status, args #>> '{action,address}' FROM scheduled_jobs ORDER BY 1")
    assert [tuple(r) for r in rows] == [("cancelled", None), ("todo", "+971508888888")]


async def test_anonymise_blanks_copies_and_suppresses(auto_db: Any, clock: Clock) -> None:
    contact, phone = uuid.uuid4(), "+971501234567"
    (thread,) = await sql(
        auto_db,
        "INSERT INTO threads (channel_account_id, external_key, contact_ref) "
        "SELECT id, :p, :c FROM channel_accounts WHERE external_account_id = 'PNID1' "
        "RETURNING id",
        p=phone,
        c=contact,
    )
    await sql(
        auto_db,
        "INSERT INTO inbound_messages (thread_id, provider, provider_message_id, kind, text, raw) "
        "VALUES (:t, 'meta_cloud', 'w1', 'text', 'my address is ...', CAST(:r AS jsonb))",
        t=thread[0],
        r='{"a": 1}',
    )
    await sql(
        auto_db,
        "INSERT INTO outbound_messages (channel_account_id, to_address, kind, body, requested_by, "
        "idempotency_key) SELECT id, :p, 'reply', 'hi', 'ai', 'k' FROM channel_accounts "
        "WHERE external_account_id = 'PNID1'",
        p=phone,
    )
    handlers, *_ = build(auto_db, clock)
    payload = ContactAnonymised(contact_ref=contact, recipient_hashes=(recipient_hash("whatsapp", phone),))
    await handlers.dispatch(make_event(ev.CONTACT_ANONYMISED, "contact", contact, payload))
    assert (await sql(auto_db, "SELECT external_key LIKE 'anon:%' FROM threads")) == [(True,)]
    assert await sql(auto_db, "SELECT text, raw FROM inbound_messages") == [(None, {})]
    assert await sql(auto_db, "SELECT to_address, body FROM outbound_messages") == [("anonymised", None)]
    assert await sql(auto_db, "SELECT channel, reason FROM suppressions") == [("all", "anonymised")]


# ---------------------------------------------------------------- approval ladder
async def test_ladder_follows_section_16(auto_db: Any, clock: Clock) -> None:
    """0 min WhatsApp to the salesperson, 30 min WhatsApp reminder, 60 min alert call, 120 min the manager."""
    sender = RecordingSender()
    _, ladder, scheduler, caller = build(auto_db, clock, sender)
    t = ticket(clock)
    await ladder.step(t, 1)
    await ladder.step(t, 2)
    assert caller.calls == []  # no call before the 60-minute step
    for _ in range(2):
        await ladder.step(t, 3)  # retried job: no second call
    assert [to for to, _ in caller.calls] == [SALES.phone]
    assert "Quote Q-1045 for AED 11,390.20 is waiting for your approval" in caller.calls[0][1]
    assert [(c["step"], c["at"]) for c in scheduler.named("ladder")] == [
        (2, clock.now + timedelta(minutes=30)),
        (3, clock.now + timedelta(minutes=60)),
        (4, clock.now + timedelta(minutes=120)),
        (4, clock.now + timedelta(minutes=120)),
    ]
    await ladder.step(t, 4)
    assert caller.calls[-1][0] == MANAGER.phone and "did not respond" in caller.calls[-1][1]
    assert "reassign" in caller.calls[-1][1]
    assert [(r.template_name, r.to_address) for r in sender.requests] == [
        ("approval_request", SALES.whatsapp),
        ("approval_reminder", SALES.whatsapp),
        ("approval_escalation", MANAGER.whatsapp),
    ]
    assert sender.requests[-1].template_params == ("Quote Q-1045 for AED 11,390.20", "Sara")


async def test_ladder_stops_when_decided_and_waits_at_night(auto_db: Any, clock: Clock) -> None:
    approvals = Approvals()
    sender = RecordingSender()
    _, ladder, scheduler, caller = build(auto_db, clock, sender, approvals=approvals)
    t = ticket(clock)
    await ladder.step(t, 3)
    await sql(auto_db, "UPDATE call_attempts SET digits_pressed = '1'")  # acknowledged on the call
    await ladder.step(t, 3)
    assert len(caller.calls) == 1 and scheduler.named("ladder")[-1]["step"] == 4  # escalation still due
    approvals.pending = False  # decided in the CRM: nothing more, not even the escalation
    await ladder.step(t, 4)
    assert len(caller.calls) == 1 and sender.requests == []
    approvals.pending = True
    other = ticket(clock)
    clock.now = clock.now.replace(hour=19)  # 23:00 Dubai
    await ladder.step(other, 1)
    assert sender.requests == []
    assert scheduler.named("ladder")[-1]["at"].isoformat() == "2026-11-04T04:00:00+00:00"


async def test_press_2_escalates_to_the_manager_now(auto_db: Any, clock: Clock) -> None:
    sender = RecordingSender()
    _, ladder, _, caller = build(auto_db, clock, sender)
    t = ticket(clock)
    await ladder.step(t, 3)
    await sql(auto_db, "UPDATE call_attempts SET digits_pressed = '2'")
    await ladder.step(t, 3)  # the pulled-forward step
    assert caller.calls[-1][0] == MANAGER.phone
    assert sender.requests[-1].template_name == "approval_escalation"


class NoKicks:
    async def kick(self, queued: Any, *, resend: bool = False) -> list[uuid.UUID]:
        return [k.job_id for k in queued]


def ladder_through_the_store(
    db: Any, clock: Clock
) -> tuple[ApprovalLadder, JobStore, JobRunner, RecordingSender]:
    """The real ladder on the real job store and runner (the fake scheduler above hid the 17 Dec bug)."""
    store, sender = JobStore(db, kicker=NoKicks(), clock=clock), RecordingSender()
    ladder = ApprovalLadder(
        databases=db,
        settings=SETTINGS,
        approvals=Approvals(),
        voice=VoiceAlerts(db, SETTINGS, Caller(), clock),
        sender=sender,
        scheduler=jobs.JobScheduler(store),
        clock=clock,
    )
    runner = JobRunner(store)

    async def step(job: Job) -> None:  # the app's handler (kx.automation.jobs.register_jobs)
        await ladder.step(LadderTicket.model_validate(job.args["ticket"]), int(job.args["step"]))

    runner.register(jobs.LADDER, JobSpec(step))
    return ladder, store, runner, sender


async def waiting_steps(db: Any) -> list[Any]:
    return await sql(db, "SELECT id, (args->>'step')::int, run_at FROM scheduled_jobs WHERE status = 'todo'")


async def test_every_ladder_step_comes_through_the_job_store(auto_db: Any, clock: Clock) -> None:
    """Live test 17 Dec: each step queued the next under the approval's one key while its own row was still
    `running`; the store keeps one live job per key, so no reminder, call or escalation ever came."""
    ladder, _, runner, sender = ladder_through_the_store(auto_db, clock)
    start = clock.now
    await ladder.start(ticket(clock))
    ran = []
    for _ in range(4):
        [(job_id, step, run_at)] = await waiting_steps(auto_db)
        clock.now = max(clock.now, run_at)
        assert await runner.run(job_id) == "done"
        ran.append((step, run_at - start))
    assert ran == [
        (1, timedelta(0)),
        (2, timedelta(minutes=30)),
        (3, timedelta(minutes=60)),
        (4, timedelta(hours=2)),
    ]
    assert await waiting_steps(auto_db) == []
    assert [r.template_name for r in sender.requests] == [
        "approval_request",
        "approval_reminder",
        "approval_escalation",
    ]


async def test_a_step_due_at_night_waits_for_the_morning_through_the_job_store(
    auto_db: Any, clock: Clock
) -> None:
    """A step that falls after 22:00 Dubai re-queues itself for 08:00 while it is running (same bug)."""
    ladder, _, runner, sender = ladder_through_the_store(auto_db, clock)
    clock.now = clock.now.replace(hour=17, minute=45)  # 21:45 Dubai: the reminder falls at 22:15
    await ladder.start(ticket(clock))
    [(first, _, _)] = await waiting_steps(auto_db)
    assert await runner.run(first) == "done"
    [(second, step, run_at)] = await waiting_steps(auto_db)
    clock.now = run_at
    assert await runner.run(second) == "done"  # 22:15 Dubai: outside the alert hours
    [(_, step_after, morning)] = await waiting_steps(auto_db)
    assert (step, step_after) == (2, 2) and morning.isoformat() == "2026-11-04T04:00:00+00:00"
    assert [r.template_name for r in sender.requests] == ["approval_request"]


async def test_change_request_runs_the_same_ladder_with_its_own_script(auto_db: Any, clock: Clock) -> None:
    """§13.5: immediate alert, the §16 reminders, then the manager; calls use the change-request script."""
    sender = RecordingSender()
    handlers, ladder, scheduler, caller = build(auto_db, clock, sender)
    cr = ChangeRequested(
        deal_ref=uuid.uuid4(),
        deal_number="D-2026-00042",
        change_request_ref=uuid.uuid4(),
        type="delivery",
        assigned_to=SALES,
        escalate_to=MANAGER,
        sla_due_at=clock.now + timedelta(hours=4),
        remind_at=(clock.now + timedelta(minutes=30), clock.now + timedelta(minutes=60)),
        escalate_at=clock.now + timedelta(minutes=120),
    )
    assert await handlers.dispatch(
        make_event(ev.CHANGE_REQUESTED, "change_request", cr.change_request_ref, cr)
    )
    (first,) = scheduler.named("ladder")
    t = first["ticket"]
    assert (first["step"], t.kind, t.ref, t.title) == (
        1,
        "change_request",
        cr.change_request_ref,
        "A buyer delivery change request on deal D-2026-00042",
    )
    await ladder.step(t, 1)
    await ladder.step(t, 3)
    assert sender.requests[0].template_name == "change_request"
    assert "waiting for you in the CRM" in caller.calls[0][1]
    (purpose,) = await sql(auto_db, "SELECT purpose FROM call_attempts")
    assert purpose == ("change_request_alert",)


async def test_a_question_reaches_the_manager_at_once_too(auto_db: Any, clock: Clock) -> None:
    """28 Dec (decision 6): the AI answered the buyer already; the salesperson and the manager check it."""
    sender = RecordingSender()
    handlers, ladder, scheduler, caller = build(auto_db, clock, sender)
    manager = MANAGER.model_copy(update={"email": "boss@arifa.example", "email_alerts": True})
    asked = ChangeRequested(
        deal_ref=uuid.uuid4(),
        deal_number="D-2026-00042",
        change_request_ref=uuid.uuid4(),
        type="question",
        assigned_to=SALES,
        escalate_to=manager,
        sla_due_at=clock.now + timedelta(hours=4),
        remind_at=(clock.now + timedelta(minutes=30), clock.now + timedelta(minutes=60)),
        escalate_at=clock.now + timedelta(minutes=120),
        notify=(manager,),
        headline="Question: Is it food safe? (D-2026-00042)",
        detail='The AI answered: "Yes, it is made for food packaging."',
    )
    assert await handlers.dispatch(
        make_event(ev.CHANGE_REQUESTED, "change_request", asked.change_request_ref, asked)
    )
    assert [(r.channel, r.to_address) for r in sender.requests] == [
        ("email", "boss@arifa.example"),
        ("whatsapp", manager.whatsapp),
    ]
    assert sender.requests[0].subject == asked.headline
    assert sender.requests[0].body is not None and asked.detail in sender.requests[0].body
    (start,) = scheduler.named("ladder")
    assert start["ticket"].title == "A buyer's question on deal D-2026-00042"
    await ladder.step(start["ticket"], 1)
    assert sender.requests[-1].to_address == SALES.whatsapp
    await ladder.step(start["ticket"], 3)
    assert "Please check the answer the assistant gave" in caller.calls[0][1]
    assert "updated quotation" not in caller.calls[0][1]


async def test_pause_alerts_message_and_call_everyone(auto_db: Any, clock: Clock) -> None:
    sender, caller = RecordingSender(), Caller()
    alerts = PauseAlerts(SETTINGS, VoiceAlerts(auto_db, SETTINGS, caller, clock), sender)
    await alerts.alert(
        NegotiationPaused(
            deal_ref=uuid.uuid4(),
            reason="below_range",
            alert=(SALES, MANAGER),
            respond_by=clock.now + timedelta(minutes=60),
        )
    )
    assert [r.to_address for r in sender.requests] == [SALES.whatsapp, MANAGER.whatsapp]
    assert sender.requests[0].template_params == ("11:00",)
    assert [c[0] for c in caller.calls] == [SALES.phone, MANAGER.phone]


async def test_below_minimum_runs_the_ladder_with_a_preferred_channel_reminder(
    auto_db: Any, clock: Clock
) -> None:
    """D66 (#101): 0 min the alert and who is told beside it (WhatsApp), 30 min a reminder on the preferred
    channel (email here), 60 min a call, 120 min the next person. No call at once any more. 28 Dec (fix.md
    8): the manager decides a price, and the salesperson hears the same reminder (`also_remind`)."""
    sender = RecordingSender()
    handlers, ladder, scheduler, caller = build(auto_db, clock, sender)
    sara = SALES.model_copy(update={"email": "sara@arifa.example", "preferred": "email"})
    paused = NegotiationPaused(
        deal_ref=uuid.uuid4(),
        deal_number="D-2026-0042",
        reason="below_range",
        alert=(sara,),
        notify=(MANAGER,),
        respond_by=clock.now + timedelta(minutes=60),
        request_ref=uuid.uuid4(),
        remind_at=(clock.now + timedelta(minutes=30), clock.now + timedelta(minutes=60)),
        escalate_at=clock.now + timedelta(minutes=120),
        escalate_to=MANAGER,
        headline="Price request: AED 100.00 per unit (D-2026-0042)",
        detail="Buyer: Faris\nOur last offer: AED 121.67 per unit.",
        also_remind=(SALES.model_copy(update={"user_ref": uuid.uuid4(), "whatsapp": "+971500000077"}),),
    )
    assert await handlers.dispatch(make_event(ev.NEGOTIATION_PAUSED, "deal", paused.deal_ref, paused))
    assert [r.to_address for r in sender.requests] == [MANAGER.whatsapp]  # the manager, at once
    assert scheduler.named("cancel_followups") == [{"deal_ref": paused.deal_ref, "cadence_only": True}]
    (start,) = scheduler.named("ladder")
    t = start["ticket"]
    assert (t.kind, t.ref, t.purpose) == ("below_range", paused.request_ref, "below_range_alert")
    await ladder.step(t, 1)
    await ladder.step(t, 2)
    assert caller.calls == []
    assert [(r.channel, r.to_address) for r in sender.requests[1:]] == [
        ("whatsapp", sara.whatsapp),  # 0 min: the negotiation_paused alert with the reply time
        ("email", "sara@arifa.example"),  # 30 min: the preferred channel
        ("whatsapp", "+971500000077"),  # and who is reminded beside them
    ]
    assert sender.requests[1].template_params == ("11:00",)
    mail = sender.requests[2]  # 27 Dec: the email says who, what and which price, never only a time
    assert mail.subject == "Reminder: Price request: AED 100.00 per unit (D-2026-0042)"
    assert mail.body is not None and "Our last offer: AED 121.67 per unit." in mail.body
    await ladder.step(t, 3)
    assert [c[0] for c in caller.calls] == [sara.phone] and "below the approved range" in caller.calls[0][1]
    await ladder.step(t, 4)
    assert caller.calls[-1][0] == MANAGER.phone


async def test_a_buyer_who_waits_for_a_colleague_reaches_the_manager_only_at_120_minutes(
    auto_db: Any, clock: Clock
) -> None:
    """27 Dec (Hamthan): the salesperson first; the manager after 2 working hours without an answer."""
    sender = RecordingSender()
    handlers, ladder, scheduler, caller = build(auto_db, clock, sender)
    paused = NegotiationPaused(
        deal_ref=uuid.uuid4(),
        deal_number="D-2026-0042",
        reason="exception",
        alert=(SALES,),
        respond_by=clock.now + timedelta(minutes=60),
        request_ref=uuid.uuid4(),
        remind_at=(clock.now + timedelta(minutes=30),),
        escalate_at=clock.now + timedelta(minutes=120),
        escalate_to=MANAGER,
        headline="The AI needs your help on D-2026-0042",
    )
    assert await handlers.dispatch(make_event(ev.NEGOTIATION_PAUSED, "deal", paused.deal_ref, paused))
    (start,) = scheduler.named("ladder")
    t = start["ticket"]
    assert t.kind == "review" and sender.requests == []
    for step in (1, 2):
        await ladder.step(t, step)
    assert {r.to_address for r in sender.requests} == {SALES.whatsapp} and caller.calls == []
    assert [s["step"] for s in scheduler.named("ladder")] == [1, 2, 4]  # no alert call in between
    await ladder.step(t, 4)
    assert sender.requests[-1].to_address == MANAGER.whatsapp and caller.calls[-1][0] == MANAGER.phone


async def test_a_review_request_messages_without_calling(auto_db: Any, clock: Clock) -> None:
    """#113: an `ai_review` (a guard block, the buyer asking for a person) alerts by message only."""
    sender, caller = RecordingSender(), Caller()
    alerts = PauseAlerts(SETTINGS, VoiceAlerts(auto_db, SETTINGS, caller, clock), sender)
    await alerts.alert(
        NegotiationPaused(
            deal_ref=uuid.uuid4(),
            reason="exception",
            alert=(SALES,),
            respond_by=clock.now + timedelta(hours=1),
        )
    )
    assert [r.to_address for r in sender.requests] == [SALES.whatsapp] and caller.calls == []


# ---------------------------------------------------------------- scraper
SOURCE = PriceSourceConfig(
    code="lme_al",
    source_ref=uuid.uuid4(),
    url="https://prices.example.com/al",  # type: ignore[arg-type]
    material_code="AL_INGOT",
    price_selector="td.cash",
    currency="usd",
    unit="tonne",
    terms_ok=True,
)


@respx.mock
async def test_scraper_stores_proposal_once_and_isolates_failures(auto_db: Any, clock: Clock) -> None:
    respx.get("https://prices.example.com/al").mock(
        return_value=httpx.Response(200, text="<table><td class=cash>USD 2,610.50</td></table>")
    )
    respx.get("https://prices.example.com/pe").mock(return_value=httpx.Response(403))
    broken = SOURCE.model_copy(update={"code": "pe", "url": "https://prices.example.com/pe"})
    unchecked = SOURCE.model_copy(update={"code": "unchecked", "terms_ok": False})
    async with httpx.AsyncClient() as http:
        scraper = PriceScraper(
            databases=auto_db,
            http=http,
            sources=(SOURCE, broken, unchecked),
            retry=HttpRetry(attempts=1, wait=wait_none()),
            clock=clock,
        )
        assert await scraper.run_all() == {"lme_al": "ok", "pe": "blocked", "unchecked": "blocked"}
        await scraper.run(SOURCE)  # same day again: no duplicate proposal
    assert await sql(auto_db, "SELECT value, currency, observed_for::text FROM price_observations") == [
        (D("2610.5000"), "USD", "2026-11-03")
    ]
    events = await sql(auto_db, "SELECT payload->>'price', payload->>'material_code' FROM outbox_events")
    assert events == [("2610.5000", "AL_INGOT")]


# ---------------------------------------------------------------- ingest + relay
class Downloader:
    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        return b"OGG", "audio/ogg"


def runtime(
    db: Any, published: list[Event], media: FakeMedia, inbound_mail: FakeMedia
) -> jobs.AutomationRuntime:
    return jobs.AutomationRuntime(
        databases=db,
        settings=SETTINGS,
        outbound=None,
        ladder=None,  # type: ignore[arg-type]
        pause_alerts=None,
        followups=None,
        handlers=None,
        scraper=None,  # type: ignore[arg-type]
        whatsapp_media=Downloader(),
        media=media,
        inbound_mail=inbound_mail,
        publish=_collect(published),
    )


def _collect(published: list[Event]) -> Any:
    async def publish(event: Event) -> None:
        published.append(event)

    return publish


async def test_a_message_stuck_in_sending_is_settled_once_and_never_resent(auto_db: Any) -> None:
    """D6: the worker died after "sending" was committed. After 15 minutes the row becomes failed with
    `unknown:stuck_sending` and one MessageStatus tells the CRM; a row only seconds into sending is left alone."""
    deal, contact = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    ids = {}
    for key, started in (("stuck", now - timedelta(minutes=20)), ("busy", now - timedelta(seconds=30))):
        (row,) = await sql(
            auto_db,
            "INSERT INTO outbound_messages (channel_account_id, to_address, kind, requested_by, idempotency_key, "
            "status, sending_at, deal_ref, contact_ref) SELECT id, '+971501234567', 'reply', 'ai', :k, "
            "'sending', :at, :d, :c FROM channel_accounts WHERE external_account_id = 'PNID1' RETURNING id",
            k=f"d6-{key}-{uuid.uuid4()}",
            at=started,
            d=deal,
            c=contact,
        )
        ids[key] = row[0]
    rt = runtime(auto_db, [], FakeMedia(), FakeMedia())
    assert await jobs.expire_stuck_sending(rt, now) == 1
    assert await jobs.expire_stuck_sending(rt, now) == 0  # settled once
    rows = dict(
        await sql(
            auto_db,
            "SELECT id, status || '|' || coalesce(error, '') FROM outbound_messages WHERE id IN (:a, :b)",
            a=ids["stuck"],
            b=ids["busy"],
        )
    )
    assert rows[ids["stuck"]] == "failed|unknown:stuck_sending"
    assert rows[ids["busy"]] == "sending|"
    events = await sql(
        auto_db,
        "SELECT payload->>'error', payload->>'deal_ref', payload->>'channel', payload->>'kind' FROM outbox_events "
        "WHERE payload->>'message_ref' = :m",
        m=str(ids["stuck"]),
    )
    assert events == [("unknown:stuck_sending", str(deal), "whatsapp", "reply")]
    jobs_queued = await sql(
        auto_db, "SELECT count(*) FROM scheduled_jobs WHERE args->>'message_id' = :m", m=str(ids["stuck"])
    )
    assert jobs_queued == [(0,)]  # never resent automatically


async def test_media_ingest_then_relay_in_order(auto_db: Any) -> None:
    (thread,) = await sql(
        auto_db,
        "INSERT INTO threads (channel_account_id, external_key) SELECT id, '+971501234567' "
        "FROM channel_accounts WHERE external_account_id = 'PNID1' RETURNING id",
    )
    (inbound,) = await sql(
        auto_db,
        "INSERT INTO inbound_messages (thread_id, provider, provider_message_id, kind, raw) "
        "VALUES (:t, 'meta_cloud', 'wamid.A', 'audio', "
        '\'{"audio": {"id": "M3", "mime_type": "audio/ogg"}}\') RETURNING id',
        t=thread[0],
    )
    published: list[Event] = []
    media = FakeMedia()
    rt = runtime(auto_db, published, media, FakeMedia())
    await jobs._ingest_media(rt, inbound[0])
    await jobs._ingest_media(rt, inbound[0])  # retried job: announced once
    assert media.objects == {f"whatsapp/{inbound[0]}.ogg": b"OGG"}
    assert await jobs.relay_all(rt) == 1 and await jobs.relay_all(rt) == 0
    assert published[0].payload["media_s3_keys"] == [f"whatsapp/{inbound[0]}.ogg"]


class Speech:
    """The app's stt adapter (#106): a transcript, or every vendor down (None)."""

    def __init__(self, transcript: str | None) -> None:
        self.transcript = transcript
        self.calls: list[tuple[bytes, str]] = []

    async def transcribe(self, audio: bytes, mime: str, language: str | None = None) -> str:
        self.calls.append((audio, mime))
        if self.transcript is None:
            raise RuntimeError("every stt vendor failed")
        return self.transcript


async def _voice_note(auto_db: Any, wamid: str) -> uuid.UUID:
    (thread,) = await sql(
        auto_db,
        "INSERT INTO threads (channel_account_id, external_key) SELECT id, :k "
        "FROM channel_accounts WHERE external_account_id = 'PNID1' RETURNING id",
        k=f"+97150{uuid.uuid4().int % 10**7:07d}",  # always a valid UAE mobile (50 prefix)
    )
    (inbound,) = await sql(
        auto_db,
        "INSERT INTO inbound_messages (thread_id, provider, provider_message_id, kind, raw) "
        'VALUES (:t, \'meta_cloud\', :w, \'audio\', \'{"audio": {"id": "M3", "mime_type": "audio/ogg"}}\') '
        "RETURNING id",
        t=thread[0],
        w=wamid,
    )
    inbound_id: uuid.UUID = inbound[0]
    return inbound_id


async def test_a_voice_note_becomes_text_and_its_audio_is_not_kept(auto_db: Any) -> None:
    """#106 (1 Dec): no audio is stored; a buyer's WhatsApp voice note is transcribed (the stt field) and arrives
    as a text message marked as a voice note. With every speech vendor down the audio is kept as before, so a
    person can listen: the buyer's message is never lost."""
    from dataclasses import replace

    published: list[Event] = []
    media = FakeMedia()
    speech = Speech("I need 50,000 containers next month")
    rt = replace(runtime(auto_db, published, media, FakeMedia()), speech=speech)
    note = await _voice_note(auto_db, f"wamid.V{uuid.uuid4().hex[:8]}")
    await jobs._ingest_media(rt, note)
    await jobs._ingest_media(rt, note)  # a retried job: announced once
    assert media.objects == {} and speech.calls[0] == (b"OGG", "audio/ogg")
    assert await sql(auto_db, "SELECT text, media_s3_key FROM inbound_messages WHERE id = :i", i=note) == [
        ("I need 50,000 containers next month", None)
    ]
    await jobs.relay_all(rt)
    (event,) = [e for e in published if e.payload.get("message_ref") == str(note)]
    assert event.payload["text"] == "I need 50,000 containers next month"
    assert event.payload["voice_note"] is True and event.payload["media_s3_keys"] == []

    down = replace(rt, speech=Speech(None))
    kept = await _voice_note(auto_db, f"wamid.V{uuid.uuid4().hex[:8]}")
    await jobs._ingest_media(down, kept)
    assert media.objects == {f"whatsapp/{kept}.ogg": b"OGG"}  # the audio stays for a person
    await jobs.relay_all(down)
    (event,) = [e for e in published if e.payload.get("message_ref") == str(kept)]
    assert event.payload["media_s3_keys"] == [f"whatsapp/{kept}.ogg"] and event.payload["voice_note"] is False


async def test_email_ingest_stores_attachments_and_announces(auto_db: Any) -> None:
    published: list[Event] = []
    media, mail = FakeMedia(), FakeMedia({"inbound/1": RAW_REPLY})
    rt = runtime(auto_db, published, media, mail)
    await jobs._ingest_email(rt, "inbound/1")
    await jobs._ingest_email(rt, "inbound/1")
    assert len(media.objects) == 1 and next(iter(media.objects)).endswith("/0-po.pdf")
    # D44: buyer replies arrive in the Stalwart mailbox (SES only relays outbound mail)
    assert await sql(auto_db, "SELECT kind, provider FROM inbound_messages") == [("email", "stalwart")]
    await jobs.relay_all(rt)
    (event,) = published
    assert event.payload["channel"] == "email" and event.payload["text"].startswith("Re: Your quote Q-1045")


_STOP_MAIL = (
    b"From: Ahmed Khan <ahmed@buyer.ae>\nTo: sales@arifapack.com\nSubject: stop\n"
    b"Message-ID: <{mid}@buyer.ae>\nDate: Tue, 03 Nov 2026 10:15:00 +0400\n"
    b"Content-Type: text/plain\n\nSTOP"
)


@pytest.mark.parametrize(
    ("auth", "verified"),
    [
        (b"Authentication-Results: mail.arifapack.com; spf=pass; dkim=pass; dmarc=pass\n", True),
        (b"Authentication-Results: mail.arifapack.com; spf=fail; dkim=none; dmarc=fail\n", False),
        (b"", False),
    ],
)
async def test_an_unverified_email_never_stops_messages_and_is_not_linked(
    auto_db: Any, auth: bytes, verified: bool
) -> None:
    """M8: "STOP" from a forged From address must not reach the stop flow. The mail is still stored and
    announced, flagged, without the buyer's contact or deal (never linked by the address alone). #302 (16
    Dec): a verified STOP stops nothing at once either: it is passed on as a stop word, and the AI asks the
    buyer to confirm."""
    mid = uuid.uuid4().hex
    raw = auth + _STOP_MAIL.replace(b"{mid}", mid.encode())
    published: list[Event] = []
    rt = runtime(auto_db, published, FakeMedia(), FakeMedia({"inbound/stop": raw}))
    await sql(
        auto_db,
        "INSERT INTO threads (channel_account_id, external_key, contact_ref, deal_ref) "
        "SELECT id, 'ahmed@buyer.ae', :c, :d FROM channel_accounts WHERE channel = 'email'",
        c=uuid.uuid4(),
        d=uuid.uuid4(),
    )
    await jobs._ingest_email(rt, "inbound/stop")
    stops = await sql(
        auto_db,
        "SELECT count(*) FROM suppressions WHERE address_hash = :h",
        h=recipient_hash("email", "ahmed@buyer.ae"),
    )
    assert stops[0][0] == 0  # nothing stops before the buyer confirms (#302)
    stored = await sql(
        auto_db,
        "SELECT raw->>'sender_verified' FROM inbound_messages WHERE provider_message_id = :m",
        m=f"<{mid}@buyer.ae>",
    )
    assert stored == [(str(verified).lower(),)]
    await jobs.relay_all(rt)
    (received,) = [e for e in published if e.event_type == ev.MESSAGE_RECEIVED]
    assert received.payload["sender_verified"] is verified
    assert (received.payload["deal_ref"] is not None) is verified
    assert (received.payload["contact_ref"] is not None) is verified
    assert received.payload["opted_out"] is False
    assert received.payload["stop_word"] is verified  # only a verified sender's STOP reaches the stop flow


# ---------------------------------------------------------------- WP7: final quote (§14.5, §17)
async def test_final_quote_is_sent_then_the_salesperson_alerted_and_the_manager_notified(
    auto_db: Any, clock: Clock
) -> None:
    sender = RecordingSender()
    handlers, *_ = build(auto_db, clock, sender)
    approved = QuoteApproved(
        approval_ref=uuid.uuid4(),
        quote_ref=uuid.uuid4(),
        quote_version_ref=uuid.uuid4(),
        deal_ref=uuid.uuid4(),
        contact_ref=uuid.uuid4(),
        kind="final",
        grant_ref=uuid.uuid4(),
        channel="whatsapp",
        to_address="+971501234567",
        pdf_s3_key="q.pdf",
        body="Quote",
        subject="Quotation Q-2026-00012 from Arifa Pack",
        content_sha256="a" * 64,
        salesperson=SALES,
        manager=MANAGER,
    )
    assert await handlers.dispatch(make_event(ev.QUOTE_APPROVED, "approval", approved.approval_ref, approved))
    quote, alert, notice = sender.requests
    assert (quote.kind.value, quote.grant_id) == ("final_quote", approved.grant_ref)
    assert (alert.template_name, alert.to_address) == ("final_quote_alert", SALES.whatsapp)
    assert (notice.template_name, notice.to_address) == ("staff_notice", MANAGER.whatsapp)
    assert "Q-2026-00012" in alert.template_params[0] and alert.not_before is not None


async def test_a_junk_email_is_kept_flagged_and_never_stops_or_moves_the_thread(auto_db: Any) -> None:
    """#145 (16 Dec): an email the spam filter filed as junk is read too: stored and announced flagged `junk`
    (the CRM alerts staff, the AI never answers it), never a stop by rule, and the buyer's thread is not moved
    ("last heard from" picks the reply channel)."""
    mid = uuid.uuid4().hex
    raw = (
        b"Authentication-Results: mail.arifapack.com; spf=pass; dkim=pass; dmarc=pass\n"
        + _STOP_MAIL.replace(b"{mid}", mid.encode())
    )
    published: list[Event] = []
    rt = runtime(auto_db, published, FakeMedia(), FakeMedia({"inbound/junk": raw}))
    await sql(
        auto_db,
        "INSERT INTO threads (channel_account_id, external_key, contact_ref, deal_ref) "
        "SELECT id, 'ahmed@buyer.ae', :c, :d FROM channel_accounts WHERE channel = 'email'",
        c=uuid.uuid4(),
        d=uuid.uuid4(),
    )
    await jobs._ingest_email(rt, "inbound/junk", junk=True)
    await jobs.relay_all(rt)
    (received,) = [e for e in published if e.event_type == ev.MESSAGE_RECEIVED]
    assert received.payload["junk"] is True and received.payload["stop_word"] is False
    moved = await sql(auto_db, "SELECT last_inbound_at FROM threads WHERE external_key = 'ahmed@buyer.ae'")
    assert moved == [(None,)]

"""WP-H7 (15 Dec): the website visitor's email, phone and name, saved from their words before the AI answers.

Live website test, 15 Dec (Hamthan): "email extraction is not happening correctly; many times not at all". The
email was saved only when the model chose to call `set_contact`, and the website sent its own copy after the
reply, so during the turn the deal had no email and the assistant asked again or sent the visitor to the card.

Now every website message (chat and voice) is read first, in three layers:

1. **Rules** (`kx.core.contact_text`): emails (plain, spaced, spelled out) and phones (`phonenumbers`). What
   is sure is saved on the deal at once, so the assistant sees it this very turn.
2. **The stronger model** (the SMART tier) looks at a doubt only: a slip such as "gmial.com" or a forgotten
   "@" (29 Dec), an address spelled out, several given, a number without its country code, or an "@" the
   rules could not read. Its answer is checked by the rules again; it is saved without a question only when
   both agree on exactly what the visitor wrote. A correction ("gmial" -> "gmail") is never saved silently.
   Someone else's address ("send the quote to my manager, boss@firm.com", #380) is not asked about: unless
   the model is sure it is the visitor's own, the salesperson gets it as a question to decide on.
3. **One question.** A doubt that remains becomes the turn's question, a fixed editable text ("Just to
   confirm, is ... your email address?"), asked once. The visitor's next message is read as yes (saved), no
   (the assistant asks for the right one) or a new address (read again); no answer clears it (never asked
   twice) and leaves a note for the salesperson.

A **name** is always the stronger model's to read (`website/names.py`, 28 Dec, fix.md 40): "my name is ismail
no no i want 8325" and "say my name" were both saved as names. It replaces the name on record only when that
is none, or the visitor calls it wrong; another real name stays a note for the salesperson (#380). On a call,
or when the model cannot be asked, the rules' own reading fills an empty name, never another one's place.

Never a preferred channel or a consent from here (D59, WP-H2): only the details themselves. The D-4 rules of
the CRM still decide whether a typed phone or email joins an existing buyer.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

import phonenumbers
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel
from sqlalchemy import select

from kx.agents.llm.service import ModelSet
from kx.agents.memory.service import TurnStore
from kx.agents.orm import Visitor
from kx.agents.roles.registry import Phrase, PromptStore
from kx.agents.runtime.context import RunLog
from kx.agents.runtime.next_step import asks_to_confirm, stored
from kx.agents.runtime.runs import UsageMeter
from kx.agents.site.models import visit_thread
from kx.agents.tools.service import name_stays
from kx.agents.tracing.service import current_trail
from kx.agents.website import names
from kx.core.causes import FIXES, with_why
from kx.core.contact_text import ContactText, Found, answer_to_check, check_email, read_contact
from kx.core.contracts import AiRole, ChangeField, ContactPatch, ContactView, CrmGateway, DealContext
from kx.core.db import Databases
from kx.core.logging import content, get_logger
from kx.core.settings import LogicalDb

log = get_logger(__name__)

ROLE: Final = AiRole.CONTACT_CAPTURE
NAME_SECONDS: Final = 8.0  # the visitor is waiting: a slower reading leaves the name to the rules
# an address the rules could not read: "@" between word characters ("ismail@gmial"), the Indian "at the rate",
# or a mail provider named next to an email word. Never "@ AED 0.5" or "@handle" (WP-H7 review)
_ATTEMPT: Final = re.compile(r"[\w.%+-]@[\w-]|\bat\s+(?:the|d)\s+rate\b", re.IGNORECASE)
_PROVIDER_WORD: Final = re.compile(
    r"\b(?:gmail|yahoo|hotmail|outlook|icloud|rediffmail|kairoxaitech)\b", re.I
)
_MAIL_WORD: Final = re.compile(r"e-?\s?mail|\bmail\b|بريد|ايميل|إيميل|ईमेल", re.IGNORECASE)
VERIFY_PROMPT: Final = (
    "You read ONE message a website visitor wrote and the email or phone number our rules found in it, "
    "with why the rules are unsure. Say what the visitor's OWN email and phone are (not a colleague's), "
    "EXACTLY as they wrote them (joining spelled-out parts: 'ismail at gmail dot com' is ismail@gmail.com, "
    "'ismail underscore k' is ismail_k). Never correct a spelling: if they wrote gmial.com, the email is "
    "...@gmial.com. A phone keeps the country code they wrote; if they wrote none, give it as written. "
    "sure=true only when the message leaves no doubt which address or number is theirs and how it is "
    "written; otherwise sure=false. Leave a field empty when the message has none."
)


class ContactReading(BaseModel):
    """The stronger model's reading of a doubtful email or number (checked by the rules before any use)."""

    email: str | None = None
    phone: str | None = None
    sure: bool = False


@dataclass(frozen=True, slots=True)
class ContactCheck:
    """What the assistant gets for this turn: facts to use, and at most one question to ask. `pending` is kept
    only once a reply with the question has gone out (`remember_question`)."""

    notes: tuple[str, ...] = ()
    confirm: str | None = None  # the fixed question, when a doubt remains
    value: str | None = None  # the address or number it is about
    pending: dict[str, Any] | None = None
    passed_on: bool = False  # #380: our salesperson got a card about someone else's address


@dataclass
class ContactReader:
    databases: Databases
    gateway: CrmGateway
    prompts: PromptStore
    model: ModelSet | None = None  # the stronger model for a doubt; None = rules only
    config: RunnableConfig | None = None
    spend: Callable[[Decimal], Awaitable[None]] | None = None  # the AI budget (the website's share too)
    budget_ok: Callable[[], Awaitable[bool]] | None = None  # False: no model call, the question is asked
    spoken: bool = False  # a call: the visitor listens, so a name is read by the rules only

    async def read(self, session_id: uuid.UUID, deal_id: uuid.UUID, text: str, language: str) -> ContactCheck:
        deal = await self.gateway.deal_context(deal_id)
        found = read_contact(text, _region(deal))
        notes: list[str] = []
        pending, asked = await self._take_pending(session_id)
        if pending is not None:
            await self._answered(pending, found, text, deal_id, notes)
        who = await self._who(session_id, found.name, text, deal.contact)
        saved = await self._save(deal_id, {**_sure(found), **who}, notes, how="rule")
        doubt = _doubt(found)
        if doubt is None and not found.emails and "email" not in saved and _email_attempt(text):
            doubt = Found(
                "email", "", text.strip()[:200], sure=False, doubt="odd_address"
            )  # the model reads it
        if doubt is not None and asked & (
            {doubt.value, doubt.suggestion or doubt.value, doubt.written} - {""}
        ):
            await self._insisted(deal_id, doubt, notes)  # asked once this visit: never again
            doubt = None
        log.info(
            "website.contact_read",
            emails=len(found.emails),
            phones=len(found.phones),
            name="name" in who,
            saved=",".join(sorted(saved)) or None,
            doubt=f"{doubt.kind}:{doubt.doubt}" if doubt else None,
            pending=pending["kind"] if pending else None,
        )
        if doubt is None:
            return ContactCheck(tuple(notes))
        return await self._resolve(
            deal_id=deal_id, text=text, doubt=doubt, found=found, notes=notes, language=language, asked=asked
        )

    # ------------------------------------------------------------------------------------------------ steps
    async def _who(
        self, session_id: uuid.UUID, by_rule: str | None, text: str, contact: ContactView
    ) -> dict[str, str | bool]:
        """Their own name and company, as contact details to save; empty when the message gives none."""
        if by_rule is None and contact.name:
            return {}
        by_rules_only: dict[str, str | bool] = {"name": by_rule} if by_rule and not contact.name else {}
        if self.model is None or self.spoken:
            return by_rules_only
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            _, ours = await TurnStore.last_reply(s, visit_thread(session_id))
        if not names.may_hold_a_name(by_rule, contact, ours):
            return {}
        reading = await self._ask(
            self.model, names.NameReading, names.question(text, contact, ours), "name", within=NAME_SECONDS
        )
        if reading is None:
            return by_rules_only
        found = names.to_save(reading, text, contact)
        log.info(
            "website.name_read",
            by_rule=by_rule is not None,
            found=",".join(sorted(found)) or None,
            **content(name=reading.name, company=reading.company),
        )
        return found

    async def _answered(
        self, pending: dict[str, Any], found: ContactText, text: str, deal_id: uuid.UUID, notes: list[str]
    ) -> None:
        """The visitor's answer to last turn's question: yes, no, or a new address (read like any other)."""
        kind, value, written = str(pending["kind"]), str(pending["value"]), str(pending.get("written") or "")
        if (found.email if kind == "email" else found.phone) is not None:
            log.info("website.contact_answer", kind=kind, answer="new_value")
            return
        answer = answer_to_check(text)
        log.info("website.contact_answer", kind=kind, answer=answer, **content(value=value))
        current_trail().set(contact_answer=f"{kind}:{answer}")
        if answer == "yes":
            await self._save(deal_id, {kind: value}, notes, how="confirmed")
        elif answer == "no" and kind == "email" and written and written != value:
            # "did you mean X? You wrote Y." -> no: Y is right as written (a real domain near a provider, e.g.
            # olive.com, must not loop on "did you mean live.com?", WP-H7 review)
            await self._save(deal_id, {kind: written}, notes, how="kept_as_written")
        elif answer == "no":
            notes.append(
                f"The visitor said {value} is not their {kind}: ask once, briefly, for the right {kind} and "
                "save it when they give it."
            )
        else:  # asked once only: the salesperson checks it
            await self._note(
                deal_id, f"The visitor did not confirm the {kind} {value} (asked once in the chat)."
            )

    async def _insisted(self, deal_id: uuid.UUID, doubt: Found, notes: list[str]) -> None:
        """The visitor wrote again what we already asked about once: an email is saved as they wrote it, a
        number without its country code goes to the salesperson (never a guessed country)."""
        log.info("website.contact_insisted", kind=doubt.kind, doubt=doubt.doubt)
        if doubt.kind == "email" and doubt.value:
            await self._save(deal_id, {"email": doubt.value}, notes, how="as_written")
        else:
            await self._note(deal_id, f"The visitor's {doubt.kind} is unclear: {doubt.written[:80]}.")

    async def _save(
        self, deal_id: uuid.UUID, details: Mapping[str, str | bool], notes: list[str], *, how: str
    ) -> set[str]:
        """Save the details on the deal (never a channel or a consent); returns what the CRM really stored
        (D-4 may refuse a typed phone or email that belongs to someone else)."""
        if not details:
            return set()
        patch = ContactPatch.model_validate(details)
        try:
            outcome = await self.gateway.set_contact(deal_id, patch, ROLE)
            now = (await self.gateway.deal_context(deal_id)).contact
        except Exception as exc:  # a turn never fails on this: the assistant can still save it with its tool
            log.warning("website.contact_save_failed", how=how, **with_why({}, exc))
            return set()
        lost = [
            k for k in ("email", "phone", "whatsapp") if k in details and not stored(now, k, str(details[k]))
        ]
        if lost:
            notes.append(
                f"The visitor's {' and '.join(lost)} could not be attached to this conversation yet: "
                "our salesperson checks and confirms it (they have a note). Never ask for it again and never "
                "send the visitor to the contact card; say our sales team has their details and will confirm "
                "them."
            )
        stays = name_stays(patch, outcome) if patch.name else ()  # #380: another real name than the first
        notes.extend(stays)
        unsaid = {*lost, "name_corrected", *(("name",) if stays else ())}
        kept = {k: v for k, v in details.items() if k not in unsaid}
        if kept:
            said = ", ".join(f"{k} {v}" for k, v in kept.items())
            thanks = "Thank them for the number in two or three words. " if "phone" in kept else ""  # #380
            # 30 Dec (live check: "I should have said so earlier: I already have your name saved")
            notes.append(
                f"The visitor gave this just now, in this message, and it is saved ({how}): {said}. {thanks}"
                "Take it as news, in a few words; never say that you had it already, and never ask for it "
                "again."
            )
        log.info(
            "website.contact_saved",
            how=how,
            fields=",".join(sorted(kept)),
            not_attached=",".join(lost) or None,
        )
        current_trail().set(contact_saved=f"{how}:{','.join(sorted(kept))}")
        return set(kept)

    async def _resolve(
        self,
        *,
        deal_id: uuid.UUID,
        text: str,
        doubt: Found,
        found: ContactText,
        notes: list[str],
        language: str,
        asked: set[str],
    ) -> ContactCheck:
        """A doubt: the stronger model reads it; saved when the model and the rules agree on exactly what the
        visitor wrote, else asked once (the question is kept only once it is shown)."""
        if doubt.doubt == "incomplete":  # #380: "+971 123": nothing to verify, ask for the whole number
            question = self.prompts.phrase(Phrase.PHONE_INCOMPLETE, language)
            log.info("website.contact_doubt", kind="phone", doubt="incomplete", asked=True)
            current_trail().set(contact_doubt="phone:incomplete")
            return ContactCheck(tuple(notes), question, None, {"asked": sorted(asked | {doubt.written})})
        # a slip, a forgotten "@", an unknown ending or a missing country code is always asked: the model
        # cannot settle it
        asked_anyway = doubt.doubt in ("typo_domain", "no_at", "no_country_code", "unknown_ending")
        reading = None if asked_anyway else await self._verify(text, doubt)
        agreed = _agreed(reading, doubt, found)
        if agreed is not None:
            await self._save(deal_id, {doubt.kind: agreed}, notes, how="model_checked")
            return ContactCheck(tuple(notes))
        if doubt.doubt == "not_theirs":
            told = await self._someone_else(deal_id, text, doubt, notes)
            return ContactCheck(tuple(notes), passed_on=told)
        candidate = _candidate(reading, doubt)
        if candidate is None:  # nothing readable: the assistant asks in its own words
            notes.append(
                "The visitor seems to have written an email we could not read: ask them to type it again."
            )
            log.info("website.contact_doubt", kind=doubt.kind, doubt=doubt.doubt, asked="unreadable")
            return ContactCheck(tuple(notes))
        question = confirm_text(self.prompts, doubt.kind, candidate, doubt.value, language)
        pending = {
            "kind": doubt.kind,
            "value": candidate,
            "written": doubt.value,
            "doubt": doubt.doubt,
            "asked": sorted(asked | {candidate, doubt.value} - {""}),
        }
        log.info(
            "website.contact_doubt",
            kind=doubt.kind,
            doubt=doubt.doubt,
            asked=True,
            **content(value=candidate),
        )
        current_trail().set(contact_doubt=f"{doubt.kind}:{doubt.doubt}")
        return ContactCheck(tuple(notes), confirm=question, value=candidate, pending=pending)

    async def _someone_else(self, deal_id: uuid.UUID, text: str, doubt: Found, notes: list[str]) -> bool:
        """#380 (26 Dec): "Send the quote to my manager, boss@othercompany.com" was answered with "is
        boss@othercompany.com your email address?". The salesperson decides whether anything goes there."""
        log.info("website.contact_someone_else", kind=doubt.kind, **content(value=doubt.value))
        asked = ChangeField(field="question", requested=text.strip()[:500])
        whose = f"{doubt.value} is someone else's {doubt.kind}, not the visitor's"
        try:
            await self.gateway.raise_change_request(deal_id, "question", text.strip()[:2000], (asked,), ROLE)
        except Exception as exc:
            log.warning("website.contact_someone_else_failed", **with_why({}, exc))
            notes.append(
                f"{whose}: never save it, never ask whether it is theirs, and promise nothing about it."
            )
            return False
        notes.append(
            f"{whose}: never save it and never ask whether it is theirs. Our salesperson has the request and "
            "decides: say so in one short sentence, then go on. Do not raise it again yourself."
        )
        return True

    async def _verify(self, text: str, doubt: Found) -> ContactReading | None:
        if self.model is None:
            return None
        rule = f"{doubt.kind} {doubt.value or '(unreadable)'} ({doubt.doubt}"
        rule += f"; maybe meant {doubt.suggestion})" if doubt.suggestion else ")"
        messages: list[BaseMessage] = [
            SystemMessage(VERIFY_PROMPT),
            HumanMessage(f"Visitor message: {text[:1000]}\nRules found: {rule}"),
        ]
        reading = await self._ask(self.model, ContactReading, messages, "address")
        if reading is not None:
            log.info(
                "website.contact_verified",
                sure=reading.sure,
                **content(email=reading.email, phone=reading.phone),
            )
        return reading

    async def _ask[T: BaseModel](
        self,
        model: ModelSet,
        schema: type[T],
        messages: list[BaseMessage],
        about: str,
        *,
        within: float | None = None,
    ) -> T | None:
        """One small question to the stronger model, within the AI budget and paid from it. None: it was not
        asked, or it failed; the visitor's words are never lost by that (the address is asked about, the name
        is left to the rules and the assistant)."""
        if self.budget_ok is not None and not await self.budget_ok():
            why = {"cause": "ai_spend_cap", "fix": FIXES["ai_spend_cap"]}
            log.info("website.contact_verify_skipped", about=about, **why)
            return None
        run = RunLog()
        config: RunnableConfig = {**(self.config or {})}
        before = list((self.config or {}).get("callbacks") or [])  # type: ignore[arg-type]
        config["callbacks"] = [*before, UsageMeter(run)]
        try:
            async with asyncio.timeout(within):
                return schema.model_validate(await model.structured(schema).ainvoke(messages, config))
        except Exception as exc:
            why = {"cause": "contact_read_failed", "fix": FIXES["contact_read_failed"]}
            log.warning("website.contact_verify_failed", about=about, error=type(exc).__name__, **why)
            return None
        finally:
            if self.spend is not None and run.cost_usd:
                try:
                    await self.spend(run.cost_usd)
                except Exception as exc:  # metering never fails the visitor's turn
                    log.warning("website.contact_verify_spend_failed", **with_why({}, exc))

    # ------------------------------------------------------------------------------------------------ store
    async def _take_pending(self, session_id: uuid.UUID) -> tuple[dict[str, Any] | None, set[str]]:
        """Last turn's open question (cleared now: answered this turn or never asked again) and every value
        already asked about this visit. Locked: two messages at once cannot both answer it."""
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            stmt = select(Visitor).where(Visitor.id == session_id).with_for_update()
            visitor = (await s.execute(stmt)).scalar_one_or_none()
            if visitor is None or not visitor.pending_contact:
                return None, set()
            state = dict(visitor.pending_contact)
            asked = {str(v) for v in state.get("asked") or []}
            visitor.pending_contact = {"asked": sorted(asked)} if asked else None
            return (state if "kind" in state else None), asked

    async def _note(self, deal_id: uuid.UUID, summary: str) -> None:
        try:
            await self.gateway.add_timeline(deal_id, "ai_note", summary, ROLE)
        except Exception as exc:
            log.warning("website.contact_note_failed", **with_why({}, exc))


async def set_pending(databases: Databases, session_id: uuid.UUID, pending: dict[str, Any]) -> None:
    """Keep the email or number the assistant asks about until the visitor's next message (also the enquiry
    desk's doubtful email, asked in the chat after the form); every value asked about is remembered for the
    visit, so it is never asked twice."""
    async with databases.transaction(LogicalDb.AGENTS) as s:
        stmt = select(Visitor).where(Visitor.id == session_id).with_for_update()
        visitor = (await s.execute(stmt)).scalar_one_or_none()
        if visitor is not None:
            before = {str(v) for v in (visitor.pending_contact or {}).get("asked") or []}
            values = {str(pending.get("value") or ""), str(pending.get("written") or "")} - {""}
            visitor.pending_contact = {
                **pending,
                "asked": sorted(before | values | set(pending.get("asked") or [])),
            }


async def remember_question(
    databases: Databases, session_id: uuid.UUID, check: ContactCheck, reply: str | None
) -> None:
    """The question is kept only when the reply that asks it went out (WP-H7 review: a hold line, a stopped
    turn or a reply cut for voice never showed it, and the next "ok" saved an unconfirmed address). Live
    check, 27 Dec: the AI's own "could you confirm your email is ...?" counts too; it did not, so the buyer's
    yes was not read, and they were told that our system had not accepted their address."""
    if check.pending is None or not check.confirm:
        return
    if not reply or not asks_to_confirm(reply, check.confirm, check.pending.get("value")):
        log.info("website.contact_question_not_shown", kind=check.pending.get("kind"))
        return
    await set_pending(databases, session_id, check.pending)


def confirm_text(prompts: PromptStore, kind: str, value: str, written: str, language: str) -> str:
    """The one fixed question: "did you mean <value>? You wrote <written>." for a slip, else "is <value> your
    email address / mobile number?"."""
    if kind == "phone":
        return prompts.phrase(Phrase.CONFIRM_PHONE, language).format(phone=_spaced(value))
    if written and written != value:
        return prompts.phrase(Phrase.CONFIRM_EMAIL_TYPO, language).format(suggestion=value, email=written)
    return prompts.phrase(Phrase.CONFIRM_EMAIL, language).format(email=value)


# ---------------------------------------------------------------------------------------------- pure helpers
def _region(deal: DealContext) -> str:
    """The country assumed for a number written without its code: the delivery country, else the UAE."""
    return next((r.delivery_country.upper() for r in deal.requirements if r.delivery_country), "AE")


def _sure(found: ContactText) -> dict[str, str]:
    """The addresses the rules are sure of."""
    out: dict[str, str] = {}
    if found.email is not None and found.email.sure:
        out["email"] = found.email.value
    if found.phone is not None and found.phone.sure:
        out["phone"] = found.phone.value
    if found.whatsapp is not None and found.whatsapp.sure:  # #380: beside the phone; never a chosen channel
        out["whatsapp"] = found.whatsapp.value
    return out


def _email_attempt(text: str) -> bool:
    """An address written in a way the rules could not read (the model reads it)."""
    return _ATTEMPT.search(text) is not None or (
        _PROVIDER_WORD.search(text) is not None and _MAIL_WORD.search(text) is not None
    )


def _doubt(found: ContactText) -> Found | None:
    """The first detail in doubt (the email before the phone)."""
    for f in (found.email, found.phone):
        if f is not None and not f.sure:
            return f
    return None


def _agreed(reading: ContactReading | None, doubt: Found, found: ContactText) -> str | None:
    """The value to save without asking: the model is sure, its reading passes the rules, and it is exactly
    one the rules found (never a correction such as gmial -> gmail, never a guessed country code)."""
    if reading is None or not reading.sure or doubt.doubt in ("typo_domain", "no_country_code"):
        return None
    if doubt.kind == "email" and reading.email:
        checked = check_email(reading.email)
        values = {f.value for f in found.emails}
        if checked is not None and checked.sure and checked.value in values:
            return checked.value
    if doubt.kind == "phone" and reading.phone:
        values = {f.value for f in found.phones}
        number = _e164(reading.phone)
        if number is not None and number in values and reading.phone.strip().startswith(("+", "00")):
            return number
    return None


def _candidate(reading: ContactReading | None, doubt: Found) -> str | None:
    """What to ask about: the likely meant address for a slip, else the rules' (or the model's) reading."""
    if doubt.kind == "email":
        if doubt.doubt == "spelled_out" and reading is not None and reading.email:
            heard = check_email(reading.email)  # "ismail underscore k at ...": the model joins it better
            if heard is not None:
                return heard.value
        if doubt.suggestion:
            return doubt.suggestion
        if doubt.value:
            return doubt.value
        checked = check_email(reading.email) if reading is not None and reading.email else None
        return checked.value if checked is not None else None
    return doubt.value or (_e164(reading.phone) if reading is not None and reading.phone else None)


def _e164(raw: str) -> str | None:
    try:
        number = phonenumbers.parse(raw, "AE")
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def _spaced(e164: str) -> str:
    """+917397737948 -> +91 73977 37948 (as people read it back)."""
    try:
        number = phonenumbers.parse(e164, None)
    except phonenumbers.NumberParseException:
        return e164
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL)

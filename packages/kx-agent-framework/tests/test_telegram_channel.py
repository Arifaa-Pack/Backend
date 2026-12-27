"""#116 (1 Dec): Telegram is a buyer channel like WhatsApp. The same conversation rules and guards, plain-text
replies (Telegram messages go out without parse_mode), and the stop and deletion paths carry channel
"telegram". These tests need no database; test_telegram_agents_db.py runs the whole turn on Postgres."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.messages import HumanMessage

from kx.agents.graphs.conversation import build_conversation_agent, final_reply
from kx.agents.guard.service import clip_for_channel
from kx.agents.handlers import AgentHandlers, ReplyAddress
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.service import AgentService, InboundTurn, scope_on_channel
from kx.agents.testing import FakeCrmGateway, RecordingSender, ScriptedChatModel, make_deal
from kx.core import events as ev
from kx.core.contracts import AiRole, Channel, DealContext, DealStage, OutboundKind
from kx.core.event_payloads import ChangeRequestClosed, MessageReceived, QuoteRejected, make_event
from kx.core.events import Event
from kx.core.identity import normalise_telegram, recipient_hash

CHAT_ID = normalise_telegram("987654321")  # the buyer's private chat with the bot
REG = AgentRegistry()
PROMPTS = DefaultPromptStore()


class TelegramChat:
    """The app's address book (automation.threads): the thread is the buyer's Telegram chat."""

    def __init__(self, contact_ref: uuid.UUID | None = None) -> None:
        self.contact_ref = contact_ref

    async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None:
        return ReplyAddress("telegram", CHAT_ID, self.contact_ref, "Asia/Dubai")

    async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None:
        return ReplyAddress("telegram", CHAT_ID, self.contact_ref, "Asia/Dubai")


class LinkedGateway(FakeCrmGateway):
    """The CRM links the Telegram chat to the buyer's contact, so it resolves to the buyer's deal."""

    def __init__(self, deal: DealContext) -> None:
        super().__init__(deal)
        self.resolved: list[tuple[str, str | None]] = []

    async def resolve_deal(
        self,
        channel: Channel,
        address: str | None,
        visitor_ref: uuid.UUID | None,
        current: uuid.UUID | None = None,
    ) -> uuid.UUID:
        self.resolved.append((channel, address))
        return self.deal.deal_id


def telegram_message(deal_ref: uuid.UUID | None, text: str, **extra: Any) -> Event:
    payload = MessageReceived(
        message_ref=uuid.uuid4(),
        thread_ref=extra.pop("thread_ref", uuid.uuid4()),
        channel="telegram",
        from_address_hash=recipient_hash("telegram", CHAT_ID),
        contact_ref=extra.pop("contact_ref", None),
        deal_ref=deal_ref,
        text=text,
        received_at=datetime.now(UTC),
        provider_message_id=f"{CHAT_ID}:42",  # chat id : message id (unique per chat only)
        **extra,
    )
    return make_event(ev.MESSAGE_RECEIVED, "inbound_message", payload.message_ref, payload)


def wired(gw: FakeCrmGateway, script: list[Any] | None = None) -> tuple[AgentService, AgentHandlers, Any]:
    """The service and handlers over no database: each test replaces the service call it reaches."""
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached: the service call is replaced
        gateway=gw,
        models=ModelRouter.static(ScriptedChatModel(script=script or [])),
    )
    sender = RecordingSender()
    handlers = AgentHandlers(
        databases=None,  # type: ignore[arg-type]  # the inbox wrapper is not used: handlers are called directly
        service=svc,
        sender=sender,
        addresses=TelegramChat(contact_ref=gw.deal.contact.contact_id),
    )
    return svc, handlers, sender


async def test_a_telegram_message_becomes_a_turn_whose_reply_leaves_on_telegram(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal = make_deal(DealStage.NEW)
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    turns: list[InboundTurn] = []

    async def handle_turn(turn: InboundTurn, deliver: Any) -> None:
        turns.append(turn)
        await deliver("Yes, we make them. How many pieces do you need?", "en")

    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    thread = uuid.uuid4()
    event = telegram_message(deal.deal_id, "Hi, do you make aluminium containers?", thread_ref=thread)
    await handlers._message(event)

    (turn,) = turns
    assert turn.channel == "telegram" and turn.thread_key == f"telegram:{thread}"
    assert turn.deal_id == deal.deal_id and not turn.stop_word
    (out,) = sender.sent
    assert out.channel == "telegram" and out.to_address == CHAT_ID  # the chat id, never from the model
    assert out.kind is OutboundKind.REPLY and out.requested_by == "agent:reply"
    assert out.idempotency_key == f"agent-reply:{event.event_id}"
    assert out.deal_ref == deal.deal_id and out.contact_ref == deal.contact.contact_id
    assert out.buyer_timezone == "Asia/Dubai" and out.language == "en"


async def test_without_a_deal_on_the_message_the_crm_resolves_the_telegram_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cross-channel: a buyer known on WhatsApp writes on Telegram; the CRM links the chat to the contact, so
    the turn runs on the buyer's one deal (whose other channels the turn then sees)."""
    deal = make_deal(DealStage.QUALIFIED)
    gw = LinkedGateway(deal)
    svc, handlers, _ = wired(gw)
    turns: list[InboundTurn] = []

    async def handle_turn(turn: InboundTurn, deliver: Any) -> None:
        turns.append(turn)

    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    await handlers._message(telegram_message(None, "It's Omar again, any news on my order?"))
    assert gw.resolved == [("telegram", CHAT_ID)]
    assert [(t.channel, t.deal_id) for t in turns] == [("telegram", deal.deal_id)]


async def test_a_stop_the_rules_caught_on_telegram_gets_no_ai_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """§8.1 steps 2-3: automation already suppressed the chat and sends the one confirmation itself."""
    deal = make_deal(DealStage.NEGOTIATION)
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    turns: list[InboundTurn] = []

    async def handle_turn(turn: InboundTurn, deliver: Any) -> None:
        turns.append(turn)

    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    await handlers._message(telegram_message(deal.deal_id, "STOP", opted_out=True))
    await handlers.last_resort(telegram_message(deal.deal_id, "STOP", opted_out=True))
    assert turns == [] and sender.sent == []


async def test_a_stop_word_in_a_telegram_sentence_goes_to_the_ai_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    svc, handlers, _ = wired(FakeCrmGateway(deal))
    turns: list[InboundTurn] = []

    async def handle_turn(turn: InboundTurn, deliver: Any) -> None:
        turns.append(turn)

    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    text = "please stop sending me offers here"
    await handlers._message(telegram_message(deal.deal_id, text, stop_in_sentence=True))
    assert [(t.channel, t.stop_word, t.text) for t in turns] == [("telegram", True, text)]


@pytest.mark.parametrize(
    ("scope", "channel", "expected"),
    [
        ("whatsapp", "telegram", "telegram"),  # "email me instead" written on Telegram stops Telegram
        ("whatsapp", "whatsapp", "whatsapp"),
        ("telegram", "telegram", "telegram"),
        # 3 Dec: a stop counts only on the channel it is said on
        ("phone", "telegram", None),  # "don't call me" written on Telegram: calls stop on a call
        ("email", "telegram", None),  # e-mail stops by e-mail
        ("all", "telegram", "telegram"),  # "stop all messages" on Telegram stops Telegram
        ("all", "email", "email"),
        ("all", "web_chat", None),  # the website chat is never stopped
    ],
)
def test_the_ai_stop_reading_follows_the_word_rules_on_telegram(
    scope: Any, channel: Channel, expected: str | None
) -> None:
    assert scope_on_channel(scope, channel) == expected


def test_telegram_replies_are_plain_text_and_capped_like_whatsapp() -> None:
    md = "Here are our trays:\n- **8325** with lid\n1. **8389** without\n## Next"
    assert clip_for_channel(md, "telegram") == "Here are our trays:\n8325 with lid\n8389 without\nNext"
    long = "We make it. " * 200
    clipped = clip_for_channel(long, "telegram")
    assert len(clipped) <= 1500 and clipped.endswith("We make it.")
    assert clip_for_channel(long, "whatsapp") == clipped


def ctx_for(deal: DealContext, role: AiRole, gw: FakeCrmGateway, language: str = "en") -> AgentContext:
    return AgentContext(
        deal=deal, spec=REG.get(role), channel="telegram", language=language, gateway=gw, prompts=PROMPTS
    )


def test_the_prompt_asks_for_plain_text_on_telegram() -> None:
    deal = make_deal(DealStage.NEW)
    facts = deal_facts(ctx_for(deal, AiRole.CONCIERGE, FakeCrmGateway(deal)))
    assert "Telegram: short paragraphs in plain text" in facts and "WhatsApp" not in facts


async def _converse(model: ScriptedChatModel, ctx: AgentContext, text: str) -> str | None:
    agent = build_conversation_agent(ModelSet(model))
    out = await agent.ainvoke({"messages": [HumanMessage(text)]}, context=ctx)
    return final_reply(out["messages"])


async def test_the_price_guard_holds_on_telegram() -> None:
    deal = make_deal(DealStage.NEGOTIATION, allowed=[("0.25", "line 1 unit price")])
    ctx = ctx_for(deal, AiRole.COMMUNICATION, FakeCrmGateway(deal))
    model = ScriptedChatModel(script=["Sure, AED 0.19 per piece.", "Our price is AED 0.25 per piece."])
    assert await _converse(model, ctx, "price?") == "Our price is AED 0.25 per piece."
    assert [(g.guard, g.action) for g in ctx.log.guard_events] == [("price_number", "rewritten")]

    model = ScriptedChatModel(script=["It costs AED 0.15 each.", "Okay, AED 0.14 then."])
    ctx = ctx_for(deal, AiRole.COMMUNICATION, FakeCrmGateway(deal))
    assert await _converse(model, ctx, "your lowest price?") == "Our team will confirm pricing shortly."
    assert ctx.log.blocked

    new = make_deal(DealStage.NEW)  # no approved price at all: any amount is refused, and no one is alerted
    ctx = ctx_for(new, AiRole.LEAD_QUALIFICATION, FakeCrmGateway(new))
    model = ScriptedChatModel(script=["It costs AED 0.15 each.", "Okay, AED 0.14 then."])
    early = await _converse(model, ctx, "your lowest price?")
    assert early is not None and "price comes with your quotation" in early and "0.1" not in early
    assert not ctx.log.blocked


async def test_the_claims_guard_holds_on_telegram() -> None:
    deal = make_deal(DealStage.NEW)
    ctx = ctx_for(deal, AiRole.CONCIERGE, FakeCrmGateway(deal))
    model = ScriptedChatModel(
        script=[
            "We hold ISO 9001 and BRC certification. How many pieces do you need?",
            "We are BRC certified. How many pieces do you need?",
        ]
    )
    reply = await _converse(model, ctx, "Are you certified?")
    assert reply is not None and "ISO" not in reply and "BRC" not in reply
    assert reply == (
        "Our team will confirm the certificates and production details for you. How many pieces do you need?"
    )


async def test_the_language_guard_holds_on_telegram() -> None:
    deal = make_deal(DealStage.NEW, language="ar")
    ctx = ctx_for(deal, AiRole.CONCIERGE, FakeCrmGateway(deal), language="ar")
    arabic = "نعم، نصنع علب الألمنيوم. كم قطعة تحتاج؟"
    model = ScriptedChatModel(script=["Yes, we make aluminium containers. How many do you need?", arabic])
    assert await _converse(model, ctx, "هل تصنعون علب الألمنيوم؟") == arabic
    assert [(g.guard, g.action) for g in ctx.log.guard_events] == [("language", "rewritten")]


async def test_a_quotation_outcome_is_told_on_the_deals_telegram_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal = make_deal(DealStage.QUOTATION)
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    channels: list[str] = []

    async def resume_quotation(deal_id: uuid.UUID, outcome: dict[str, Any], **kw: Any) -> None:
        channels.append(kw["channel"])
        await kw["deliver"]("Our team needs one more detail before the quotation.", "en")

    monkeypatch.setattr(svc, "resume_quotation", resume_quotation)
    payload = QuoteRejected(
        approval_ref=uuid.uuid4(), quote_ref=uuid.uuid4(), deal_ref=deal.deal_id, reason="lid size missing"
    )
    event = make_event(ev.QUOTE_REJECTED, "approval", payload.approval_ref, payload)
    await handlers._quote(event)
    assert channels == ["telegram"]
    (out,) = sender.sent
    assert (out.channel, out.to_address, out.idempotency_key) == (
        "telegram",
        CHAT_ID,
        f"agent-quote:{event.event_id}",
    )


async def test_a_declined_change_is_told_on_telegram(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    channels: list[str] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        channels.append(kw["channel"])
        await kw["deliver"]("Our team cannot change the lid colour this time.", "en")

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    payload = ChangeRequestClosed(
        deal_ref=deal.deal_id,
        change_request_ref=uuid.uuid4(),
        status="declined",
        decline_reason="the colour needs a new mould",
    )
    event = make_event(ev.CHANGE_REQUEST_CLOSED, "change_request", payload.change_request_ref, payload)
    await handlers._change_closed(event)
    assert channels == ["telegram"]
    assert [(o.channel, o.to_address) for o in sender.sent] == [("telegram", CHAT_ID)]


@pytest.mark.parametrize("told_already", [False, True])
async def test_the_salespersons_answer_is_passed_on_where_the_buyer_talks_to_us(
    monkeypatch: pytest.MonkeyPatch, told_already: bool
) -> None:
    """#376 (26 Dec): a promise only with a real task: the answer comes back to the buyer, once."""
    deal = make_deal(DealStage.QUALIFIED)
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    instructions: list[str] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        instructions.append(instruction)
        await kw["deliver"]("We make about two million pieces a month. Which size do you need?", "en")

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    payload = ChangeRequestClosed(
        deal_ref=deal.deal_id,
        change_request_ref=uuid.uuid4(),
        status="resolved",
        question="What is your monthly capacity?",
        answer=None if told_already else "About two million pieces a month.",
    )
    event = make_event(ev.CHANGE_REQUEST_CLOSED, "change_request", payload.change_request_ref, payload)
    await handlers._change_closed(event)
    if told_already:  # the salesperson told the buyer: the AI sends nothing
        assert instructions == [] and sender.sent == []
        return
    assert "monthly capacity?" in instructions[0] and "About two million" in instructions[0]
    assert [(o.channel, o.to_address) for o in sender.sent] == [("telegram", CHAT_ID)]


async def test_a_taken_over_telegram_chat_hears_nothing_about_a_declined_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D65: a person took the Telegram chat over, so they tell the buyer there themselves."""
    deal = make_deal(DealStage.NEGOTIATION).model_copy(update={"quiet_channels": ("telegram",)})
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    told: list[str] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        told.append(instruction)

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    payload = ChangeRequestClosed(
        deal_ref=deal.deal_id, change_request_ref=uuid.uuid4(), status="declined", decline_reason="no"
    )
    await handlers._change_closed(
        make_event(ev.CHANGE_REQUEST_CLOSED, "change_request", payload.change_request_ref, payload)
    )
    assert told == [] and sender.sent == []


async def test_the_price_guard_says_what_it_did_in_the_logs() -> None:
    """WP-G4b (8 Dec): a rewrite is INFO, a block WARNING; the refused figures only with KX_LOG_CONTENT."""
    from structlog.testing import capture_logs

    from kx.core.logging import configure_logging

    configure_logging("INFO", json=True)  # content off: no figures in the line
    deal = make_deal(DealStage.NEGOTIATION, allowed=[("0.25", "line 1 unit price")])
    ctx = ctx_for(deal, AiRole.COMMUNICATION, FakeCrmGateway(deal))
    model = ScriptedChatModel(script=["It costs AED 0.15 each.", "Okay, AED 0.14 then."])
    with capture_logs() as logs:
        await _converse(model, ctx, "your lowest price?")
    (line,) = [e for e in logs if e["event"] == "guard.price"]
    assert (line["action"], line["log_level"], line["kind"]) == ("blocked", "warning", "price_number")
    assert "refused" not in line and "0.14" not in str(logs)

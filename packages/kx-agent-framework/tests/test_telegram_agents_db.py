"""#116 (1 Dec): a Telegram turn end to end on Postgres. The buyer's Telegram message is answered on Telegram, in
plain text, through the same router, guards (price, claims, language) and run bookkeeping as WhatsApp; the stop
and deletion paths record channel "telegram"; a buyer known on WhatsApp keeps the deal's context on Telegram;
agents_0008 lets the conversation be stored, and its downgrade keeps what is stored."""

from __future__ import annotations

import importlib.util
import pathlib
import uuid
from datetime import UTC, datetime
from types import ModuleType
from typing import Any

import psycopg
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from kx.agents.graphs.deal import BuyerAsk
from kx.agents.handlers import AgentHandlers, ReplyAddress
from kx.agents.llm.service import ModelRouter
from kx.agents.orm import Conversation
from kx.agents.runtime.questions import QuestionRead
from kx.agents.runtime.service import AgentService, ConfirmAnswer, InboundTurn
from kx.agents.testing import (
    INTRO,
    INTRO_AR,
    FakeCrmGateway,
    RecordingSender,
    ScriptedChatModel,
    make_deal,
    tool_call,
)
from kx.core import events as ev
from kx.core.contracts import Channel, DealContext, DealStage, OutboundKind
from kx.core.event_payloads import MessageReceived, make_event
from kx.core.events import Event
from kx.core.identity import normalise_telegram, recipient_hash
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
AGENTS = LogicalDb.AGENTS
CHAT_ID = normalise_telegram("987654321")  # the buyer's private chat with the bot
MIGRATION = (
    pathlib.Path(__file__).resolve().parents[3]
    / "apps/arifaa-pack/src/arifaa_pack/migrations/agents/versions/0008_telegram_channel.py"
)


class TelegramChat:
    """The app's address book (automation.threads): the thread is the buyer's Telegram chat."""

    async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None:
        return ReplyAddress("telegram", CHAT_ID)

    async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None:
        return ReplyAddress("telegram", CHAT_ID)


class LinkedGateway(FakeCrmGateway):
    """The CRM links the Telegram chat to the contact known on WhatsApp: both resolve to the one deal."""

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


def telegram_message(deal_ref: uuid.UUID | None, words: str, **extra: Any) -> Event:
    payload = MessageReceived(
        message_ref=uuid.uuid4(),
        thread_ref=extra.pop("thread_ref", uuid.uuid4()),
        channel="telegram",
        from_address_hash=recipient_hash("telegram", CHAT_ID),
        contact_ref=None,
        deal_ref=deal_ref,
        text=words,
        received_at=datetime.now(UTC),
        provider_message_id=f"{CHAT_ID}:{uuid.uuid4().int % 10**6}",  # chat id : message id
        **extra,
    )
    return make_event(ev.MESSAGE_RECEIVED, "inbound_message", payload.message_ref, payload)


def service(databases: Any, gw: FakeCrmGateway, model: ScriptedChatModel) -> AgentService:
    # no deal-page summary: it would take the next scripted answer after the reply
    return AgentService(
        databases=databases, gateway=gw, models=ModelRouter.static(model), deal_summaries=False
    )


def wired(
    databases: Any, gw: FakeCrmGateway, *script: Any
) -> tuple[AgentHandlers, RecordingSender, ScriptedChatModel]:
    model = ScriptedChatModel(script=list(script))
    sender = RecordingSender()
    handlers = AgentHandlers(
        databases=databases, service=service(databases, gw, model), sender=sender, addresses=TelegramChat()
    )
    return handlers, sender, model


async def _run_status(databases: Any, event: Event) -> str:
    async with databases.transaction(AGENTS) as s:
        sql = text("SELECT status FROM agent_runs WHERE trigger_event_id = :e")
        return str((await s.execute(sql, {"e": event.event_id})).scalar_one())


async def test_a_telegram_message_is_answered_on_telegram_in_plain_text(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    handlers, sender, model = wired(databases, gw, "**Yes**, we make them.\n- Which size do you need?")
    thread = uuid.uuid4()
    event = telegram_message(deal.deal_id, "Hi, do you make aluminium containers?", thread_ref=thread)
    assert await handlers.dispatch(event)
    assert await handlers.dispatch(event)  # a redelivered event: no second answer

    (out,) = sender.sent
    assert (out.channel, out.to_address, out.kind) == ("telegram", CHAT_ID, OutboundKind.REPLY)
    assert out.body == f"{INTRO} Yes, we make them.\nWhich size do you need?"  # plain text; #229 intro
    assert out.idempotency_key == f"agent-reply:{event.event_id}"
    assert "Telegram: short paragraphs in plain text" in str(model.calls[0][0].content)
    # the CRM records the inbound Telegram message itself (message.received); the reply goes on the timeline
    assert ("record_message", "in") not in gw.calls and ("record_message", "out") in gw.calls
    async with databases.transaction(AGENTS) as s:
        conv = (
            await s.execute(select(Conversation).where(Conversation.deal_ref == deal.deal_id))
        ).scalar_one()
    assert (conv.channel, conv.langgraph_thread_id) == ("telegram", f"telegram:{thread}")
    assert await _run_status(databases, event) == "ok"


async def test_a_price_the_deal_does_not_allow_never_reaches_telegram(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)  # no approved price: any amount is refused
    gw = FakeCrmGateway(deal)
    handlers, sender, _ = wired(databases, gw, "They cost AED 0.15 each.", "Fine, AED 0.14 each.")
    event = telegram_message(deal.deal_id, "Hi, do you make aluminium containers?")
    assert await handlers.dispatch(event)
    # WP-H3 (15 Dec): the guard's line, then the next question (the chat never stops on a fixed line)
    ((channel, body),) = [(o.channel, o.body) for o in sender.sent]
    # 27 Dec: before a quotation there is no price to hand over about, so nobody is alerted
    assert channel == "telegram" and body.startswith(f"{INTRO} The price comes with your quotation")
    assert body.endswith("?") and "0.1" not in body
    assert ("pause_ai", "exception") not in gw.calls

    quoted = make_deal(DealStage.QUOTATION, allowed=[("0.25", "line 1 unit price")])
    gw = FakeCrmGateway(quoted)
    asks = BuyerAsk(intent="question")
    handlers, sender, _ = wired(databases, gw, asks, "They cost AED 0.15 each.", "Fine, AED 0.14 each.")
    event = telegram_message(quoted.deal_id, "And the lids?")
    assert await handlers.dispatch(event)
    (out,) = sender.sent
    assert "Our team will confirm pricing shortly." in (out.body or "") and "0.1" not in (out.body or "")
    assert ("pause_ai", "exception") in gw.calls  # D27: the salesperson takes the deal
    assert await _run_status(databases, event) == "blocked"


async def test_an_invented_certificate_never_reaches_telegram(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    handlers, sender, _ = wired(
        databases,
        gw,
        "We hold ISO 9001 and BRC certification. How many pieces do you need?",
        "We are BRC certified. How many pieces do you need?",
    )
    assert await handlers.dispatch(telegram_message(deal.deal_id, "Are you certified?"))
    (out,) = sender.sent
    assert out.channel == "telegram" and "ISO" not in (out.body or "") and "BRC" not in (out.body or "")
    assert out.body == (
        f"{INTRO} Our team will confirm the certificates and production details for you. How many pieces do "
        "you need?"
    )
    assert ("pause_ai", "exception") not in gw.calls  # #117: a claims rewrite never hands the deal over


async def test_an_arabic_buyer_on_telegram_is_answered_in_arabic(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    arabic = "نعم، نصنع علب الألمنيوم. كم قطعة تحتاج؟"
    handlers, sender, _ = wired(
        databases, gw, "Yes, we make aluminium containers. How many do you need?", arabic
    )
    assert await handlers.dispatch(telegram_message(deal.deal_id, "مرحبا، هل تصنعون علب الألمنيوم؟"))
    (out,) = sender.sent
    assert (out.channel, out.body, out.language) == ("telegram", f"{INTRO_AR} {arabic}", "ar")


STOP_Q = "Do you want us to stop messaging you here?"
DELETE_Q = "Do you want us to delete your data and stop contacting you?"


async def test_stop_on_telegram_asks_first_and_a_yes_stops_telegram_only(databases: Any) -> None:
    """#302 (16 Dec): the exact word is passed on as a stop word; the AI asks once on Telegram and only the
    buyer's yes stops it, on Telegram only (3 Dec)."""
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    handlers, sender, _ = wired(databases, gw, ConfirmAnswer(answer="yes"))
    thread = uuid.uuid4()
    assert await handlers.dispatch(telegram_message(deal.deal_id, "/stop", stop_word=True, thread_ref=thread))
    assert [m.body for m in sender.sent] == [STOP_Q] and not [c for c in gw.calls if c[0] == "record_opt_out"]
    assert await handlers.dispatch(telegram_message(deal.deal_id, "yes", thread_ref=thread))
    stop = {"scope": "telegram", "words": "yes", "reason": None, "channel": "telegram"}
    assert ("record_opt_out", stop) in gw.calls and len(sender.sent) == 1  # automation confirms


async def test_a_stop_in_other_words_on_telegram_is_read_by_the_ai_and_asked_first(databases: Any) -> None:
    """#302: "stop the messages here" is read by the AI (no word list); it asks the same question."""
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    words = "stop the messages here please"
    model = ScriptedChatModel(
        script=[tool_call("record_stop", {"words": words}), "Sure.", ConfirmAnswer(answer="yes")]
    )
    svc, thread = service(databases, gw, model), f"telegram:{uuid.uuid4()}"

    def said(text: str) -> InboundTurn:
        return InboundTurn(
            channel="telegram",
            text=text,
            deal_id=deal.deal_id,
            thread_key=thread,
            trigger_event=ev.MESSAGE_RECEIVED,
            trigger_event_id=uuid.uuid4(),
        )

    assert (await svc.handle_turn(said(words))).reply == STOP_Q
    await svc.handle_turn(said("yes"))
    stops = [c[1] for c in gw.calls if c[0] == "record_opt_out"]
    assert stops == [{"scope": "telegram", "words": "yes", "reason": None, "channel": "telegram"}]


async def test_a_deletion_request_on_telegram_asks_then_stops_every_channel(databases: Any) -> None:
    """#303 (16 Dec): the AI reads the request in any wording and asks once; on yes every channel stops (the
    CRM hides the data at once and erases it after 30 days); the stop says where the buyer asked."""
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    words = "Please delete my data"
    handlers, sender, _ = wired(
        databases,
        gw,
        BuyerAsk(intent="other"),  # after a quote the deal graph reads first: not about the quotation
        tool_call("record_stop", {"words": words, "delete_data": True}),
        "Okay.",
        ConfirmAnswer(answer="yes"),
    )
    thread = uuid.uuid4()
    assert await handlers.dispatch(telegram_message(deal.deal_id, words, thread_ref=thread))
    assert [m.body for m in sender.sent] == [DELETE_Q]
    assert await handlers.dispatch(telegram_message(deal.deal_id, "yes", thread_ref=thread))
    assert (
        "record_opt_out",
        {"scope": "all", "words": "yes", "reason": None, "channel": "telegram"},
    ) in gw.calls


async def test_a_buyer_known_on_whatsapp_keeps_the_deal_context_on_telegram(databases: Any) -> None:
    """#113 rule 7 across channels: once the CRM links the Telegram chat to the contact, the Telegram turn runs
    on the buyer's deal and sees what they told us on WhatsApp; each chat keeps its own conversation."""
    deal = make_deal(DealStage.NEW)
    gw = LinkedGateway(deal)
    # "Thank you, noted." asks nothing while the product is still open: our question for it is read first
    model = ScriptedChatModel(
        script=[
            "Thank you, noted.",
            QuestionRead(verdict="needed"),
            "Yes, I have your request. Anything else?",
        ]
    )
    svc = service(databases, gw, model)
    await svc.handle_turn(
        InboundTurn(
            channel="whatsapp",
            text="We need 20,000 pcs to Dubai",
            deal_id=deal.deal_id,
            thread_key=f"whatsapp:{uuid.uuid4()}",
            trigger_event=ev.MESSAGE_RECEIVED,
            trigger_event_id=uuid.uuid4(),
        )
    )
    sender = RecordingSender()
    handlers = AgentHandlers(databases=databases, service=svc, sender=sender, addresses=TelegramChat())
    assert await handlers.dispatch(telegram_message(None, "Hi, it's Omar from Gulf Foods. Any news?"))

    assert gw.resolved == [("telegram", CHAT_ID)]
    assert "[whatsapp] Buyer: We need 20,000 pcs to Dubai" in str(model.calls[-1][0].content)
    assert [(o.channel, o.to_address, o.body) for o in sender.sent] == [
        ("telegram", CHAT_ID, f"{INTRO} Yes, I have your request. Anything else?")  # each chat's first reply
    ]
    async with databases.transaction(AGENTS) as s:
        rows = await s.execute(select(Conversation.channel).where(Conversation.deal_ref == deal.deal_id))
        assert sorted(rows.scalars()) == ["telegram", "whatsapp"]


async def test_a_telegram_conversation_is_stored_and_an_unknown_channel_is_refused(databases: Any) -> None:
    async with databases.transaction(AGENTS) as s:
        s.add(Conversation(channel="telegram", langgraph_thread_id=f"telegram:{uuid.uuid4()}"))
    with pytest.raises(IntegrityError):
        async with databases.transaction(AGENTS) as s:
            s.add(Conversation(channel="sms", langgraph_thread_id=f"sms:{uuid.uuid4()}"))


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_agents_0008_telegram", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_downgrade_keeps_telegram_conversations_and_refuses_new_ones(
    pg_databases: dict[str, str],
) -> None:
    """agents_0008 down and up again inside one transaction that is rolled back (the shared test database is
    left as it was): the stored Telegram conversation survives the downgrade, a new one is refused, and the
    upgrade allows it again."""
    mig = _migration()
    assert (mig.revision, mig.down_revision) == ("agents_0008", "agents_0007")
    insert = "INSERT INTO agents.conversations (channel, langgraph_thread_id) VALUES ('telegram', %s)"
    dsn = pg_databases["agents"].replace("postgresql+asyncpg://", "postgresql://", 1)
    with psycopg.connect(dsn) as c:
        c.execute(insert, (f"telegram:{uuid.uuid4()}",))
        c.execute(str(mig.DOWNGRADE_SQL).encode())
        with pytest.raises(psycopg.errors.CheckViolation), c.transaction():
            c.execute(insert, (f"telegram:{uuid.uuid4()}",))
        c.execute(str(mig.SQL).encode())
        c.execute(insert, (f"telegram:{uuid.uuid4()}",))
        c.rollback()


async def test_the_enquiry_list_is_kept_once_in_the_ais_history(databases: Any) -> None:
    """26 Dec (#365): the list a phone gets when it opens the link is the AI's last turn in that chat, so "the
    second one" makes sense to the model; a redelivered event keeps it once, and staff read it on the deal."""
    deal = make_deal(DealStage.QUALIFIED)
    gw = FakeCrmGateway(deal)
    svc = AgentService(
        databases=databases, gateway=gw, models=ModelRouter.static(ScriptedChatModel(script=[]))
    )
    thread = f"telegram:{uuid.uuid4()}"
    for _ in range(2):
        await svc.keep_sent(deal, "telegram", thread, "Your latest enquiry ...")
    async with databases.transaction(AGENTS) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT t.speaker, t.text FROM agents.turns t JOIN agents.conversations c "
                    "ON c.id = t.conversation_id WHERE c.langgraph_thread_id = :k"
                ),
                {"k": thread},
            )
        ).all()
    assert [tuple(r) for r in rows] == [("ai", "Your latest enquiry ...")]
    assert len([c for c in gw.calls if c[0] == "record_message"]) == 1

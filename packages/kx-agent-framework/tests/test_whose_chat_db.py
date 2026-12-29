"""28 Dec (Hamthan, live test: fix.md 1, 3 and 30): whose chat it is.

One Telegram account was used by three buyers, and the AI had one memory for all of them: a new visitor read the
products and the price of the buyer before them. Now each buyer has a memory of their own in a chat; a new
visitor on a saved buyer's account is asked "have you ordered with us before?" and nothing of the saved buyer is
said before the yes; a website chat on a saved buyer's enquiry reads only itself, and what it asks to stop or
delete goes to our team."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from test_telegram_agents_db import CHAT_ID, TelegramChat, telegram_message

from kx.agents.handlers import AgentHandlers
from kx.agents.llm.service import ModelRouter
from kx.agents.orm import Conversation, Turn
from kx.agents.roles.registry import Phrase
from kx.agents.runtime.links import ChannelLinks
from kx.agents.runtime.service import AgentService, ConfirmAnswer, InboundTurn
from kx.agents.site.models import visit_thread
from kx.agents.testing import FakeCrmGateway, RecordingSender, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import BuyerEnquiries, Channel, DealContext, DealStage
from kx.core.errors import NotFound
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
AGENTS = LogicalDb.AGENTS
ASKED = "Have you ordered with us before?"


class TwoBuyers(FakeCrmGateway):
    """A CRM with several deals: one Telegram account, two buyers."""

    def __init__(self, *deals: DealContext) -> None:
        super().__init__(deals[0])
        self.deals = {d.deal_id: d for d in deals}
        self.on = deals[0].deal_id

    async def deal_context(self, deal_id: uuid.UUID) -> DealContext:
        if deal_id not in self.deals:
            raise NotFound("deal not found")
        return self.deals[deal_id]

    async def resolve_deal(
        self,
        channel: Channel,
        address: str | None,
        visitor_ref: uuid.UUID | None,
        current: uuid.UUID | None = None,
    ) -> uuid.UUID:
        return self.on

    def now_of(self, deal: DealContext, contact_id: uuid.UUID, *records: uuid.UUID) -> DealContext:
        """The enquiry is another buyer's now, with the records that turned out to be them."""
        contact = deal.contact.model_copy(update={"contact_id": contact_id, "records": records})
        self.deals[deal.deal_id] = moved = deal.model_copy(update={"contact": contact})
        return moved


def _service(databases: Any, gw: FakeCrmGateway, *script: Any) -> tuple[AgentService, ScriptedChatModel]:
    model = ScriptedChatModel(script=list(script))
    svc = AgentService(
        databases=databases, gateway=gw, models=ModelRouter.static(model), deal_summaries=False
    )
    return svc, model


def _handlers(databases: Any, svc: AgentService) -> tuple[AgentHandlers, RecordingSender]:
    sender = RecordingSender()
    return AgentHandlers(databases=databases, service=svc, sender=sender, addresses=TelegramChat()), sender


def _turn(deal: DealContext, words: str, thread_key: str, channel: Channel = "telegram") -> InboundTurn:
    return InboundTurn(
        channel=channel,
        text=words,
        deal_id=deal.deal_id,
        thread_key=thread_key,
        trigger_event="test.message",
        trigger_event_id=uuid.uuid4(),
    )


def _read(model: ScriptedChatModel, call: int = -1) -> str:
    return "\n".join(str(m.content) for m in model.calls[call])


# ------------------------------------------------------------------- one memory per buyer (fix.md 30)
async def test_each_buyer_of_one_account_has_a_memory_of_their_own(databases: Any) -> None:
    sophina, eddie = make_deal(DealStage.NEW), make_deal(DealStage.NEW)
    gw = TwoBuyers(sophina, eddie)
    svc, model = _service(databases, gw, "Trays, nice! How many?", "Welcome! How many pizza boxes?", "Yes?")
    handlers, _ = _handlers(databases, svc)
    thread = uuid.uuid4()
    chat = f"telegram:{thread}"
    await handlers._message(telegram_message(sophina.deal_id, "Round trays for Ajman", thread_ref=thread))
    await handlers._message(telegram_message(eddie.deal_id, "Pizza boxes please", thread_ref=thread))
    assert "trays for Ajman" not in _read(model)  # the colleague's chat with us is not this buyer's
    await handlers._message(telegram_message(sophina.deal_id, "300 units", thread_ref=thread))
    assert "Round trays for Ajman" in _read(model) and "Pizza boxes please" not in _read(model)
    assert await svc.memory_key(chat, sophina.deal_id) == chat  # the first buyer keeps the chat's own memory
    assert await svc.memory_key(chat, eddie.deal_id) == f"{chat}#{eddie.contact.contact_id}"


async def test_all_the_enquiries_of_one_buyer_share_their_memory(databases: Any) -> None:
    first = make_deal(DealStage.QUOTATION)
    second = make_deal(DealStage.NEW).model_copy(update={"contact": first.contact})
    svc, _ = _service(databases, TwoBuyers(first, second), "Noted! Anything else?")
    chat = f"telegram:{uuid.uuid4()}"
    await svc.handle_turn(_turn(first, "about my first order", await svc.memory_key(chat, first.deal_id)))
    assert await svc.memory_key(chat, second.deal_id) == chat


async def test_a_visitor_who_is_a_saved_buyer_takes_the_memory_along(databases: Any) -> None:
    deal, saved = make_deal(DealStage.NEW), uuid.uuid4()
    gw = TwoBuyers(deal)
    svc, model = _service(databases, gw, "Pizza boxes, great! How many?", "300 it is! Where to?")
    chat = f"telegram:{uuid.uuid4()}"
    await svc.handle_turn(_turn(deal, "Pizza boxes please", chat))
    joined = gw.now_of(deal, saved, deal.contact.contact_id)
    assert await svc.memory_key(chat, deal.deal_id) == chat
    await svc.handle_turn(_turn(joined, "300 units", chat))
    assert "Pizza boxes please" in _read(model)
    async with databases.transaction(AGENTS) as s:
        ref = await s.scalar(select(Conversation.contact_ref).where(Conversation.langgraph_thread_id == chat))
    assert ref == saved  # so the visitor's old record may go: the memory is the buyer's


async def test_the_deal_moved_to_another_buyer_starts_a_memory_of_its_own(databases: Any) -> None:
    """A colleague pressed "Not the same buyer" (091): Sophina's memory stays hers."""
    deal = make_deal(DealStage.NEW)
    gw = TwoBuyers(deal)
    svc, _ = _service(databases, gw, "How many?")
    chat = f"telegram:{uuid.uuid4()}"
    await svc.handle_turn(_turn(deal, "Foil please", chat))
    eddie = gw.now_of(deal, uuid.uuid4())
    assert await svc.memory_key(chat, deal.deal_id) == f"{chat}#{eddie.contact.contact_id}"


async def test_another_buyers_turns_on_the_same_deal_are_not_read(databases: Any) -> None:
    """#113 rule 7 still holds for one buyer (their WhatsApp is known on Telegram), never across two."""
    deal = make_deal(DealStage.NEW)
    gw = TwoBuyers(deal)
    svc, model = _service(databases, gw, "How many?", "Hello! What do you need?", "Sure! Which size?")
    await svc.handle_turn(_turn(deal, "Foil for Sophina", f"whatsapp:{uuid.uuid4()}", "whatsapp"))
    await svc.handle_turn(_turn(deal, "hi there", f"telegram:{uuid.uuid4()}"))
    assert "Foil for Sophina" in _read(model)
    eddie = gw.now_of(deal, uuid.uuid4())
    await svc.handle_turn(_turn(eddie, "hi again", f"telegram:{uuid.uuid4()}"))
    assert "Foil for Sophina" not in _read(model)


# ------------------------------------------------------------------- "have you ordered before?" (fix.md 1)
@pytest.mark.parametrize("said", ["yes", "no", "other"])
async def test_the_question_is_asked_once_and_only_a_yes_joins(databases: Any, said: str) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    gw.ask_known, gw.enquiries = True, BuyerEnquiries()
    svc, model = _service(
        databases,
        gw,
        "Welcome to Telegram! Which size?",
        ConfirmAnswer(answer=said),
        "Great! How many?",
        "Yes?",
    )
    svc.channel_links = ChannelLinks("s" * 32, "@ArifaPackbot")
    handlers, sender = _handlers(databases, svc)
    thread, url = uuid.uuid4(), svc.channel_links.telegram_url(deal.deal_id)
    assert url is not None
    payload = url.partition("start=")[2]
    await handlers._message(telegram_message(None, "Hello", thread_ref=thread, start_payload=payload))
    assert (
        sender.sent[-1].body.endswith(f"Welcome to Telegram! {ASKED}")
        and sender.sent[-1].to_address == CHAT_ID
    )
    assert "Never say or hint that this account" in _read(model)
    await handlers._message(telegram_message(deal.deal_id, "their words", thread_ref=thread))
    assert ASKED in _read(model, 1)  # the AI reads their words as the answer to our question
    assert [c[1] for c in gw.calls if c[0] == "answer_known"] == ([said] if said != "other" else [])
    await handlers._message(telegram_message(deal.deal_id, "yes", thread_ref=thread))
    assert len(model.calls) == 4  # not asked again, so nothing more is read as its answer


# ------------------------------------------------------------------- a website chat that is not the buyer's own
async def test_a_guest_chat_reads_only_itself(databases: Any) -> None:
    deal = make_deal(DealStage.QUOTATION)
    gw = TwoBuyers(deal)
    svc, model = _service(
        databases, gw, "Here is your price list.", "Hello! What do you need?", "Happy to help!"
    )
    await svc.handle_turn(_turn(deal, "my earlier price please", f"telegram:{uuid.uuid4()}"))
    guest = deal.contact.model_copy(update={"guest": True, "name": None})
    gw.deals[deal.deal_id] = seen = deal.model_copy(update={"contact": guest})
    visit = uuid.uuid4()
    web = svc.for_visit(visit)
    assert gw.visits == [visit] and web.gateway is gw and svc.visit is None
    before = len(model.calls)
    await web.handle_turn(_turn(seen, "hello from the website", visit_thread(visit), "web_chat"))
    read = "\n".join(_read(model, n) for n in range(before, len(model.calls)))
    assert "my earlier price" not in read and "price list" not in read
    assert "never say or hint what we have on record" in read
    transcript = await web._transcript(seen)
    assert (
        transcript is not None and "hello from the website" in transcript and "price list" not in transcript
    )


async def test_a_deletion_asked_in_a_guest_chat_goes_to_our_team(databases: Any) -> None:
    """Whoever opened the website link need not be the buyer: nothing of the saved buyer is stopped or erased."""
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    gw.unproven = True
    svc, _ = _service(
        databases,
        gw,
        tool_call("record_stop", {"words": "delete my data", "delete_data": True}),
        "Okay.",
        ConfirmAnswer(answer="yes"),
        "Sure! Which size?",
    )
    visit = uuid.uuid4()
    web, thread = svc.for_visit(visit), visit_thread(visit)
    asked = await web.handle_turn(_turn(deal, "delete my data", thread, "web_chat"))
    assert asked.reply == "Do you want us to delete your data and stop contacting you?"
    done = await web.handle_turn(_turn(deal, "yes", thread, "web_chat"))
    assert done.reply == "Our team has your request and will take care of it."
    assert not done.log.stopped and done.status == "ok"
    async with databases.transaction(AGENTS) as s:
        rows = await s.execute(
            select(Turn.speaker, Turn.text)
            .join(Conversation, Conversation.id == Turn.conversation_id)
            .where(Conversation.langgraph_thread_id == thread)
            .order_by(Turn.turn_no)
        )
        assert [tuple(r) for r in rows][-2:] == [("buyer", "yes"), ("ai", done.reply)]
    assert (await web.handle_turn(_turn(deal, "containers?", thread, "web_chat"))).reply  # the chat goes on


async def test_the_details_before_the_link_are_asked_for_as_the_system_noted(databases: Any) -> None:
    """fix.md 25: "already asked" is counted by the system. Twice at most, and never a block."""
    deal = make_deal(DealStage.NEW)
    nameless = deal.contact.model_copy(update={"name": None, "has_phone": False, "has_email": False})
    gw = FakeCrmGateway(deal.model_copy(update={"contact": nameless}))
    link, linked = tool_call("offer_telegram_link", {}), "Here you go! https://t.me/ArifaPackbot?start=x"
    svc, _ = _service(databases, gw, link, "Telegram, great!", link, "Thanks!", link, linked)
    svc.channel_links = ChannelLinks("s" * 32, "@ArifaPackbot")
    visit = uuid.uuid4()
    web, thread = svc.for_visit(visit), visit_thread(visit)

    async def said(words: str) -> str:
        return (await web.handle_turn(_turn(gw.deal, words, thread, "web_chat"))).reply or ""

    assert "May I have your name and a phone number or email first?" in await said("telegram please")
    named = nameless.model_copy(update={"name": "Eddie"})
    gw.deal = gw.deal.model_copy(update={"contact": named})
    assert "May I have a phone number or email too?" in await said("I'm Eddie")
    assert "https://t.me/" in await said("I would rather not say")


# ------------------------------------------------------------------- whose message it is (29 Dec)
async def test_an_address_typed_on_the_website_sees_that_website_chat_only(databases: Any) -> None:
    """The CRM knows the address only from a website chat that was joined to a saved buyer: every tool and
    reading of the turn goes through that visit, and the reply is theirs, not the saved buyer's."""
    deal, visit = make_deal(DealStage.NEW), uuid.uuid4()
    gw = TwoBuyers(deal)
    gw.chat_visit = visit
    svc, _ = _service(databases, gw, "Pizza boxes, great! How many?")
    handlers, sender = _handlers(databases, svc)
    await handlers._message(telegram_message(deal.deal_id, "Pizza boxes please"))
    assert gw.visits == [visit] and gw.chats == [("telegram", CHAT_ID, deal.deal_id)]
    (sent,) = sender.sent
    assert (sent.to_address, sent.contact_ref) == (CHAT_ID, deal.contact.contact_id)


async def test_a_buyer_of_their_own_is_no_guest(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = TwoBuyers(deal)
    svc, _ = _service(databases, gw, "Pizza boxes, great! How many?")
    handlers, _ = _handlers(databases, svc)
    await handlers._message(telegram_message(None, "Pizza boxes please"))
    assert gw.visits == [] and gw.chats == [("telegram", CHAT_ID, None)]


async def test_a_stop_makes_nobody_a_buyer(databases: Any) -> None:
    """Whoever only stops us is not matched with an enquiry: the stop has happened already."""
    gw = TwoBuyers(make_deal(DealStage.NEW))
    svc, model = _service(databases, gw)
    handlers, sender = _handlers(databases, svc)
    await handlers._message(telegram_message(None, "stop", opted_out=True))
    assert (gw.chats, model.calls, sender.sent) == ([], [], [])


async def test_when_the_lookup_fails_the_safe_line_says_nothing_of_the_enquiry(databases: Any) -> None:
    """The last attempt: whose enquiry it is could not be found out, so the buyer gets the safe line alone."""

    class Broken(TwoBuyers):
        async def deal_of_chat(self, *args: Any, **kw: Any) -> Any:
            raise RuntimeError("the database is away")

    deal = make_deal(DealStage.NEW)
    gw = Broken(deal)
    svc, _ = _service(databases, gw)
    handlers, sender = _handlers(databases, svc)
    await handlers.last_resort(telegram_message(deal.deal_id, "hello?"))
    (sent,) = sender.sent
    assert sent.body == svc.prompts.phrase(Phrase.SAFE_REPLY, "en")
    with pytest.raises(RuntimeError):
        await handlers.last_resort(telegram_message(None, "hello?"))

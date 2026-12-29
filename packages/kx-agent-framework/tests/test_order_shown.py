"""28 Dec (Hamthan, fix.md 28): when a reply shows the order, and how it asks for the buyer's yes.

* Before the first quotation once, without a price; "the quotation goes to the salesperson immediately" (decision
  12), so nothing waits for that yes.
* After an agreement or a change the whole order again, until they say yes.
* "We have to ask more than once, but not keep on repeating": three times at most, never in two replies running.
* The contact check stands in the same message, under the same one question.

The CRM keeps what exactly was shown (`read_back_terms`), so only a yes to the latest summary counts.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from kx.agents.llm.service import ModelRouter
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore, Phrase
from kx.agents.router.service import GraphName, Route
from kx.agents.runtime.contact_check import CheckAnswer, shown_in
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.service import MOST_ASKS, AgentService, ItemRead
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, order_of
from kx.core.contracts import (
    AiRole,
    CheckKind,
    ContactCheckView,
    DealStage,
    OrderLineView,
    OrderView,
    RequirementView,
    VariantView,
)

PROMPTS = DefaultPromptStore()
ROUTE = Route("reply", GraphName.CONVERSATION, AiRole.LEAD_QUALIFICATION, "pre_quote")
HELLO = AIMessage("Hello! I'm Arifa Pack's AI assistant.")
JAN_20 = date(2027, 1, 20)
FIRST = "Here is what I have for your quotation, Omar:"
FIRST_ROWS = "40 units (2,000 pcs) of 8325 container\nDelivery to: Dubai, United Arab Emirates\nNeeded by: 20 January 2027"
FIRST_ASKS = "Is everything correct, so our team can prepare your quotation?"
FINAL_ASKS = PROMPTS.phrase(Phrase.ORDER_QUESTION, "en")
DETAILS: tuple[tuple[CheckKind, str], ...] = (
    ("name", "Ahmed Khan"),
    ("email", "ahmed@example.ae"),
    ("country", "AE"),
)


def asked(
    stage: DealStage = DealStage.QUALIFIED, *, order: dict[str, Any] | None = None, **line: Any
) -> FakeCrmGateway:
    """An enquiry with everything the first quotation needs; `line` and `order` change it."""
    want = RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku="8325",
        product_text="8325 container",
        spec={},
        quantity=D(2000),
        unit="pcs",
        application=None,
        delivery_country="AE",
        delivery_city="Dubai",
        needed_by=JAN_20,
        units=D(40),
        pieces_per_unit=50,
    ).model_copy(update=line)
    known = OrderView(
        kind="first",
        lines=(
            OrderLineView(description="8325 container", quantity=D(40), unit="units", pieces_per_unit=50),
        ),
        needed_by=want.needed_by,
        city=want.delivery_city,
        country=want.delivery_country,
        complete=want.needed_by is not None and want.quantity is not None,
    ).model_copy(update=order or {})
    deal = make_deal(stage).model_copy(update={"requirements": (want,), "order": known})
    contact = deal.contact.model_copy(update={"has_email": True})
    return FakeCrmGateway(deal.model_copy(update={"contact": contact, "salesperson_name": "Sara"}))


def quoted(**update: Any) -> FakeCrmGateway:
    """100 units at AED 125.00, sent."""
    deal = make_deal(DealStage.NEGOTIATION, unit_price="125.00", pieces_per_unit=500)
    assert deal.latest_quote is not None
    order = order_of(deal.latest_quote, needed_by=JAN_20, city="Dubai").model_copy(update=update)
    contact = deal.contact.model_copy(update={"has_email": True})
    more = {"order": order, "contact": contact, "agreement": "to_confirm" if order.state == "shown" else None}
    return FakeCrmGateway(deal.model_copy(update=more))


def turn(
    gw: FakeCrmGateway, *script: Any, channel: str = "telegram", **ctx: Any
) -> tuple[AgentService, AgentContext]:
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=gw,
        models=ModelRouter.static(ScriptedChatModel(script=list(script))),
        company_name="Arifa Pack",
    )
    context = AgentContext(
        deal=gw.deal,
        spec=AgentRegistry().get(AiRole.LEAD_QUALIFICATION),
        channel=channel,  # type: ignore[arg-type]
        language="en",
        gateway=gw,
        prompts=PROMPTS,
        **ctx,
    )
    return svc, context


async def finished(
    gw: FakeCrmGateway,
    reply: str,
    *before: str,
    buyer: str = "ok",
    log: dict[str, Any] | None = None,
    script: tuple[Any, ...] = (),
    **ctx: Any,
) -> tuple[str, str | None]:
    """The reply as the buyer reads it, and what the AI's history keeps (None: the same). `script`: what the
    models answer on the way."""
    svc, context = turn(gw, *script, **ctx)
    for field, value in (log or {}).items():
        setattr(context.log, field, value)
    history: list[BaseMessage] = [HumanMessage("hi"), HELLO, *(AIMessage(t) for t in before)]
    return await svc._finished(context, ROUTE, buyer, reply, history)


def names(gw: FakeCrmGateway) -> list[str]:
    return [c[0] for c in gw.calls]


# ---------------------------------------------------------------- before the first quotation
async def test_the_order_is_read_back_once_before_the_first_quotation() -> None:
    """Without a price, under the AI's own words, and with the one question."""
    gw = asked()
    text, kept = await finished(gw, "Lovely, your quotation is on its way to our team. Anything else?")
    assert (
        text
        == f"Lovely, your quotation is on its way to our team.\n\n{FIRST}\n\n{FIRST_ROWS}\n\n{FIRST_ASKS}"
    )
    assert kept is None and names(gw) == ["read_back_terms"]
    assert gw.deal.order is not None and (gw.deal.order.state, gw.deal.order.asks) == ("shown", 1)


@pytest.mark.parametrize(
    ("gw", "shown"),
    [
        (asked(DealStage.NEW), True),  # nothing is missing: the system asks before it goes to the salesperson
        (asked(DealStage.NEW, needed_by=None), False),  # the date first
        (asked(order={"state": "confirmed"}), False),
        (asked(order={"lines": (), "complete": False}), False),
    ],
)
async def test_the_first_summary_comes_when_nothing_is_missing(gw: FakeCrmGateway, shown: bool) -> None:
    text, _ = await finished(gw, "Noted, thank you.")
    assert (FIRST_ASKS in text) is shown


def _not_matched(**line: Any) -> FakeCrmGateway:
    """Every detail is there but our own exact catalogue item: the website's product has several."""
    gw = asked(DealStage.NEW, **{"product_sku": None, "spec": {"website_product": "ac-8325"}, **line})
    gw.deal = gw.deal.model_copy(update={"missing_fields": ("product_details",)})
    return gw


async def test_an_order_whose_item_we_did_not_match_goes_to_the_salesperson() -> None:
    """29 Dec (live check): "our team prepares your quotation", and the deal stayed in New with nobody told."""
    gw = _not_matched()
    text, _ = await finished(gw, "Thank you, Omar! Our team prepares your quotation.")
    assert names(gw) == ["price_by_hand", "read_back_terms"] and gw.deal.stage is DealStage.QUALIFIED
    assert text.endswith(FIRST_ASKS)  # and the buyer reads the order back, as before any first quotation


async def test_a_product_named_too_generally_is_asked_about_once() -> None:
    """30 Dec (live check): "12 units of an aluminium container" went to our salesperson, who could only have asked."""
    which = "Which aluminium container do you need? A size or a model number is enough."
    vague: dict[str, Any] = {"product_text": "aluminium container", "spec": {}}
    gw = _not_matched(**vague)
    text, _ = await finished(gw, "Noted, 12 units to Dubai.")
    assert text == f"Noted, 12 units to Dubai. {which}" and names(gw) == []
    assert gw.deal.stage is DealStage.NEW

    gw = _not_matched(**vague)  # they could not say: our salesperson finds it
    await finished(gw, "No problem at all!", which)
    assert names(gw) == ["price_by_hand", "read_back_terms"]


async def test_which_one_they_mean_is_asked_first() -> None:
    gw = _not_matched()
    which = "We have it round and in gold. Which one would you like?"
    text, _ = await finished(gw, which)
    assert text == which and names(gw) == [] and gw.deal.stage is DealStage.NEW
    gw = _not_matched()
    more = gw.deal.model_copy(update={"missing_fields": ("product_details", "needed_by")})
    gw.deal = more
    await finished(gw, "Noted.")
    assert "price_by_hand" not in names(gw)  # the buyer has something to tell us first


@pytest.mark.parametrize("what", ["handoff", "no_question", "ask_again"])
async def test_no_summary_over_a_hand_over_a_goodbye_or_a_question_that_needs_its_answer(what: str) -> None:
    gw = asked()
    text, _ = await finished(gw, "Which of the two do you mean?", log={what: True})
    assert text == "Which of the two do you mean?" and names(gw) == []


async def test_the_contact_check_is_in_the_same_message_with_the_same_question() -> None:
    """The country stands in the order's own row already; the AI's history never keeps the values."""
    gw = asked()
    gw.check = ContactCheckView(details=DETAILS)
    text, kept = await finished(gw, "Lovely.")
    assert text == (
        f"Lovely.\n\n{FIRST}\n\n{FIRST_ROWS}\n\nName: Ahmed Khan\nEmail: ahmed@example.ae\n\n{FIRST_ASKS}"
    )
    assert text.count("?") == 1 and kept is not None
    assert shown_in(kept) == "name, email, country" and "Ahmed Khan" not in kept and FIRST_ROWS in kept


async def test_their_yes_is_taken_beside_the_answer_and_changes_nothing_else() -> None:
    """The quotation went to the salesperson already; the yes only shows there as "confirmed by the buyer"."""
    gw = asked(order={"state": "shown", "asks": 1})
    svc, ctx = turn(gw, CheckAnswer(answered=False, order_confirmed=True))
    before = [AIMessage(f"{FIRST}\n\n{FIRST_ROWS}\n\n{FIRST_ASKS}")]
    await svc._read_check_answer(ctx, "yes perfect", before)
    assert names(gw) == ["mark_agreed"] and gw.deal.order is not None and gw.deal.order.state == "confirmed"
    assert gw.deal.agreement is None  # it locks nothing before the final quotation


async def test_a_no_is_no_yes_and_nothing_is_read_when_nothing_was_shown() -> None:
    gw = asked(order={"state": "shown", "asks": 1})
    svc, ctx = turn(gw, CheckAnswer(answered=False, order_confirmed=False))
    await svc._read_check_answer(ctx, "make it 50 units", [AIMessage(f"{FIRST_ROWS}\n\n{FIRST_ASKS}")])
    assert names(gw) == []
    svc, ctx = turn(gw)  # an empty script: any reading would fail
    await svc._read_check_answer(ctx, "yes", [AIMessage("Which size do you need?")])
    assert names(gw) == []


# ---------------------------------------------------------------- after a change or an agreement
async def test_a_change_shows_the_whole_order_again_and_asks_for_a_yes() -> None:
    gw = quoted()
    said = "Done, Omar, 120 units instead! Would you like anything else?"
    log = {"show_order": "confirm", "order_line": "Done, Omar! I changed ...", "order_values": ("120 units",)}
    text, _ = await finished(gw, said, log=log)
    head, rows, question = text.split("\n\n")
    assert head == "Done, Omar, 120 units instead!" and question == FINAL_ASKS
    assert rows.splitlines()[:3] == [
        "100 units (50,000 pcs) of PET bottle 500 ml",
        "Unit price: AED 125.00 per unit of 500 pcs",
        "Total before VAT: AED 12,500.00",
    ]
    assert names(gw) == ["read_back_terms"] and gw.deal.agreement == "to_confirm"


async def test_the_ais_words_give_way_when_they_do_not_name_the_change() -> None:
    """fix.md 29: "with this change" said to a buyer who could not know which date we had saved."""
    line = "Done, Omar! I changed the quantity from 100 to 120 units. Here are the updated terms:"
    log = {"show_order": "confirm", "order_line": line, "order_values": ("120 units",)}
    text, _ = await finished(quoted(), "I've updated your order with this change.", log=log)
    assert text.startswith(f"{line}\n\n100 units")
    # saved, but our team has it first (no summary now): our line goes before the AI's words
    noted = "Noted, Omar: 120 units instead of 100 units."
    log = {"order_line": noted, "order_values": ("120 units",)}
    text, _ = await finished(quoted(), "Our team is on it.", log=log)
    assert text == f"{noted} Our team is on it."


async def test_an_order_our_team_still_decides_on_is_shown_without_the_question() -> None:
    gw = quoted(complete=False, waiting=("our price for 120 units",))
    log = {"show_order": "confirm", "order_line": "Here is your order as it stands now, Omar:"}
    text, _ = await finished(gw, "Here is your order as it stands now, Omar:", log=log)
    assert text.endswith("Waiting for our team: our price for 120 units") and "?" not in text
    assert names(gw) == ["read_back_terms"] and gw.deal.agreement is None  # refused: nothing to say yes to


async def test_an_overview_shows_the_order_and_asks_nothing() -> None:
    log = {"show_order": "overview", "order_line": "Here is your order as it stands now, Omar:"}
    text, _ = await finished(quoted(), "Here you go, Omar!", log=log)
    assert text.startswith("Here you go, Omar!\n\n100 units") and "?" not in text


async def test_an_order_that_was_locked_meanwhile_is_not_shown_for_a_yes() -> None:
    gw = quoted()
    gw.refuse["read_back_terms"] = "order_locked"
    text, _ = await finished(gw, "Great, Omar!", log={"show_order": "confirm", "order_line": "Great, Omar!"})
    assert text == "Great, Omar!"


async def test_a_question_of_ours_is_the_only_one() -> None:
    """An email in doubt is asked first: the order is shown as it stands, without asking for their yes."""
    ask = "Just to confirm, is ahmed@gmial.com your email?"
    gw = quoted()
    log = {"show_order": "confirm", "order_line": "Great, Omar!"}
    text, _ = await finished(
        gw, "Great, Omar!", log=log, confirm_question=ask, confirm_value="ahmed@gmial.com"
    )
    assert text.startswith("Great, Omar!\n\n100 units") and text.endswith(ask) and text.count("?") == 1
    assert "read_back_terms" not in names(gw)  # no yes was asked for


# ---------------------------------------------------------------- asked again, never nagging
def _summary_of(gw: FakeCrmGateway, question: str) -> str:
    return f"Here are the terms:\n\n100 units\n\n{question}"


@pytest.mark.parametrize(
    ("asks", "since", "again"),
    [
        (1, 0, False),  # our last reply asked it
        (1, 1, False),
        (1, 2, True),  # two other replies later
        (MOST_ASKS - 1, 2, True),
        (MOST_ASKS, 5, False),  # three times at most
    ],
)
async def test_the_yes_is_asked_again_only_after_other_replies(asks: int, since: int, again: bool) -> None:
    gw = quoted(state="shown", asks=asks)
    before = [_summary_of(gw, FINAL_ASKS), *(f"Our factory is in Ajman ({n})." for n in range(since))]
    text, _ = await finished(gw, "Yes, we work on Saturdays too.", *before, buyer="do you work on saturday?")
    assert (FINAL_ASKS in text) is again
    if again:
        assert text.startswith("Yes, we work on Saturdays too.\n\n") and gw.deal.order is not None
        assert "Unit price: AED 125.00" in text and gw.deal.order.asks == asks + 1  # the whole order with it


async def test_what_is_still_missing_is_asked_before_the_yes_again() -> None:
    gw = quoted(state="shown", asks=1)
    line = asked(needed_by=None).deal.requirements[0]
    gw.deal = gw.deal.model_copy(update={"requirements": (line,)})
    text, _ = await finished(gw, "Yes, on Saturdays too.", _summary_of(gw, FINAL_ASKS), "One.", "Two.")
    assert text == f"Yes, on Saturdays too. {PROMPTS.phrase(Phrase.NEXT_NEEDED_BY, 'en')}"


async def test_the_summary_waits_until_they_are_on_telegram() -> None:
    """30 Dec (live check): it stood under the Telegram link, and again on Telegram a moment later."""
    gw = asked()
    text, _ = await finished(gw, "Telegram it is! https://t.me/ArifaPackBot?start=abc", channel="web_chat")
    assert FIRST_ASKS not in text and "read_back_terms" not in names(gw)


async def test_below_the_enquiry_in_full_only_the_question_is_asked() -> None:
    gw = asked()
    text, _ = await finished(gw, "Welcome to our Telegram, Omar!", listed=True)
    assert text == f"Welcome to our Telegram, Omar!\n\n{FIRST_ASKS}" and names(gw) == ["read_back_terms"]


async def test_an_item_the_chat_makes_clear_is_saved_by_us() -> None:
    """30 Dec (live check): an Arabic buyer asked for "8325 containers"; the AI left the item open, and the order went
    to our salesperson to be priced by hand."""
    for code, calls in (
        ("8325-01", ["update_requirement", "read_back_terms"]),
        ("", ["price_by_hand", "read_back_terms"]),
        ("8325-99", ["price_by_hand", "read_back_terms"]),
    ):
        gw = _not_matched()
        line = gw.deal.requirements[0].model_copy(update={"spec": {"website_product": "ac-8325"}})
        gw.deal = gw.deal.model_copy(update={"requirements": (line,)})
        gw.variants["ac-8325"] = tuple(
            VariantView(sku=sku, description=name, packing="1*1000 PCS", unit="pcs", availability="in_stock")
            for sku, name in (("8325-01", "8325 CONTAINER"), ("8325-02", "8325 LID"))
        )
        said = "Thank you, Omar! Our team prepares your quotation."
        text, _ = await finished(gw, said, script=(ItemRead(code=code),))
        assert names(gw) == calls and text.endswith(FIRST_ASKS), code

"""28 Dec (Hamthan, fix.md 13, 27, 31, 34, 35, 37): one record of the order, for every reply of the AI.

It went back from the 60 kg they were discussing to the quotation's 40, said that a final quotation "has been
sent" which nobody had made, and answered "give me an overview" with a part of it. What the AI knows comes from
the deal itself in every turn, and an overview is written by the system.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest
from test_quotation_changes import _tools as tools
from test_quotation_changes import ctx_for, names, quoted

from kx.agents.runtime.middleware import deal_facts
from kx.agents.testing import FakeCrmGateway
from kx.core.contracts import (
    AiRole,
    DealContext,
    DealStage,
    OrderLineView,
    OrderView,
    OtherDeal,
    TeamQuestion,
)

DISCUSSED = "THE ORDER AS IT IS DISCUSSED NOW (it counts wherever the quotation, a note or an earlier message"
NO_FINAL = "There is NO final quotation yet: never say that it was sent or is being made."


def facts(deal: DealContext, role: AiRole = AiRole.DEAL_CLOSER, **ctx: Any) -> str:
    context = ctx_for(FakeCrmGateway(deal), role)
    for field, value in ctx.items():
        setattr(context, field, value)
    return deal_facts(context)


def discussed(units: int = 120, **update: Any) -> DealContext:
    """100 units are on the quotation; the buyer now wants `units`."""
    deal = quoted()
    assert deal.order is not None
    line = deal.order.lines[0].model_copy(update={"quantity": D(units), "line_total": D(125) * units})
    order = deal.order.model_copy(update={"lines": (line,), "needed_by": date(2027, 1, 20)})
    return deal.model_copy(update={"order": order, **update})


# ---------------------------------------------------------------- the facts of every turn
def test_the_quotation_and_the_order_discussed_now_are_two_facts() -> None:
    told = facts(discussed())
    assert (
        "THE QUOTATION THE BUYER HAS (Q-1001): 1. 100 units (50,000 pcs) of PET bottle 500 ml at AED 125.00"
        in told
    )
    assert f"{DISCUSSED} says something else): 1. 120 units (60,000 pcs) of PET bottle 500 ml" in told
    assert "20 January 2027" in told


def test_an_agent_that_may_state_no_price_reads_none_of_them() -> None:
    told = facts(discussed(), AiRole.LEAD_QUALIFICATION)
    assert "120 units (60,000 pcs) of PET bottle 500 ml" in told and "125.00" not in told


@pytest.mark.parametrize(
    ("stage", "agreement", "status", "said"),
    [
        (DealStage.NEGOTIATION, None, "sent", NO_FINAL),
        (DealStage.NEGOTIATION, "to_confirm", "sent", f"asked for a clear yes. {NO_FINAL}"),
        (
            DealStage.NEGOTIATION,
            "locked",
            "sent",
            "the FINAL quotation is with Sara for approval and is NOT sent yet.",
        ),
        (
            DealStage.READY_TO_CLOSE,
            "locked",
            "approved",
            "approved and on its way to the buyer; they do not have it",
        ),
        (DealStage.READY_TO_CLOSE, "locked", "sent", "The FINAL quotation was sent to the buyer."),
    ],
)
def test_the_ai_knows_whether_there_is_a_final_quotation(
    stage: DealStage, agreement: Any, status: Any, said: str
) -> None:
    """fix.md 35: "Yes, the quotation has been sent", about one nobody had made."""
    deal = discussed(stage=stage, agreement=agreement)
    assert deal.latest_quote is not None
    quote = deal.latest_quote.model_copy(update={"status": status})
    assert said in facts(deal.model_copy(update={"latest_quote": quote}))


def test_our_own_notes_never_win_over_the_deal() -> None:
    """fix.md 31: the notes said "next Saturday (likely 2 Jan)", the deal 9 January."""
    told = facts(discussed(), summary="They want 40 kg by 2 January.")
    assert (
        "notes; for every date, quantity, place and price only the order and the requirement lines above count): "
        "They want 40 kg by 2 January." in told
    )


def test_an_open_request_holds_only_the_price_talk() -> None:
    """fix.md 34: "10 pots i need", "murzuk city" and a question all got the waiting line."""
    told = facts(discussed(open_request="special_price"))
    assert "OPEN REQUEST (special price): our team is deciding it." in told
    assert (
        "A new quantity, date or place is still saved with update_requirement; answer every other question"
        in told
    )


def test_what_our_team_answered_is_a_fact_and_what_waits_is_never_raised() -> None:
    known = (
        TeamQuestion(asked="Do you print in two colours?", answer="Yes, from 50,000 pcs."),
        TeamQuestion(asked="Is it halal?", answer=None),
    )
    told = facts(discussed(team_questions=known))
    assert 'answered the buyer about "Do you print in two colours?": Yes, from 50,000 pcs.' in told
    assert 'not answered yet: "Is it halal?". Never raise it again' in told


def test_the_quotation_they_have_is_never_said_to_be_on_its_way() -> None:
    """30 Dec (live check, Sophina): "your quotation will reach you here once our sales team has prepared it"."""
    have = "They HAVE this quotation already"
    assert have in facts(quoted())
    assert have not in facts(quoted().model_copy(update={"revision_waiting": "100 units"}))


def test_nothing_is_there_to_confirm_while_our_team_decides() -> None:
    """30 Dec (live check, Rizu): "give a clear yes to the order summary shown below", and none was below."""
    deal = quoted()
    assert deal.order is not None
    waits = deal.order.model_copy(update={"waiting": ("our price for delivery to Doha",), "complete": False})
    told = facts(deal.model_copy(update={"order": waits}))
    assert "nothing for the buyer to confirm now" in told and "our price for delivery to Doha" in told
    assert "a clear yes to the summary" not in told and "a clear yes to the summary" in facts(deal)


def test_what_the_order_still_needs_is_said_or_that_nothing_is_missing() -> None:
    """fix.md 29: "if nothing is missing, ask nothing"."""
    open_ = (
        "STILL OPEN FOR THE ORDER, the most useful first: the city in the United Arab Emirates to deliver to;"
    )
    assert open_ in facts(quoted())
    line = (
        quoted().requirements[0].model_copy(update={"delivery_city": "Dubai", "needed_by": date(2027, 1, 20)})
    )
    contact = quoted().contact.model_copy(update={"has_email": True})
    done = quoted(requirements=(line,), contact=contact)
    assert "STILL OPEN FOR THE ORDER: nothing. We have every detail we need: ask for none." in facts(done)


def test_before_the_first_quotation_the_ai_knows_who_prepares_it() -> None:
    first = OrderView(
        kind="first",
        lines=(
            OrderLineView(description="750 ml container", quantity=D(100), unit="units", pieces_per_unit=500),
        ),
        state="shown",
        asks=1,
        complete=True,
    )
    told = facts(quoted(stage=DealStage.QUALIFIED, latest_quote=None, order=first), AiRole.LEAD_QUALIFICATION)
    assert "The quotation is requested and Sara is preparing it: never offer to request it" in told
    assert "we asked whether it is correct. When they say so, thank them in one short line" in told
    assert "DISCUSSED NOW" not in told and "FINAL" not in told


# ---------------------------------------------------------------- "give me an overview" (fix.md 37)
async def test_the_system_shows_the_whole_order_when_they_ask_for_it() -> None:
    other = OtherDeal(number="D-1002", stage=DealStage.NEW, products="8325 lid")
    gw = FakeCrmGateway(discussed(other_open_deals=(other,)))
    (said,), log = await tools(gw, "what did we agree so far?", ("show_order", {}))
    assert log.show_order == "overview" and log.order_line == "Here is your order as it stands now, Omar:"
    assert (
        "Write ONLY one short, friendly line above it" in said and "List nothing and state no price." in said
    )
    assert "They also have: D-1002: 8325 lid; say so in one sentence" in said
    assert "read_back_terms" not in names(gw)  # looking at it asks for no yes


async def test_an_overview_never_replaces_the_summary_of_a_change() -> None:
    """ "Make it 120 and show me everything": the change is shown for their yes."""
    gw = FakeCrmGateway(quoted())
    save = ("update_requirement", {"requirement": {"units": 120}})
    _, log = await tools(gw, "Make it 120 and show me everything", save, ("show_order", {}))
    assert (
        log.show_order == "confirm"
        and log.order_line is not None
        and "from 100 to 120 units" in log.order_line
    )


async def test_with_no_product_there_is_nothing_to_show_yet() -> None:
    gw = FakeCrmGateway(quoted(stage=DealStage.NEW, latest_quote=None, order=None, requirements=()))
    (said,), log = await tools(gw, "what do you have so far?", ("show_order", {}))
    assert said.startswith("nothing to show yet") and log.show_order is None and log.order_line is None

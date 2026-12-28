"""WP-H8 b (step 7, 16 Dec): the contact check (#179 / #187), on the agent side.

* Once the CRM has the buyer's details to confirm, the backend's check ends the reply as its one question; the
  buyer reads the values, the AI's history keeps only which details were shown.
* The buyer's answer is read by the AI (#301, no word list) on the next message only: every detail shown is
  confirmed except those they say are wrong.
* Never on a call, after a hand-over, or when a contact detail in doubt is asked this turn.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from kx.agents.llm.service import ModelRouter
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.router.service import GraphName, Route
from kx.agents.runtime.contact_check import CheckAnswer, check_message, history_line, shown_in
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contact_text import country_name
from kx.core.contracts import AiRole, CheckKind, ContactCheckView, DealStage

DETAILS: tuple[tuple[CheckKind, str], ...] = (
    ("name", "Ahmed Khan"),
    ("email", "ahmed@example.ae"),
    ("phone", "+971501234567"),
    ("country", "AE"),
)


def _service(
    script: list[object] | None = None, channel: str = "web_chat"
) -> tuple[AgentService, AgentContext, FakeCrmGateway]:
    deal = make_deal(DealStage.QUALIFIED)
    gw = FakeCrmGateway(deal)
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=gw,
        models=ModelRouter.static(ScriptedChatModel(script=list(script or []))),
        company_name="Arifa Pack",
    )
    ctx = AgentContext(
        deal=deal,
        spec=AgentRegistry().get(AiRole.CONTACT_CAPTURE),
        channel=channel,  # type: ignore[arg-type]
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
    )
    return svc, ctx, gw


def test_the_check_lists_the_stored_details_with_the_country_by_name() -> None:
    assert check_message(DETAILS, DefaultPromptStore(), "en") == (
        "Just to check the details we have for you:\n"
        "Name: Ahmed Khan\nEmail: ahmed@example.ae\nPhone: +971501234567\nCountry: United Arab Emirates\n"
        "Is everything correct?"
    )
    arabic = check_message(DETAILS, DefaultPromptStore(), "ar")
    assert "الاسم: Ahmed Khan" in arabic and country_name("AE", "ar") in arabic
    assert country_name("ZZ") == "ZZ"  # an unknown code stays as it is


def test_the_history_line_names_the_details_never_their_values() -> None:
    line = history_line(DETAILS)
    assert shown_in(f"Your quotation is on its way.\n\n{line}") == "name, email, phone, country"
    assert not any(value in line for _, value in DETAILS)
    assert shown_in("Which size do you need?") is None


async def test_the_check_ends_the_reply_and_the_history_keeps_no_values() -> None:
    svc, ctx, gw = _service()
    gw.check = ContactCheckView(details=DETAILS)
    shown, kept = await svc._with_contact_check(ctx, "Your quotation is being prepared. Anything else?")
    assert shown == "Your quotation is being prepared.\n\n" + check_message(DETAILS, ctx.prompts, "en")
    assert kept is not None and shown_in(kept) == "name, email, phone, country"
    assert not any(value in kept for _, value in DETAILS)  # the AI never sees the values
    again, kept_again = await svc._with_contact_check(ctx, "Sure.")
    assert (again, kept_again) == ("Sure.", None)  # the CRM shows the same details once


@pytest.mark.parametrize("case", ["call", "in_doubt", "handed_over", "confirmed"])
async def test_no_check_on_a_call_with_a_detail_in_doubt_after_a_hand_over_or_once_confirmed(
    case: str,
) -> None:
    svc, ctx, gw = _service(channel="web_voice" if case == "call" else "web_chat")
    gw.check = ContactCheckView(details=DETAILS)
    if case == "handed_over":
        ctx.log.handoff = True
    if case == "confirmed":
        ctx.deal = ctx.deal.model_copy(
            update={"contact": ctx.deal.contact.model_copy(update={"confirmed": True})}
        )
    if case == "in_doubt":  # another question of ours is the reply's one question
        ctx.confirm_question = "Just to confirm, is ahmed@gmial.com your email?"
        rt = Route("reply", GraphName.CONVERSATION, AiRole.CONTACT_CAPTURE, "test")
        shown = await svc._finished(
            ctx, rt, "my mail", "Thanks!", [AIMessage("Hi, I'm Zara, the AI assistant!")]
        )
        assert shown == (f"Thanks! {ctx.confirm_question}", None)
    else:
        assert await svc._with_contact_check(ctx, "Thanks!") == ("Thanks!", None)
    assert not [c for c in gw.calls if c[0] == "contact_check"]


async def test_the_answer_confirms_what_was_shown_except_what_the_buyer_says_is_wrong() -> None:
    svc, ctx, gw = _service([CheckAnswer(answered=True, wrong=["phone"])])
    history = [HumanMessage("please send the quotation"), AIMessage(f"Done.\n\n{history_line(DETAILS)}")]
    await svc._read_check_answer(ctx, "all fine except the phone, it is 0559876543", history)
    assert ("confirm_contact", ("phone",)) in gw.calls
    assert not ctx.deal.contact.confirmed  # a wrong detail: no double tick yet


async def test_a_yes_gives_the_double_tick_and_another_topic_confirms_nothing() -> None:
    svc, ctx, gw = _service([CheckAnswer(answered=True), CheckAnswer(answered=False)])
    history = [AIMessage(f"Done.\n\n{history_line(DETAILS)}")]
    await svc._read_check_answer(ctx, "yes all correct 👍", history)
    assert ("confirm_contact", ()) in gw.calls and gw.deal.contact.confirmed  # the CRM holds the tick
    gw.calls.clear()
    await svc._read_check_answer(ctx, "what is the MOQ?", history)
    assert not gw.calls  # not an answer to the check


async def test_no_reading_unless_our_last_reply_showed_a_check() -> None:
    svc, ctx, gw = _service([])  # an empty script: any model call would fail the test's expectations
    await svc._read_check_answer(
        ctx, "yes", [AIMessage(f"Earlier.\n\n{history_line(DETAILS)}"), AIMessage("Which size?")]
    )
    assert not gw.calls

"""WP-H12d (step 13, 16 Dec): the English of a conversation for the salesperson (#323), on the agent side.

* A message line not written in English gets its English once (FAST model), saved by the CRM beside the
  original; the text's script decides first, then the buyer's stored language (as for the reply language).
* An English line costs no model call; the model may still find a Latin-script line English already.
* At the daily spend cap, or when the model fails, the line stays untranslated and nothing else is touched.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService
from kx.agents.runtime.staff_english import STAFF_ENGLISH, StaffEnglish, wanted
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal

ARABIC = "نحتاج ٥٠٠٠٠ زجاجة ٥٠٠ مل، ما هو السعر؟"


def _service(
    script: list[object], *, budget: bool = True
) -> tuple[AgentService, FakeCrmGateway, ScriptedChatModel]:
    gw = FakeCrmGateway(make_deal())
    model = ScriptedChatModel(script=script)

    async def budget_left() -> bool:
        return budget

    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=gw,
        models=ModelRouter.static(model),
        company_name="Arifa Pack",
        budget_left=budget_left,
    )
    return svc, gw, model


def test_a_line_is_translated_by_its_script_first_then_by_the_buyers_language() -> None:
    assert wanted(ARABIC, "en")  # the script wins over the stored language
    assert wanted("aap ka rate kya hai", "hi")  # Latin script: the buyer's stored language
    assert not wanted("What is the price for 50,000 bottles?", "en")
    assert not wanted("Thanks!", None)
    assert not wanted("   ", "ar")


@pytest.mark.asyncio
async def test_a_message_not_in_english_gets_its_english_saved_beside_it() -> None:
    english = "We need 50,000 bottles of 500 ml; what is the price?"
    svc, gw, model = _service([StaffEnglish(english=english)])

    assert await svc.write_english(41, ARABIC, "ar") is True

    assert gw.english == {41: english}
    sent = model.calls[0]
    assert isinstance(sent[0], SystemMessage) and sent[0].content == STAFF_ENGLISH
    assert isinstance(sent[1], HumanMessage) and sent[1].content == ARABIC


@pytest.mark.asyncio
async def test_an_english_line_costs_no_model_call() -> None:
    svc, gw, model = _service([])

    assert await svc.write_english(7, "Please send the quotation by email.", "en") is False

    assert model.calls == [] and gw.english == {}


@pytest.mark.asyncio
async def test_a_latin_line_the_model_finds_english_already_is_not_saved() -> None:
    svc, gw, model = _service([StaffEnglish(already_english=True)])

    assert await svc.write_english(8, "ok thanks, send it", "ar") is False

    assert len(model.calls) == 1 and gw.english == {}


@pytest.mark.asyncio
async def test_at_the_spend_cap_or_on_a_model_failure_the_line_stays_untranslated() -> None:
    capped, gw_capped, model_capped = _service([StaffEnglish(english="x")], budget=False)
    assert await capped.write_english(9, ARABIC, "ar") is False
    assert model_capped.calls == [] and gw_capped.english == {}

    failing, gw_failing, _ = _service([])  # the scripted model raises: nothing left to answer with
    assert await failing.write_english(10, ARABIC, "ar") is False
    assert gw_failing.english == {}

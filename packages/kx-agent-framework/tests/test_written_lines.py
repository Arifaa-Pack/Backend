"""WP-H12d (step 13, 16 Dec): messages the AI writes outside a buyer turn, from the buyer's own conversation.

* #232: the win-back draft for a deal LOST 3 days ago goes to the salesperson to check (never to the buyer
  from here); a price in it is rewritten once, then blocked (no draft: the salesperson writes it).
* #330: the day-10 follow-up's reason line: one line, none while a person runs the deal (AI off), none at the
  spend cap (the fixed line goes instead).
"""

from __future__ import annotations

import pytest
from langchain_core.messages import SystemMessage

from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import DealStage
from kx.core.event_payloads import WinbackDue

TRANSCRIPT = "[whatsapp] Buyer: we need 750 ml PET jars for honey | [whatsapp] We: here is your quotation"


def _service(
    script: list[object], *, ai_enabled: bool = True, budget: bool = True
) -> tuple[AgentService, FakeCrmGateway, ScriptedChatModel]:
    deal = make_deal(DealStage.LOST, ai_enabled=ai_enabled)
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(script=script)

    async def budget_left() -> bool:
        return budget

    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # the transcript is read below, never from a database
        gateway=gw,
        models=ModelRouter.static(model),
        company_name="Arifa Pack",
        budget_left=budget_left,
    )

    async def transcript(_: object) -> str:
        return TRANSCRIPT

    svc._transcript = transcript  # type: ignore[method-assign]
    return svc, gw, model


def _due(gw: FakeCrmGateway, **kw: object) -> WinbackDue:
    deal = gw.deal
    return WinbackDue.model_validate(
        {"deal_ref": deal.deal_id, "task_ref": deal.deal_id, "channel": "whatsapp", "language": "en", **kw}
    )


def _system_text(model: ScriptedChatModel) -> str:
    first = model.calls[0][0]
    assert isinstance(first, SystemMessage)
    return " ".join(
        str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in first.content
    )


@pytest.mark.asyncio
async def test_the_win_back_draft_is_written_from_the_buyers_conversation_and_why_it_was_lost() -> None:
    draft = "We remember your honey jars; if your plans change, we would be glad to help."
    svc, gw, model = _service([draft])

    assert (
        await svc.write_winback(
            _due(gw, lost_reason="bought_competitor", lost_note="went with a local supplier")
        )
        == draft
    )

    system = _system_text(model)
    assert "bought competitor; went with a local supplier" in system and TRANSCRIPT in system
    assert "never quote it" in system and "Do not sign it" in system


@pytest.mark.asyncio
async def test_a_win_back_draft_with_a_price_is_rewritten_once_then_dropped() -> None:
    svc, _, model = _service(["Come back for AED 0.20 a piece!", "Still AED 0.18 for you."])

    assert await svc.write_winback(_due(svc.gateway)) is None  # type: ignore[arg-type]

    assert len(model.calls) == 2  # the guard asked for one rewrite, then blocked


@pytest.mark.asyncio
async def test_the_day_10_reason_is_one_line_and_none_while_a_person_runs_the_deal_or_at_the_cap() -> None:
    svc, gw, _ = _service(["Did the 750 ml size\nsuit your honey line?"])
    assert await svc.followup_line(gw.deal.deal_id, "en") == "Did the 750 ml size suit your honey line?"

    paused, gw_paused, model_paused = _service(["x"], ai_enabled=False)
    assert await paused.followup_line(gw_paused.deal.deal_id, "en") is None
    assert model_paused.calls == []

    capped, gw_capped, model_capped = _service(["x"], budget=False)
    assert await capped.followup_line(gw_capped.deal.deal_id, "en") is None
    assert model_capped.calls == []

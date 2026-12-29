"""The AI's own notes of a long chat hold no figure of the order (28 Dec, Hamthan, fix.md 31).

They said "next Saturday (likely 2 Jan 2027, to confirm)" while the CRM held 9 January 2027, and the overview
the buyer read followed the notes. "The saved deal always wins over the AI's notes."
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from kx.agents.llm.service import ModelSet
from kx.agents.memory.notes import without_figures
from kx.agents.memory.service import TurnStore
from kx.agents.testing import ScriptedChatModel
from kx.core.settings import LogicalDb


@pytest.mark.parametrize(
    "figure",
    [
        "Needed next Saturday (likely 2 Jan 2027, to confirm).",
        "Delivery on 9 January.",
        "They need it by January 9.",
        "They need it by the 9th of January 2027.",
        "Date: 2027-01-09.",
        "Needed on 09/01.",
        "They will tell us tomorrow.",
        "Wants it within two weeks.",
        "Wants 40 units.",
        "About 20,000 pcs a month.",
        "20k pieces of the tray.",
        "They ask for 22.5 kg of foil.",
        "Asked for AED 150 per unit.",
        "150 dirhams was their price.",
        "$41 is what they pay now.",
    ],
)
def test_a_date_a_quantity_or_a_price_is_left_out(figure: str) -> None:
    assert without_figures(f"- Packs biryani for take-away. {figure}\n- {figure}\n- Friendly.") == (
        "- Packs biryani for take-away.\n- Friendly."
    )


@pytest.mark.parametrize(
    "line",
    [
        "- The 8325 container, 750 ml, with its lid; also asked about foil 30 cm wide.",
        "- Open: does the 8325 go in an oven at 200 C?",
        "- We promised to send photos of the 3180 tray. They may decide after seeing them.",
        "- Has 2 restaurants and writes short messages.",
    ],
)
def test_products_questions_and_promises_stay(line: str) -> None:
    assert without_figures(line) == line


async def _chat(databases: Any, store: TurnStore) -> uuid.UUID:
    turns = [
        ("buyer", "I need trays for biryani"),
        ("ai", "Lovely! How many units do you need?"),
        ("buyer", "40 units, next saturday"),
        ("ai", "Noted, 40 units by Saturday, 9 January 2027."),
    ]
    async with databases.transaction(LogicalDb.AGENTS) as s:
        conversation = await store.open_conversation(
            s,
            thread_key=f"telegram:{uuid.uuid7()}",
            channel="telegram",
            deal_ref=uuid.uuid7(),
            contact_ref=None,
            language="en",
        )
        for speaker, text in turns:
            await store.append(s, conversation, speaker, text)  # type: ignore[arg-type]
    return conversation


@pytest.mark.db
async def test_the_stored_notes_hold_no_date_of_their_own(databases: Any) -> None:
    store = TurnStore(window=2, step=2)
    conversation = await _chat(databases, store)
    wrote = (
        "- Trays for biryani; they want 40 units next Saturday (likely 2 Jan 2027, to confirm).\n- Friendly."
    )
    model = ScriptedChatModel(script=[wrote])
    assert await store.summarise(databases, ModelSet(model), conversation)
    async with databases.transaction(LogicalDb.AGENTS) as s:
        assert (await store.history(s, conversation)).summary == "- Trays for biryani;\n- Friendly."
    assert "Never write a date or a day, a quantity" in str(model.calls[0])


@pytest.mark.db
async def test_the_summary_for_the_salesperson_starts_from_the_saved_order(databases: Any) -> None:
    store = TurnStore()
    conversation = await _chat(databases, store)
    model = ScriptedChatModel(script=["Wants 40 units in Salem by 9 January 2027."])
    order = "8325 container: 40 units; delivery to Salem; needed by Saturday, 9 January 2027"
    said = await store.deal_summary(databases, ModelSet(model), conversation, on_file=order, handoff=True)
    assert said == "Wants 40 units in Salem by 9 January 2027."
    read = str(model.calls[0])
    assert f"On file: {order}" in read and "exactly what 'On file' says" in read.replace("\\'", "'")

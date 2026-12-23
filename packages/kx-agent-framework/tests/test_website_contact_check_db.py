"""WP-H8 b (step 7, 16 Dec) on the website chat, end to end through the public routes.

* #179: the contact check the CRM asks for ends the reply the visitor reads; the stored conversation (what the
  AI reads later, and its summaries) keeps only which details were shown. The visitor's "yes" on the next
  message is read by the AI and confirmed in the CRM.
* #182: a visit from a browser that came before sends the earlier visit's deal to the CRM on the first
  message only, for the salesperson's "probably <buyer>" note.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from test_website_returning_db import World
from test_website_returning_db import world as world  # noqa: PLC0414 - re-export the `world` fixture

from kx.agents.orm import Turn
from kx.agents.runtime.contact_check import CheckAnswer
from kx.core.contracts import ContactCheckView
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
EMAIL = "ahmed@example.ae"
DETAILS = (("name", "Ahmed Khan"), ("email", EMAIL), ("phone", "+971501234567"), ("country", "AE"))


async def say(world: World, session: dict[str, Any], text: str) -> str:
    r = await world.client.post(
        f"/v1/public/sessions/{session['session_id']}/messages",
        json={"text": text},
        headers={"Authorization": f"Bearer {session['session_token']}"},
    )
    assert r.status_code == 200, r.text
    reply: str = r.json()["reply"]
    return reply


async def test_the_visitor_reads_the_check_and_the_ai_history_keeps_no_values(
    world: World, databases: Any
) -> None:
    world.model.script[:] = [
        "Thanks Ahmed, our team is preparing your quotation. Anything else?",
        CheckAnswer(answered=True),
        "Thank you for confirming! Which other product can I help with?",
    ]
    session = await world.start(visitor_key=uuid.uuid4().hex)
    world.gateway.check = ContactCheckView(details=DETAILS)  # type: ignore[arg-type]
    reply = await say(world, session, "please prepare the quotation")
    assert reply.endswith("Country: United Arab Emirates\nIs everything correct?")
    assert EMAIL in reply and "Anything else?" not in reply  # the check is the reply's one question
    async with databases.transaction(LogicalDb.AGENTS) as s:
        said = list(await s.scalars(select(Turn.text).where(Turn.speaker == "ai").order_by(Turn.id.desc())))
    assert "[Contact check shown to the buyer: name, email, phone, country." in said[0]
    assert EMAIL not in said[0]  # the AI's history never holds the stored values
    await say(world, session, "yes all correct")
    assert ("confirm_contact", ()) in world.gateway.calls


async def test_a_returning_browser_sends_the_earlier_deal_once(world: World) -> None:
    world.model.script[:] = ["Which size do you need?", "Which size do you need?", "How many pieces?"]
    key = uuid.uuid4().hex  # a browser no other test used
    first = await world.start(visitor_key=key)
    await say(world, first, "hello, I need foil")
    assert not [c for c in world.gateway.calls if c[0] == "note_probable_buyer"]  # a first visit: nothing
    again = await world.start(visitor_key=key)
    await say(world, again, "hi again")
    await say(world, again, "the 30 cm roll")
    notes = [c for c in world.gateway.calls if c[0] == "note_probable_buyer"]
    assert notes == [("note_probable_buyer", (world.gateway.deal.deal_id,))]  # the first message only
    assert isinstance(notes[0][1][0], uuid.UUID)

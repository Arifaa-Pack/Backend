"""WP-C3 (D55 / D57 / D58 / D59): the Website API moves the page, streams, nudges a little, takes the contact
card and the enquiry desk."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from kx.agents.llm.service import ModelRouter
from kx.agents.orm import Conversation, Visitor
from kx.agents.runtime.questions import QuestionRead
from kx.agents.runtime.service import AgentService, ConfirmAnswer
from kx.agents.testing import INTRO, FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.website.contact_reader import ContactReading
from kx.agents.website.enquiry import quantity_of
from kx.agents.website.names import NameReading
from kx.agents.website.router import WebsiteDeps, build_router
from kx.agents.website.service import WebsiteTurns
from kx.core.contracts import (
    ContactOutcome,
    ContactPatch,
    ContactView,
    ManifestFamily,
    ManifestPage,
    ManifestProduct,
    ManifestSection,
    SiteManifest,
    WebEnquiry,
)
from kx.core.errors import install_problem_handlers
from kx.core.optout import confirmation_text
from kx.core.settings import LogicalDb

MANIFEST = SiteManifest(
    revision=1,
    built_at=datetime(2026, 11, 20, tzinfo=UTC),
    pages=(
        ManifestPage(key="home", title="Home", path_en="/", path_ar="/ar"),
        ManifestPage(
            key="contact",
            title="Contact",
            path_en="/contact",
            path_ar="/ar/contact",
            sections=(ManifestSection(id="enquiry", keywords=("enquiry",)),),
        ),
    ),
    families=(
        ManifestFamily(
            id="foil",
            name="Aluminium Foil",
            synonyms={"en": ("kitchen foil",)},
            path_en="/products?family=foil",
            path_ar="/ar/products?family=foil",
        ),
    ),
    products=(
        ManifestProduct(
            id="ac-8325",
            ref="8325",
            family="foil",
            name="Aluminium Container & Lid",
            path_en="/products?p=ac-8325",
            path_ar="/ar/products?p=ac-8325",
        ),
    ),
)


@dataclass
class Manifests:
    async def manifest(self) -> SiteManifest:
        return MANIFEST


@dataclass
class Human:
    ok: bool = True
    seen: list[str] = field(default_factory=list)

    async def verify(self, token: str, remote_ip: str | None) -> bool:
        self.seen.append(token)
        return self.ok


@dataclass
class Limits:
    async def allow(self, scope: str, key: str) -> bool:
        return True


@dataclass
class Clock:
    now: datetime = field(default_factory=lambda: datetime(2026, 11, 20, 9, tzinfo=UTC))

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Env:
    client: httpx.AsyncClient
    gateway: FakeCrmGateway
    human: Human
    clock: Clock
    databases: Any


@pytest.fixture
async def env(databases: Any, request: pytest.FixtureRequest) -> AsyncIterator[Env]:
    deal = make_deal()
    no_contact = ContactView(**(deal.contact.model_dump() | {"has_phone": False, "has_email": False}))
    gateway = FakeCrmGateway(deal.model_copy(update={"contact": no_contact}))
    script = (
        getattr(request, "param", None) or ["Here is our foil range. Which width do you need?"] * 6
    )  # a test may script its own
    model = ScriptedChatModel(script=list(script))
    service = AgentService(
        databases=databases, gateway=gateway, models=ModelRouter.static(model), deal_summaries=False
    )
    human, clock = Human(), Clock()

    async def budget_left() -> bool:
        return True

    deps = WebsiteDeps(
        databases=databases,
        service=service,
        gateway=gateway,
        secret="website-test-secret",
        human_check=human,
        limits=Limits(),
        ai_budget_left=budget_left,
        clock=clock,
        site_manifest=Manifests(),
        company="Arifa Pack",
    )
    app = FastAPI()
    install_problem_handlers(app)
    app.include_router(build_router(deps))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        yield Env(client, gateway, human, clock, databases)


async def start(env: Env) -> tuple[str, dict[str, str]]:
    r = await env.client.post("/v1/public/sessions", json={"turnstile_token": "tok", "language": "en"})
    assert r.status_code == 201, r.text
    return r.json()["session_id"], {"Authorization": f"Bearer {r.json()['session_token']}"}


PRODUCTS = {"path": "/products", "page": "products"}


@pytest.mark.db
async def test_a_product_number_moves_the_page_and_the_place_is_kept(env: Env) -> None:
    sid, auth = await start(env)
    r = await env.client.post(
        f"/v1/public/sessions/{sid}/messages",
        json={"text": "show me 8325", "context": PRODUCTS},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"] == f"{INTRO} Here is our foil range. Which width do you need?"  # #229
    (action,) = body["actions"]
    assert (action["type"], action["product_id"], action["layer"]) == ("show_product", "ac-8325", "instant")
    assert action["resolved"]["path_ar"] == "/ar/products?p=ac-8325" and action["id"]
    async with env.databases.transaction(LogicalDb.AGENTS) as s:
        visitor = await s.get(Visitor, uuid.UUID(sid))
        assert visitor is not None and visitor.engaged_at is not None
        assert visitor.site_context is not None and visitor.site_context["page"] == "products"
        thread = (
            await s.execute(select(Conversation).where(Conversation.langgraph_thread_id == f"web:{sid}"))
        ).scalar_one_or_none()
    assert thread is not None  # D58: the visit's one thread (voice uses the same key)


@pytest.mark.db
@pytest.mark.parametrize(
    "env",
    [[tool_call("show_family", {"family": "foil"}), "Here is our foil range. Which width do you need?"]],
    indirect=True,
)
async def test_the_stream_sends_the_action_before_the_words(env: Env) -> None:
    """#379: a family is the assistant's own move (`show_family`), sent before the first word all the same."""
    sid, auth = await start(env)
    async with env.client.stream(
        "POST",
        f"/v1/public/sessions/{sid}/messages",
        json={"text": "kitchen foil please", "context": PRODUCTS},
        headers=auth | {"Accept": "text/event-stream"},
    ) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        raw = "".join([chunk async for chunk in r.aiter_text()])
    events = [
        (
            block.split("\n")[0].removeprefix("event: "),
            json.loads(block.split("\n")[1].removeprefix("data: ")),
        )
        for block in raw.strip().split("\n\n")
    ]
    names = [n for n, _ in events]
    # #313 (16 Dec): a status line shows at once; the page moves before the first word of the answer
    assert names[0] == "status" and events[0][1]["text"] == "Preparing your answer…"
    assert names.index("action") < names.index("delta") and names[-1] == "done"
    moved = events[names.index("action")][1]
    assert (moved["family"], moved["layer"]) == ("foil", "agent")
    assert (
        "".join(d["text"] for n, d in events if n == "delta")
        == f"{INTRO} Here is our foil range. Which width do you need?"
    )


@pytest.mark.db
async def test_nudges_wait_for_the_visitor_and_stay_rare(env: Env) -> None:
    sid, auth = await start(env)
    on_product = {"page": "products", "path": "/products?p=ac-8325", "quick_view_id": "ac-8325"}

    async def dwell(seconds: float) -> dict[str, Any]:
        r = await env.client.post(
            f"/v1/public/sessions/{sid}/events",
            json={"type": "product_dwell", "context": on_product, "seconds": seconds},
            headers=auth,
        )
        assert r.status_code == 200, r.text
        out: dict[str, Any] = r.json()
        return out

    async def enquiry_add() -> dict[str, Any]:
        r = await env.client.post(
            f"/v1/public/sessions/{sid}/events",
            json={"type": "enquiry_add", "context": on_product | {"enquiry_list": ["ac-8325"]}},
            headers=auth,
        )
        out: dict[str, Any] = r.json()
        return out

    assert (await dwell(30))["reply"] is None  # AS-01: not before the visitor has spoken
    await env.client.post(f"/v1/public/sessions/{sid}/messages", json={"text": "hello"}, headers=auth)
    env.clock.now += timedelta(seconds=60)
    assert (await dwell(25))["reply"] is None  # #86: 90 quiet seconds after the latest message or reply
    env.clock.now += timedelta(seconds=31)
    assert (await dwell(5))["reply"] is None  # not after 5 s on the product
    first = await dwell(25)
    assert first["reply"] and "Aluminium Container & Lid" in first["reply"]
    env.clock.now += timedelta(minutes=5)
    assert (await dwell(25))["reply"] is None  # #86: the product nudge comes once a visit
    r = await enquiry_add()
    assert r["reply"] and r["actions"] == []  # #176 (15 Dec): never the contact card, even with no details
    env.clock.now += timedelta(minutes=5)
    assert (await enquiry_add())["reply"] is None  # the enquiry-list nudge once a visit too


@pytest.mark.db
async def test_no_nudge_while_a_voice_session_may_be_open(env: Env, databases: Any) -> None:
    """#86: never during a voice session (the site asked for a voice room: until its token expires)."""
    sid, auth = await start(env)
    await env.client.post(f"/v1/public/sessions/{sid}/messages", json={"text": "hello"}, headers=auth)
    turns = WebsiteTurns(databases, None, env.gateway, Manifests(), env.clock)  # type: ignore[arg-type]
    await turns.voice_opened(uuid.UUID(sid), env.clock.now + timedelta(minutes=30))
    env.clock.now += timedelta(minutes=5)
    contact = {"type": "idle", "context": {"page": "contact", "path": "/contact"}, "seconds": 50}
    r = await env.client.post(f"/v1/public/sessions/{sid}/events", json=contact, headers=auth)
    assert r.json()["reply"] is None  # the call may still be on
    env.clock.now += timedelta(minutes=30)
    r = await env.client.post(f"/v1/public/sessions/{sid}/events", json=contact, headers=auth)
    assert r.json()["reply"]  # the voice room has expired


@pytest.mark.db
async def test_the_website_keeps_nudging_unless_the_buyer_opted_out(env: Env) -> None:
    """#113 rule 4: the website chat is never taken over; an open request or a taken WhatsApp channel does not
    quiet it. Only an opt-out (the AI off on the deal) does."""
    sid, auth = await start(env)
    await env.client.post(f"/v1/public/sessions/{sid}/messages", json={"text": "hello"}, headers=auth)
    env.gateway.deal = env.gateway.deal.model_copy(
        update={"open_request": "special_price", "quiet_channels": ("whatsapp",)}
    )
    env.clock.now += timedelta(minutes=2)
    contact = {"type": "idle", "context": {"page": "contact", "path": "/contact"}, "seconds": 50}
    r = await env.client.post(f"/v1/public/sessions/{sid}/events", json=contact, headers=auth)
    assert r.json()["reply"]
    sid2, auth2 = await start(env)
    await env.client.post(f"/v1/public/sessions/{sid2}/messages", json={"text": "hello"}, headers=auth2)
    env.gateway.deal = env.gateway.deal.model_copy(
        update={"ai_enabled": False, "ai_paused_reason": "opt_out"}
    )
    env.clock.now += timedelta(minutes=2)
    r = await env.client.post(f"/v1/public/sessions/{sid2}/events", json=contact, headers=auth2)
    assert r.json()["reply"] is None


CARRY_ON = "Of course. To stop our WhatsApp messages, reply STOP on WhatsApp. Anything else I can help with?"


@pytest.mark.db
@pytest.mark.parametrize(
    "env",
    [
        [
            CARRY_ON,
            tool_call("record_stop", {"words": "delete my data", "delete_data": True}),
            "Okay.",
            ConfirmAnswer(answer="yes"),
        ]
    ],
    indirect=True,
)
async def test_the_website_chat_is_never_stopped_and_a_deletion_request_is_confirmed_there(env: Env) -> None:
    """3 Dec (Hamthan): a stop counts only on the channel it is said on and the website chat is never
    stopped: "stop messaging me" in the chat records nothing and the chat carries on. #303 (16 Dec): a request
    to delete their data is read by the AI and asked once in the chat; on yes every channel stops and the chat
    shows the one plain confirmation, naming the company (live test 2 Dec: the visitor saw nothing), so
    automation sends no second one."""
    sid, auth = await start(env)
    r = await env.client.post(
        f"/v1/public/sessions/{sid}/messages",
        json={"text": "please stop messaging me now", "context": PRODUCTS},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    assert r.json()["reply"] == f"{INTRO} {CARRY_ON}"  # #229: the first reply
    assert [c for c in env.gateway.calls if c[0] == "record_opt_out"] == []
    sid, auth = await start(env)
    asked = await env.client.post(
        f"/v1/public/sessions/{sid}/messages",
        json={"text": "Please delete my data and do not contact me again.", "context": PRODUCTS},
        headers=auth,
    )
    assert asked.json()["reply"] == "Do you want us to delete your data and stop contacting you?"
    assert [c for c in env.gateway.calls if c[0] == "record_opt_out"] == []
    expected = confirmation_text("en", "Arifa Pack")
    r = await env.client.post(
        f"/v1/public/sessions/{sid}/messages", json={"text": "yes", "context": PRODUCTS}, headers=auth
    )
    assert r.status_code == 200, r.text
    assert r.json()["reply"] == expected and "Arifa Pack" in expected
    stops = [c[1] for c in env.gateway.calls if c[0] == "record_opt_out"]
    assert [(s["scope"], s["channel"]) for s in stops] == [("all", "web_chat")]


@pytest.mark.db
async def test_the_contact_card_records_the_opt_ins(env: Env) -> None:
    sid, auth = await start(env)
    r = await env.client.post(
        f"/v1/public/sessions/{sid}/contact",
        json={"name": "Omar", "phone": "+971501234567", "whatsapp_opt_in": True, "consent_wording": "Yes"},
        headers=auth,
    )
    assert r.status_code == 200 and r.json() == {"ok": True}
    (patch,) = [p for name, p in env.gateway.calls if name == "set_contact"]
    assert isinstance(patch, ContactPatch)
    assert (patch.whatsapp_opt_in, patch.email_opt_in, patch.consent_via) == (True, False, "web_chat")
    card = {"name": "x", "source": "card"}  # a card needs a phone or an email
    empty = await env.client.post(f"/v1/public/sessions/{sid}/contact", json=card, headers=auth)
    assert empty.status_code == 422
    # the site's own copy of a chat message is accepted, and nothing of it is saved (28 Dec, fix.md 40)
    copy = {"name": "Lopozo I Want The", "company": "x"}
    named = await env.client.post(f"/v1/public/sessions/{sid}/contact", json=copy, headers=auth)
    assert named.status_code == 200
    assert len([c for c in env.gateway.calls if c[0] == "set_contact"]) == 1


@pytest.mark.db
async def test_the_enquiry_desk_reaches_the_crm_with_english_labels(env: Env) -> None:
    desk = {
        "family": ["foil"],
        "products": ["ac-8325", "nope"],
        "quantity": "20,000 a month",
        "city": "Dubai",
        "name": "Omar",
        "phone": "+971501234567",
        "channel": "whatsapp",
        "message": "تسليم شهري",
        "turnstile_token": "tok",
    }
    r = await env.client.post("/v1/public/enquiries", json=desk)
    assert r.status_code == 201, r.text
    assert r.json()["reference"].startswith("W-") and env.human.seen == ["tok"]
    assert r.json()["reply"] is None  # no chat open: the salesperson follows up (#85)
    (enquiry,) = [e for name, e in env.gateway.calls if name == "website_enquiry"]
    assert isinstance(enquiry, WebEnquiry)
    assert enquiry.website_products == ("ac-8325",)
    assert "Products: Aluminium Container & Lid (8325)" in enquiry.summary
    assert "Reply by: WhatsApp" in enquiry.summary and "Message: تسليم شهري" in enquiry.summary
    assert enquiry.requirement is not None and enquiry.requirement.quantity == Decimal(20_000)
    assert enquiry.contact.consent_via == "web_form" and enquiry.contact.preferred_channel == "whatsapp"
    no_way_back = await env.client.post("/v1/public/enquiries", json=desk | {"phone": None})
    assert no_way_back.status_code == 422
    env.human.ok = False
    assert (await env.client.post("/v1/public/enquiries", json=desk)).status_code == 403


@pytest.mark.db
async def test_an_enquiry_in_a_chat_uses_the_session_not_turnstile(env: Env) -> None:
    sid, auth = await start(env)
    env.human.seen.clear()
    desk = {"phone": "+971501234567", "session_id": sid}
    sent = await env.client.post("/v1/public/enquiries", json=desk, headers=auth)
    assert sent.status_code == 201 and env.human.seen == []
    # #85: the assistant does not let the visitor walk away: a follow-up question comes back with the answer
    assert (
        sent.json()["reply"] == "Here is our foil range. Which width do you need?"
    )  # the scripted model's text
    r = await env.client.post(
        f"/v1/public/sessions/{sid}/messages", json={"text": "about 500 a week"}, headers=auth
    )
    assert r.status_code == 200  # the chat goes on from it
    other = {"phone": "+971501234567", "session_id": str(uuid.uuid4())}
    assert (await env.client.post("/v1/public/enquiries", json=other, headers=auth)).status_code == 403


@pytest.mark.parametrize(
    ("text", "qty", "unit"),
    [
        ("20,000 a month", Decimal(20_000), "pcs"),
        ("50k pcs", Decimal(50_000), "pcs"),
        ("2 cartons", Decimal(2), "carton"),
        ("about 300 kg", None, None),  # not sure: the words reach the salesperson anyway
        ("", None, None),
    ],
)
def test_the_quantity_a_buyer_types(text: str, qty: Decimal | None, unit: str | None) -> None:
    assert quantity_of(text) == (qty, unit)


@pytest.mark.db
@pytest.mark.parametrize(
    "env",
    [
        [
            tool_call("show_product", {"product_id": "ac-8325"}),
            "This is our 8325 container. By when do you need it?",
        ]
    ],
    indirect=True,
)
async def test_the_agent_moves_the_page_while_it_answers(env: Env) -> None:
    sid, auth = await start(env)
    r = await env.client.post(
        f"/v1/public/sessions/{sid}/messages",
        json={"text": "I need something for biryani takeaway", "context": PRODUCTS},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"] == f"{INTRO} This is our 8325 container. By when do you need it?"  # #229
    (action,) = body["actions"]
    assert (action["type"], action["product_id"], action["layer"]) == ("show_product", "ac-8325", "agent")


@pytest.mark.db
async def test_the_voice_recording_notice_is_due_once_per_visit(env: Env, databases: Any) -> None:
    from kx.agents.website.service import WebsiteTurns

    sid, _ = await start(env)
    turns = WebsiteTurns(databases, None, env.gateway, Manifests(), env.clock)  # type: ignore[arg-type]
    assert await turns.recording_notice_due(uuid.UUID(sid)) is True
    assert await turns.recording_notice_due(uuid.UUID(sid)) is False


# ------------------------------------------------------------------ WP-H7 (15 Dec): the visitor's email in the chat
def _contacts(gateway: FakeCrmGateway) -> list[ContactPatch]:
    return [p for name, p in gateway.calls if name == "set_contact"]


def _emails(gateway: FakeCrmGateway) -> list[str]:
    return [p.email for p in _contacts(gateway) if p.email]


async def _pending(env: Env, sid: str) -> Any:
    async with env.databases.transaction(LogicalDb.AGENTS) as s:
        visitor = await s.get(Visitor, uuid.UUID(sid))
        assert visitor is not None
        return visitor.pending_contact


async def _say(env: Env, sid: str, auth: dict[str, str], text: str) -> str:
    r = await env.client.post(f"/v1/public/sessions/{sid}/messages", json={"text": text}, headers=auth)
    assert r.status_code == 200, r.text
    return str(r.json()["reply"])


REPLY = "Here is our foil range. Which width do you need?"
ASKS_NAME = "Good choice. Could I have your name?"


def _named(env: Env, name: str | None) -> None:
    contact = env.gateway.deal.contact.model_copy(update={"name": name})
    env.gateway.deal = env.gateway.deal.model_copy(update={"contact": contact})


@pytest.mark.db
@pytest.mark.parametrize("env", [[NameReading(name="ismail"), REPLY]], indirect=True)
async def test_the_email_typed_in_the_chat_is_saved_before_the_ai_answers(env: Env) -> None:
    """Live test, 15 Dec: the email was saved only when the model chose to; the site's own copy came after the
    reply, so the assistant asked again or sent the visitor to the contact card."""
    sid, auth = await start(env)
    _named(env, None)
    await _say(
        env, sid, auth, "my name is ismail and my email is ismail.kx@gmail.com and phone is +91 7397737948"
    )
    first = _contacts(env.gateway)[0]  # saved in one go, before the assistant's own model call
    assert (first.email, first.phone, first.name) == ("ismail.kx@gmail.com", "+917397737948", "Ismail")
    assert first.preferred_channel is None and not first.email_opt_in  # never a channel or a consent (D59)
    assert env.gateway.deal.contact.has_email and env.gateway.deal.contact.has_phone


@pytest.mark.db
@pytest.mark.parametrize(
    "env",
    [
        [
            ASKS_NAME,
            NameReading(),
            "Your name isn't on file yet, but you can type it here and I'll save it.",
            QuestionRead(verdict="needed"),
            NameReading(name="lopozo"),
            REPLY,
        ]
    ],
    indirect=True,
)
async def test_say_my_name_is_no_name_and_the_real_one_is(env: Env) -> None:
    """fix.md 40 (28 Dec, enquiry 096): "say my name" was saved as the buyer's name."""
    sid, auth = await start(env)
    _named(env, None)
    await _say(env, sid, auth, "30 cm cling film")
    await _say(env, sid, auth, "say my name")
    assert not _contacts(env.gateway) and env.gateway.deal.contact.name is None
    await _say(env, sid, auth, "lopozo i want the quatation in telegram")
    assert [p.name for p in _contacts(env.gateway)] == ["Lopozo"]


@pytest.mark.db
@pytest.mark.parametrize(
    "env", [[NameReading(name="lopozo", on_record_is_wrong=True), REPLY, REPLY]], indirect=True
)
async def test_my_name_is_replaces_what_is_no_name(env: Env) -> None:
    sid, auth = await start(env)
    _named(env, "Say My Name")
    await _say(env, sid, auth, "my name is lopozo i want the quatation in telegram")
    (patch,) = _contacts(env.gateway)
    assert (patch.name, patch.name_corrected) == ("Lopozo", True)
    await _say(env, sid, auth, "my name is lopozo")  # what we have already: nothing to read or to save
    assert len(_contacts(env.gateway)) == 1


@pytest.mark.db
@pytest.mark.parametrize("env", [[NameReading(name="Ali"), REPLY]], indirect=True)
async def test_another_real_name_stays_a_note(env: Env) -> None:
    """#380 (26 Dec): "Robert", then "my name is Ali": the first one stays, the salesperson has a note."""
    sid, auth = await start(env)
    _named(env, "Robert")
    env.gateway.outcome = ContactOutcome(name_kept=True)
    await _say(env, sid, auth, "my name is Ali")
    (patch,) = _contacts(env.gateway)
    assert (patch.name, patch.name_corrected) == ("Ali", None)
    assert env.gateway.deal.contact.name == "Robert"


@pytest.mark.db
@pytest.mark.parametrize("env", [[RuntimeError("no model"), REPLY]], indirect=True)
@pytest.mark.parametrize(("record", "saved"), [(None, ["Ismail"]), ("Robert", [])])
async def test_without_a_model_the_rules_only_fill_an_empty_name(
    env: Env, record: str | None, saved: list[str]
) -> None:
    sid, auth = await start(env)
    _named(env, record)
    await _say(env, sid, auth, "my name is ismail no no i want 8325 container only")
    assert [p.name for p in _contacts(env.gateway)] == saved


@pytest.mark.db
async def test_a_mistyped_email_is_asked_once_and_saved_on_yes(env: Env) -> None:
    """A slip of a provider ("gmial.com") is never saved as typed nor corrected silently: one question."""
    sid, auth = await start(env)
    reply = await _say(env, sid, auth, "my email is ismail@gmial.com")
    assert reply.endswith("did you mean ismail@gmail.com? You wrote ismail@gmial.com."), reply
    assert reply.startswith(f"{INTRO} Here is our foil range.")  # the AI's answer stays (#229 intro first)
    assert reply.count("?") == 1  # the one question of the turn (the model's own question gave way)
    assert not _emails(env.gateway)
    assert (await _pending(env, sid))["value"] == "ismail@gmail.com"

    await _say(env, sid, auth, "yes")
    assert _emails(env.gateway) == ["ismail@gmail.com"]
    assert "kind" not in ((await _pending(env, sid)) or {})  # answered; only the asked values are kept

    await _say(env, sid, auth, "ismail@gmial.com")  # asked once this visit: never again, kept as written
    assert _emails(env.gateway) == ["ismail@gmail.com", "ismail@gmial.com"]


@pytest.mark.db
async def test_an_email_without_its_at_sign_is_asked_about(env: Env) -> None:
    """29 Dec (live check): "rizu.pots76gmail.com" was read as nothing. What they wrote is no address, so after
    a "no" the assistant asks for the right one instead of saving it."""
    sid, auth = await start(env)
    reply = await _say(env, sid, auth, "my name is Rizu, rizu.pots76gmail.com")
    assert "rizu.pots76@gmail.com" in reply and reply.count("?") == 1, reply
    assert not _emails(env.gateway)
    await _say(env, sid, auth, "yes")
    assert _emails(env.gateway) == ["rizu.pots76@gmail.com"]

    sid2, auth2 = await start(env)
    await _say(env, sid2, auth2, "omar91gmail.com")
    await _say(env, sid2, auth2, "no")
    assert _emails(env.gateway) == ["rizu.pots76@gmail.com"]


@pytest.mark.db
async def test_no_to_did_you_mean_keeps_what_they_wrote(env: Env) -> None:
    """WP-H7 review: "sales@olive.com" -> "did you mean sales@live.com?" -> "no" looped for ever."""
    sid, auth = await start(env)
    await _say(env, sid, auth, "my email is sales@olive.com")
    await _say(env, sid, auth, "no")
    assert _emails(env.gateway) == ["sales@olive.com"]


@pytest.mark.db
async def test_a_correction_and_an_unclear_answer(env: Env) -> None:
    sid, auth = await start(env)
    await _say(env, sid, auth, "ismail@gmial.com")
    await _say(env, sid, auth, "no, it is hamthan@kairoxaitech.com")
    assert _emails(env.gateway) == ["hamthan@kairoxaitech.com"]

    sid2, auth2 = await start(env)
    await _say(env, sid2, auth2, "my email is ahmed@company.comm")
    await _say(env, sid2, auth2, "how long is delivery?")  # not an answer: cleared, asked once only
    assert "ahmed@company.com" not in _emails(env.gateway)
    assert ("add_timeline", "ai_note") in env.gateway.calls
    assert "kind" not in ((await _pending(env, sid2)) or {})


@pytest.mark.db
async def test_a_number_from_another_country_is_asked_and_saved_on_yes(env: Env) -> None:
    sid, auth = await start(env)
    reply = await _say(env, sid, auth, "my number 7397737948")
    assert "+91 7397 737 948" in reply  # read back with its country code
    await _say(env, sid, auth, "haan")
    assert [p.phone for p in _contacts(env.gateway) if p.phone] == ["+917397737948"]


@pytest.mark.db
async def test_an_incomplete_number_is_asked_for_in_full_once(env: Env) -> None:
    """#380 (26 Dec), live test C-02: "+971 123" got no word, and the buyer believed we had the number."""
    sid, auth = await start(env)
    reply = await _say(env, sid, auth, "my number is +971 123")
    assert reply.endswith("Could you send it in full, with the country code?"), reply
    assert not _contacts(env.gateway)
    again = await _say(env, sid, auth, "it is +971 123")  # the same again: the salesperson looks at it
    assert "in full" not in again and ("add_timeline", "ai_note") in env.gateway.calls
    shorter = await _say(env, sid, auth, "+971 50 123 45")  # another try that is not complete either
    assert "in full" in shorter
    await _say(env, sid, auth, "+971 50 123 4567")
    assert [p.phone for p in _contacts(env.gateway) if p.phone] == ["+971501234567"]


@pytest.mark.db
async def test_a_phone_and_a_whatsapp_number_are_saved_with_no_question(env: Env) -> None:
    sid, auth = await start(env)
    reply = await _say(env, sid, auth, "phone +971501111111, my WhatsApp is +971552222222")
    first = _contacts(env.gateway)[0]
    assert (first.phone, first.whatsapp) == ("+971501111111", "+971552222222")
    assert first.preferred_channel is None and not first.whatsapp_opt_in  # no choice, no consent
    assert "confirm" not in reply


@pytest.mark.db
@pytest.mark.parametrize(
    "env",
    [[ContactReading(sure=False), "Our sales team will look at that. Which width do you need?"]],
    indirect=True,
)
async def test_the_managers_address_is_never_asked_about(env: Env) -> None:
    """Live test C-05 (23 Dec): "Just to confirm, is boss@othercompany.com your email address?"."""
    sid, auth = await start(env)
    reply = await _say(env, sid, auth, "Send the quote to my manager, boss@othercompany.com")
    assert "boss@othercompany.com" not in reply and not _contacts(env.gateway)
    (raised,) = [c for c in env.gateway.calls if c[0] == "raise_change_request"]
    assert "question" in str(raised) and "my manager" in str(raised)  # the salesperson decides


@pytest.mark.db
@pytest.mark.parametrize(
    "env",
    [
        [
            ContactReading(email="ismail_k@gmail.com", sure=True),
            "Here is our foil range. Which width do you need?",
        ]
    ],
    indirect=True,
)
async def test_the_stronger_model_settles_a_spelled_out_address(env: Env) -> None:
    """A doubt the model can settle (spelled out): saved without a question when the model and the rules
    agree on exactly what the visitor wrote."""
    sid, auth = await start(env)
    reply = await _say(env, sid, auth, "email: ismail underscore k at gmail dot com")
    assert _emails(env.gateway) == ["ismail_k@gmail.com"] and "confirm" not in reply


@pytest.mark.db
async def test_the_sites_own_copy_writes_nothing_and_the_card_does(env: Env) -> None:
    """WP-H7 review: the site's post-turn copy saved the address the visitor had just taken back; 28 Dec
    (fix.md 40): and "Say My Name", "Lopozo I Want The" as names."""
    sid, auth = await start(env)
    url = f"/v1/public/sessions/{sid}/contact"
    copy = {"email": "hamthan@gmail.com", "name": "Hamthan", "whatsapp_opt_in": False, "email_opt_in": False}
    assert (await env.client.post(url, json=copy, headers=auth)).status_code == 200
    assert not _contacts(env.gateway)
    card = {"email": "ali@firm.ae", "source": "card"}
    assert (await env.client.post(url, json=card, headers=auth)).status_code == 200
    assert _emails(env.gateway) == ["ali@firm.ae"]


@pytest.mark.db
async def test_the_enquiry_desk_slip_is_the_question_after_the_form(env: Env) -> None:
    """The desk is a form: its fields are saved as typed (no AI). A mistyped email is the one question after it
    with the chat open, and a note for the salesperson without one."""
    sid, auth = await start(env)
    desk = {"email": "ismail@gmail.con", "session_id": sid}
    sent = await env.client.post("/v1/public/enquiries", json=desk, headers=auth)
    assert sent.status_code == 201, sent.text
    assert sent.json()["reply"] == "Just to check, did you mean ismail@gmail.com? You wrote ismail@gmail.con."
    ((_, enquiry),) = [c for c in env.gateway.calls if c[0] == "website_enquiry"]
    assert enquiry.contact.email == "ismail@gmail.con"  # the form's own value, as typed
    assert (await _pending(env, sid))["value"] == "ismail@gmail.com"

    alone = {"email": "ismail@gmial.com", "turnstile_token": "tok"}
    assert (await env.client.post("/v1/public/enquiries", json=alone)).status_code == 201
    assert ("add_timeline", "ai_note") in env.gateway.calls


@pytest.mark.db
async def test_the_desk_reads_a_phone_typed_without_plus(env: Env) -> None:
    """WP-H7 review: a Saudi "966501234567" typed on the desk rejected the whole enquiry."""
    desk = {"phone": "966501234567", "region": "Elsewhere in the GCC", "turnstile_token": "tok"}
    assert (await env.client.post("/v1/public/enquiries", json=desk)).status_code == 201
    ((_, enquiry),) = [c for c in env.gateway.calls if c[0] == "website_enquiry"]
    assert enquiry.contact.phone == "+966501234567"


@pytest.mark.db
async def test_no_question_after_the_form_for_an_opted_out_buyer(env: Env) -> None:
    sid, auth = await start(env)
    env.gateway.deal = env.gateway.deal.model_copy(update={"ai_enabled": False})
    desk = {"email": "ismail@gmail.con", "session_id": sid}
    sent = await env.client.post("/v1/public/enquiries", json=desk, headers=auth)
    assert sent.status_code == 201 and sent.json()["reply"] is None

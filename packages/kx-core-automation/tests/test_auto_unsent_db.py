"""#382 (27 Dec): what the CRM hears of a message to a buyer that never left, and staff notices that no longer
pass for a buyer's chat.

Before: a refused, failed or cancelled message was a line in our log (or a status without a deal, which nobody
could place), an approved WhatsApp quotation refused by the closed 24-hour window went nowhere, and every notice
wrote its deal onto the staff member's own thread."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from test_auto_outbound_db import Env, open_session, priced, req
from test_auto_outbound_db import env as env  # noqa: PLC0414 - re-export the fixture

from kx.automation._shared.channels import ChannelError
from kx.automation.outbound.service import TransientDeliveryError
from kx.core.contracts import OutboundKind, OutboundRequest
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
STATUS, NOT_DELIVERED = "message.status.v1", "quote.not_delivered.v1"
REFUSED = ChannelError("meta_cloud", "HTTP 400: not a WhatsApp number", retryable=False, status=400)


async def told(env: Env) -> list[tuple[str, dict[str, Any]]]:
    async with env.db.transaction(LogicalDb.AUTOMATION) as s:
        rows = await s.execute(text("SELECT event_type, payload FROM outbox_events ORDER BY sequence"))
        return [(row.event_type, dict(row.payload)) for row in rows]


async def refused(env: Env, request: OutboundRequest) -> str:
    with pytest.raises(RuleViolation) as info:
        await env.service.send(request)
    return str(info.value.extra["reason"])


def about() -> dict[str, uuid.UUID]:
    return {"deal_ref": uuid.uuid4(), "contact_ref": uuid.uuid4()}


async def test_a_reply_refused_by_the_closed_window_names_the_deal_and_the_buyer(env: Env) -> None:
    who = about()
    assert await refused(env, req(**who)) == "window_closed"
    ((kind, said),) = await told(env)
    (row,) = await env.rows()
    assert kind == STATUS and (said["status"], said["error"]) == ("failed", "blocked:window_closed")
    assert (said["message_ref"], said["channel"], said["kind"]) == (str(row.id), "whatsapp", "reply")
    assert (said["deal_ref"], said["contact_ref"]) == (str(who["deal_ref"]), str(who["contact_ref"]))


async def test_a_message_refused_before_it_is_stored_is_reported_as_one_message(env: Env) -> None:
    """No Telegram account: nothing is stored, and the refusal was only a log line. The same call twice (the
    job runs again) names the same message, so the salesperson gets one task."""
    who = about()
    message = req(channel="telegram", to_address="5551234", key="agent-tell:1", **who)
    assert await refused(env, message) == await refused(env, message) == "no_channel_account"
    said = [payload for _, payload in await told(env)]
    assert await env.rows() == [] and [p["error"] for p in said] == ["blocked:no_channel_account"] * 2
    assert len({p["message_ref"] for p in said}) == 1 and said[0]["deal_ref"] == str(who["deal_ref"])


@pytest.mark.parametrize("stop", ["kill_switch", "rate_limited"])
async def test_a_refusal_that_clears_by_itself_is_not_reported(env: Env, stop: str) -> None:
    if stop == "kill_switch":
        env.kill.off.add("all")
    else:
        env.limiter.allow = False
    assert await refused(env, req(OutboundKind.NOTIFICATION, **about())) == stop
    assert await told(env) == []


@pytest.mark.parametrize(
    "message",
    [
        req(OutboundKind.APPROVAL_ALERT, body=None, template_name="draft_one", **about()),
        req(OutboundKind.MD_NOTICE, **about()),
        req(OutboundKind.STAFF_REPLY, **about()),
        req(OutboundKind.SUMMARY_PDF, **about()),
    ],
    ids=["approval alert", "staff notice", "a staff member's own reply", "WhatsApp summary"],
)
async def test_a_refusal_somebody_already_sees_is_not_reported_again(
    env: Env, message: OutboundRequest
) -> None:
    """The screen shows a staff member their own refused reply; the summary's handler reports its own."""
    await refused(env, message)
    assert await told(env) == []


async def test_a_summary_refused_on_email_is_reported(env: Env) -> None:
    """The WhatsApp summary's handler reports its own refusal; nobody reported one by email."""
    message = req(OutboundKind.SUMMARY_PDF, channel="email", to_address="buyer@example.com", **about())
    await env.sql("DELETE FROM channel_accounts WHERE channel = 'email'")
    assert await refused(env, message) == "no_channel_account"
    ((_, said),) = await told(env)
    assert (said["kind"], said["channel"], said["error"]) == (
        "summary_pdf",
        "email",
        "blocked:no_channel_account",
    )


async def test_an_approved_chat_quotation_that_cannot_leave_goes_the_way_of_one_not_delivered(
    env: Env,
) -> None:
    """The window closed while the quotation waited for its approval: the CRM gets what it needs to send the
    same quotation by email (D32), and only that, so the salesperson is not told twice."""
    who = about()
    quote = priced(env, pdf=b"%PDF", **who)
    assert await refused(env, quote) == "window_closed" and env.grants.calls == []  # the approval is not used
    ((kind, said),) = await told(env)
    assert kind == NOT_DELIVERED and (said["status"], said["why"]) == ("blocked", "window_closed")
    assert (said["grant_ref"], said["content_sha256"]) == (str(quote.grant_id), quote.content_sha256)
    assert (said["body"], said["pdf_s3_key"]) == (quote.body, quote.media_s3_key)
    assert (said["deal_ref"], said["kind"]) == (str(who["deal_ref"]), "final_quote")


async def test_a_quotation_refused_for_its_approval_is_not_sent_by_email(env: Env) -> None:
    await open_session(env)
    env.grants.result = False
    assert await refused(env, priced(env, **about())) == "grant_refused"
    ((kind, said),) = await told(env)
    assert kind == STATUS and said["error"] == "blocked:grant_refused" and said["deal_ref"] is not None


@pytest.mark.parametrize("is_quote", [False, True], ids=["reply", "quotation"])
async def test_a_message_the_provider_refuses_is_reported_with_its_deal(env: Env, is_quote: bool) -> None:
    await open_session(env)
    who = about()
    message_id = await env.service.send(priced(env, **who) if is_quote else req(**who))
    env.whatsapp.error = REFUSED
    await env.service.deliver(message_id)
    ((kind, said),) = await told(env)
    assert (await env.rows())[0].status == "failed" and said["message_ref"] == str(message_id)
    assert said["deal_ref"] == str(who["deal_ref"])
    if is_quote:
        assert kind == NOT_DELIVERED and said["status"] == "not_sent" and said["why"] == REFUSED.detail
    else:
        assert kind == STATUS and said["error"] == f"not_sent:{REFUSED.detail}"


async def test_only_the_last_try_of_a_provider_that_is_down_is_reported(env: Env) -> None:
    await open_session(env)
    message_id = await env.service.send(req(**about()))
    env.whatsapp.error = ChannelError("meta_cloud", "HTTP 503", retryable=True, status=503)
    with pytest.raises(TransientDeliveryError):
        await env.service.deliver(message_id)
    assert await told(env) == []
    await env.service.deliver(message_id, final_attempt=True)
    ((_, said),) = await told(env)
    assert said["error"].startswith("not_sent:")


async def test_a_queued_message_the_kill_switch_stops_is_reported(env: Env) -> None:
    await open_session(env)
    message_id = await env.service.send(req(**about()))
    env.kill.off.add("whatsapp")
    await env.service.deliver(message_id)
    ((kind, said),) = await told(env)
    assert kind == STATUS and said["error"] == "cancelled:kill_switch" and said["deal_ref"] is not None


async def test_a_staff_notice_that_fails_is_no_buyer_message(env: Env) -> None:
    alert = req(
        OutboundKind.APPROVAL_ALERT,
        body=None,
        template_name="approval_escalation",
        template_params=("Q-1", "AED 1", "Sara"),
        **about(),
    )
    message_id = await env.service.send(alert)
    env.whatsapp.error = REFUSED
    await env.service.deliver(message_id)
    assert (await env.rows())[0].status == "failed" and await told(env) == []


async def test_a_staff_notice_puts_no_deal_on_the_staff_members_thread(env: Env) -> None:
    """Found live on 27 Dec: the AI passed the salesperson's answer on to the newest thread of the deal, which
    was the salesperson's own (the notice about the buyer's question)."""
    who = about()
    staff = {"channel": "email", "to_address": "sales@arifapack.com"}
    await env.service.send(req(OutboundKind.MD_NOTICE, subject="Question", **staff, **who))
    await env.service.send(req(channel="email", to_address="buyer@example.com", subject="Hello", **who))
    threads = await env.sql("SELECT external_key, deal_ref, contact_ref FROM threads ORDER BY external_key")
    assert [tuple(row) for row in threads] == [
        ("buyer@example.com", who["deal_ref"], who["contact_ref"]),
        ("sales@arifapack.com", None, None),
    ]
    mine = await env.sql("SELECT deal_ref FROM outbound_messages WHERE kind = 'md_notice'")
    assert mine == [(who["deal_ref"],)]  # the message itself still says which deal it is about


async def test_a_notice_leaves_the_deal_of_a_staff_member_who_is_also_the_buyer(env: Env) -> None:
    """A tester who is staff and buyer at one email address (one company address, so one thread): a notice
    about another deal never moves their chat to it."""
    who, tester = about(), {"channel": "email", "to_address": "tester@example.com"}
    await env.service.send(req(subject="Your enquiry", **tester, **who))
    await env.service.send(req(OutboundKind.MD_NOTICE, subject="Notice", **tester, **about()))
    threads = await env.sql("SELECT deal_ref, contact_ref FROM threads")
    assert [tuple(row) for row in threads] == [(who["deal_ref"], who["contact_ref"])]

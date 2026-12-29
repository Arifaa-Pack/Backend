"""19 Nov (client): quick buyer messages get one AI answer. ThreadBurst reads automation.inbound_messages: the
turn of an older message steps aside while a newer one exists; the newest gets every unanswered text, oldest
first, without forged (unverified) mail and without what came before our last message to the thread."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, text

from arifaa_pack.adapters import ThreadBurst
from arifaa_pack.container import EventBus
from kx.automation.email.channel import parse_inbound
from kx.automation.inbound.service import record_email
from kx.automation.models import InboundMessage, Thread
from kx.core import events as ev
from kx.core.event_payloads import MessageReceived, make_event
from kx.core.jobs import JobStore
from kx.core.settings import LogicalDb

AUTO = LogicalDb.AUTOMATION


@pytest.fixture
async def email_account(databases: Any) -> None:
    """The company mailbox inbound mail lands in (the automation package's own fixture seeds it too)."""
    async with databases.transaction(AUTO) as s:
        await s.execute(
            text(
                "INSERT INTO channel_accounts (channel, provider, external_account_id, display_name, address, "
                "purpose, secret_ref) SELECT 'email', 'ses', 'sales@arifapack.com', 'Arifaa Pack', "
                "'sales@arifapack.com', 'customer', 'arn:z' WHERE NOT EXISTS "
                "(SELECT 1 FROM channel_accounts WHERE channel = 'email' AND purpose = 'customer')"
            )
        )


pytestmark = [pytest.mark.db, pytest.mark.usefixtures("email_account")]


def _mail(sender: str, second: int, body: str, *, verified: bool = True) -> bytes:
    auth = "dmarc=pass" if verified else "dmarc=fail"
    return (
        f"From: Buyer <{sender}>\r\nTo: sales@arifapack.com\r\nSubject: Packaging enquiry\r\n"
        f"Message-ID: <{uuid.uuid4().hex}@example.com>\r\nDate: Wed, 18 Nov 2026 10:00:{second:02d} +0000\r\n"
        f"Authentication-Results: mail.arifapack.com; {auth}\r\n\r\n{body}\r\n"
    ).encode()


async def _store(databases: Any, raw: bytes) -> None:
    async with databases.transaction(AUTO) as s:
        await record_email(
            s, parse_inbound(raw, fallback_id=uuid.uuid4().hex), s3_key=None, attachment_keys=()
        )


async def _rows(databases: Any, sender_like: str) -> list[Any]:
    async with databases.transaction(AUTO) as s:
        stmt = (
            select(InboundMessage.id, InboundMessage.thread_id)
            .join(Thread, Thread.id == InboundMessage.thread_id)
            .where(Thread.external_key.like(sender_like))
            .order_by(InboundMessage.received_at)
        )
        return list(await s.execute(stmt))


def _last_lines(texts: tuple[str, ...] | None) -> list[str]:
    """An email's text is "<subject>\\n\\n<body>": compare the bodies."""
    assert texts is not None
    return [t.splitlines()[-1] for t in texts]


async def test_the_newest_quick_message_answers_all_of_them(databases: Any) -> None:
    for second, body in ((1, "Hi"), (2, "750 ml containers"), (3, "20,000 pcs to Dubai")):
        await _store(databases, _mail("quick@example.com", second, body))
    await _store(databases, _mail("quick@example.com", 4, "STOP", verified=False))  # forged: never joins
    first, _, third, forged = await _rows(databases, "%quick@example.com%")
    burst = ThreadBurst(databases)
    assert await burst.unanswered(first.thread_id, first.id) is None  # a newer message exists: step aside
    assert _last_lines(await burst.unanswered(third.thread_id, third.id)) == [
        "Hi",
        "750 ml containers",
        "20,000 pcs to Dubai",
    ]
    # the forged mail is the newest row, but it never counts as "a newer message" for the third one
    assert forged.id != third.id


async def test_messages_before_our_last_message_are_not_answered_again(databases: Any) -> None:
    await _store(databases, _mail("replied@example.com", 1, "Hi"))
    await _store(databases, _mail("replied@example.com", 5, "Price for 750 ml?"))
    first, second = await _rows(databases, "%replied@example.com%")
    async with databases.transaction(AUTO) as s:  # our reply went out between the two buyer messages
        await s.execute(
            text(
                "INSERT INTO outbound_messages (thread_id, channel_account_id, to_address, kind, requested_by, "
                "idempotency_key, status, created_at) SELECT id, channel_account_id, 'replied@example.com', "
                "'reply', 'test', :k, 'sent', '2026-11-18 10:00:03+00' FROM threads WHERE id = :t"
            ),
            {"k": uuid.uuid4().hex, "t": first.thread_id},
        )
    assert _last_lines(await ThreadBurst(databases).unanswered(second.thread_id, second.id)) == [
        "Price for 750 ml?"
    ]


async def test_a_message_written_during_an_answer_is_answered_once_and_alone(databases: Any) -> None:
    """29 Dec: "can you do 110?", and 5 seconds later "we order every month" while the first answer was still
    being written: the second turn got both, so the price was judged twice."""
    for second, body in ((1, "can you do 110?"), (6, "we order every month"), (8, "and we pay cash")):
        await _store(databases, _mail("during@example.com", second, body))
    first, second_, third = await _rows(databases, "%during@example.com%")
    burst = ThreadBurst(databases)
    async with databases.transaction(AUTO) as s:  # as if the first turn began before the others arrived
        await s.execute(
            text("UPDATE inbound_messages SET processed_at = now() WHERE id = ANY(:ids)"),
            {"ids": [second_.id, third.id]},
        )
    assert _last_lines(await burst.unanswered(first.thread_id, first.id)) == ["can you do 110?"]
    await burst.answered(first.thread_id, first.id)
    async with databases.transaction(AUTO) as s:
        await s.execute(
            text("UPDATE inbound_messages SET processed_at = NULL WHERE id = ANY(:ids)"),
            {"ids": [second_.id, third.id]},
        )
        await s.execute(  # our answer went out after both of them had come in
            text(
                "INSERT INTO outbound_messages (thread_id, channel_account_id, to_address, kind, requested_by, "
                "idempotency_key, status, created_at) SELECT id, channel_account_id, 'during@example.com', "
                "'reply', 'test', :k, 'sent', '2026-11-18 10:00:10+00' FROM threads WHERE id = :t"
            ),
            {"k": uuid.uuid4().hex, "t": first.thread_id},
        )
    assert await burst.unanswered(first.thread_id, first.id) is None  # read already: never twice
    assert await burst.unanswered(second_.thread_id, second_.id) is None  # the newest one answers both
    assert _last_lines(await burst.unanswered(third.thread_id, third.id)) == [
        "we order every month",
        "and we pay cash",
    ]
    await burst.answered(third.thread_id, third.id)
    await _store(databases, _mail("during@example.com", 20, "ok?"))
    *_, fourth = await _rows(databases, "%during@example.com%")
    assert _last_lines(await burst.unanswered(fourth.thread_id, fourth.id)) == ["ok?"]


async def test_one_chat_gets_one_turn_at_a_time(databases: Any) -> None:
    """The bus gives the messages of one chat the same lock, so the job store runs their turns one by one."""
    store = JobStore(databases)
    bus = EventBus(store)
    bus.route(ev.MESSAGE_RECEIVED, "t.agents", one_by_one="thread_ref")
    bus.route(ev.MESSAGE_RECEIVED, "t.crm")
    chat = uuid.uuid4()

    def message(thread: uuid.UUID) -> Any:
        return make_event(
            ev.MESSAGE_RECEIVED,
            "inbound_message",
            uuid.uuid4(),
            MessageReceived(
                message_ref=uuid.uuid4(),
                thread_ref=thread,
                channel="telegram",
                from_address_hash="h" * 64,
                contact_ref=None,
                deal_ref=None,
                text="hi",
                received_at=datetime.now(UTC),
                provider_message_id=uuid.uuid4().hex,
            ),
        )

    for thread in (chat, chat, uuid.uuid4()):
        await bus.publish(message(thread))
    async with databases.transaction(AUTO) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT id, lock_key FROM scheduled_jobs WHERE task = 't.agents' AND status = 'todo' "
                    "ORDER BY created_at, id"
                )
            )
        ).all()
        free = (
            await s.execute(
                text("SELECT count(*) FROM scheduled_jobs WHERE task = 't.crm' AND lock_key IS NULL")
            )
        ).scalar_one()
    assert free == 3
    first, second, elsewhere = rows
    assert first.lock_key == second.lock_key == f"t.agents:{chat}" != elsewhere.lock_key
    job = await store.claim(first.id)
    assert job is not None and await store.claim(second.id) is None  # the first answer is being written
    assert await store.claim(elsewhere.id) is not None  # another buyer never waits
    await store.fail(job, "down", retry=True)
    assert await store.claim(second.id) is not None  # a failure frees the chat

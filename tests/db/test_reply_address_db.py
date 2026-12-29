"""Where a message to a buyer goes (the app's ReplyAddressBook, `arifaa_pack.adapters.ThreadAddressBook`).

- #116 (live test 2 Dec): the agents answer on the thread a message came on. Only WhatsApp and email threads
  resolved, so every message to the Telegram bot was skipped with no reply.
- #382 (live check 27 Dec): what the AI starts itself (our team's answer, a special price, a quotation's outcome)
  went to the newest thread that named the deal. A notice to the salesperson named it too, so the answer to a
  buyer's question was sent to our own salesperson; a website buyer had no thread at all, and a buyer with two
  enquiries in one chat was reached on the newer one only."""

from __future__ import annotations

import random
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update

from arifaa_pack.adapters import ThreadAddressBook
from kx.agents import ReplyAddress
from kx.automation._shared.settings import TelegramSettings
from kx.automation.inbound.service import record_telegram
from kx.automation.models import Thread
from kx.automation.telegram.channel import parse_update
from kx.core.identity import recipient_hash
from kx.core.settings import LogicalDb
from kx.crm import BuyerReach

pytestmark = pytest.mark.db
AUTO = LogicalDb.AUTOMATION
BOT = TelegramSettings(
    bot_token=SecretStr("7000001:test-token"), webhook_secret=SecretStr("secret"), bot_username="arifa_bot"
)
NOW = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
WINDOW = timedelta(hours=24)
PROVIDERS = {"whatsapp": "meta_cloud", "email": "stalwart", "telegram": "telegram_bot"}


@dataclass
class Buyer:
    """The CRM's answer: who the buyer of the deal is, their own addresses, what they stopped."""

    addresses: tuple[Any, ...] = ()
    stopped: Mapping[str, datetime] = field(default_factory=dict)
    language: str = "en"
    ref: uuid.UUID = field(default_factory=uuid.uuid4)

    others: tuple[Any, ...] = ()  # their other addresses: a second Telegram phone, say

    async def buyer_reach(self, deal_id: uuid.UUID) -> BuyerReach:
        theirs = frozenset(recipient_hash(channel, a) for channel, a in (*self.addresses, *self.others))
        return BuyerReach(self.ref, "D-2026-00003", self.language, self.addresses, self.stopped, theirs)


def book(databases: Any, buyer: Buyer) -> ThreadAddressBook:
    return ThreadAddressBook(databases, buyer, WINDOW, clock=lambda: NOW)


def phone() -> str:
    return f"+97150{random.randint(1_000_000, 9_999_999)}"


def mail(who: str = "omar") -> str:
    return f"{who}-{uuid.uuid4().hex[:8]}@example.com"


def chat_id() -> str:
    return str(random.randint(700_000_000, 799_999_999))


async def chat(
    databases: Any,
    channel: str,
    key: str,
    *,
    deal: uuid.UUID | None = None,
    hours_ago: float | None = 1,
    purpose: str = "customer",
) -> None:
    """A thread as automation keeps it; `hours_ago`: when they last wrote (None: they never did)."""
    account = {
        "channel": channel,
        "provider": PROVIDERS[channel],
        "ext": f"{purpose}-test",
        "purpose": purpose,
    }
    async with databases.transaction(AUTO) as s:
        await s.execute(
            text(
                "INSERT INTO channel_accounts (channel, provider, external_account_id, display_name, address, "
                "purpose, secret_ref) VALUES (:channel, :provider, :ext, 'Test', 'test', :purpose, 'x') "
                "ON CONFLICT (provider, external_account_id) DO NOTHING"
            ),
            account,
        )
        await s.execute(
            text(
                "INSERT INTO threads (channel_account_id, external_key, deal_ref, last_inbound_at) "
                "SELECT id, :key, :deal, :heard FROM channel_accounts "
                "WHERE provider = :provider AND external_account_id = :ext"
            ),
            {
                "key": key,
                "deal": deal,
                "heard": None if hours_ago is None else NOW - timedelta(hours=hours_ago),
                "provider": account["provider"],
                "ext": account["ext"],
            },
        )


def where(found: ReplyAddress | None) -> tuple[str, str] | None:
    return None if found is None else (found.channel, found.address)


# ---------------------------------------------------------------- a reply: the thread it came on
async def test_a_telegram_chat_resolves_to_its_reply_address(databases: Any) -> None:
    chat = chat_id()
    message = parse_update(
        {
            "update_id": random.randint(1, 10**9),
            "message": {
                "message_id": 1,
                "date": int(datetime.now(UTC).timestamp()),
                "chat": {"id": int(chat), "type": "private"},
                "from": {"id": int(chat), "is_bot": False, "first_name": "Omar"},
                "text": "Hello",
            },
        }
    )
    assert message is not None
    deal = uuid.uuid4()
    async with databases.transaction(AUTO) as s:
        await record_telegram(s, message, BOT)
        thread_id = (await s.execute(select(Thread.id).where(Thread.external_key == chat))).scalar_one()
        await s.execute(update(Thread).where(Thread.id == thread_id).values(deal_ref=deal))
    addresses = book(databases, Buyer(others=(("telegram", chat),)))  # another of their phones (#365)
    for found in (await addresses.for_thread(thread_id), await addresses.for_deal(deal)):
        assert where(found) == ("telegram", chat)


# ---------------------------------------------------------------- what the AI starts itself: the deal's buyer
async def test_a_notice_to_our_salesperson_is_never_taken_for_the_buyers_chat(databases: Any) -> None:
    """The live fault: the website buyer left an email; the only thread with the deal was the salesperson's
    (the notice about the buyer's question), even one the salesperson had written in before."""
    deal, buyer = uuid.uuid4(), mail()
    await chat(databases, "email", mail("sales"), deal=deal, hours_ago=None)
    await chat(databases, "whatsapp", phone(), deal=deal, hours_ago=1, purpose="internal_alerts")
    who = Buyer((("email", buyer),))
    found = await book(databases, who).for_deal(deal)
    assert where(found) == ("email", buyer)
    assert found is not None and found.contact_ref == who.ref
    assert found.subject == "Your enquiry D-2026-00003"  # our first email to them says what it is about


async def test_the_chat_they_wrote_in_on_this_deal_comes_first(databases: Any) -> None:
    deal, theirs, email = uuid.uuid4(), chat_id(), mail()
    await chat(databases, "telegram", theirs, deal=deal, hours_ago=50)
    await chat(databases, "email", email, deal=uuid.uuid4(), hours_ago=1)  # newer, about something else
    found = await book(databases, Buyer((("email", email), ("telegram", theirs)))).for_deal(deal)
    assert where(found) == ("telegram", theirs)
    assert found is not None and found.subject is None


async def test_a_chat_on_this_deal_at_somebody_elses_address_is_not_the_buyers(databases: Any) -> None:
    """29 Dec: a visitor had typed a saved buyer's number, or two buyers were separated again: her chat still
    names this enquiry, and our team's answer to him would have gone to her."""
    deal, hers, his = uuid.uuid4(), chat_id(), mail()
    await chat(databases, "telegram", hers, deal=deal, hours_ago=1)
    assert where(await book(databases, Buyer((("email", his),))).for_deal(deal)) == ("email", his)
    assert await book(databases, Buyer()).for_deal(deal) is None


async def test_an_older_enquiry_of_the_same_chat_is_answered_there(databases: Any) -> None:
    """One chat, two enquiries: the thread names the newer deal only, so an answer on the older one was never
    sent. The chat is found by the buyer's own address."""
    older, theirs = uuid.uuid4(), chat_id()
    await chat(databases, "telegram", theirs, deal=uuid.uuid4(), hours_ago=2)
    assert where(await book(databases, Buyer((("telegram", theirs),))).for_deal(older)) == (
        "telegram",
        theirs,
    )


async def test_the_same_characters_on_another_channel_are_another_persons(databases: Any) -> None:
    """A WhatsApp thread is a phone number, a Telegram one a chat id: never mixed up."""
    same, email = chat_id(), mail()
    await chat(databases, "whatsapp", same, deal=uuid.uuid4(), hours_ago=1)
    found = await book(databases, Buyer((("telegram", same), ("email", email)))).for_deal(uuid.uuid4())
    assert where(found) == ("telegram", same)
    only_mail = await book(databases, Buyer((("email", email),))).for_deal(uuid.uuid4())
    assert where(only_mail) == ("email", email)


@pytest.mark.parametrize(("hours_ago", "channel"), [(23, "whatsapp"), (25, "email")])
async def test_whatsapp_is_used_only_while_it_takes_our_words(
    databases: Any, hours_ago: float, channel: str
) -> None:
    deal, number, email = uuid.uuid4(), phone(), mail()
    await chat(databases, "whatsapp", number, deal=deal, hours_ago=hours_ago)
    found = await book(databases, Buyer((("whatsapp", number), ("email", email)))).for_deal(deal)
    assert where(found) == (channel, {"whatsapp": number, "email": email}[channel])


async def test_a_closed_whatsapp_is_the_last_resort_so_the_salesperson_hears_it(databases: Any) -> None:
    """Nothing else is known: the sender refuses it (window_closed) and the salesperson is told; saying
    nothing at all would leave everybody believing the buyer was answered."""
    number = phone()
    found = await book(databases, Buyer((("whatsapp", number),))).for_deal(uuid.uuid4())
    assert where(found) == ("whatsapp", number)


async def test_a_stop_counts_on_its_channel_until_they_write_there_again(databases: Any) -> None:
    """#147, §8.1 step 7."""
    deal, theirs, email = uuid.uuid4(), chat_id(), mail()
    await chat(databases, "telegram", theirs, deal=deal, hours_ago=5)
    addresses = (("telegram", theirs), ("email", email))
    after = Buyer(addresses, {"telegram": NOW - timedelta(hours=1)})  # stopped after their last message
    assert where(await book(databases, after).for_deal(deal)) == ("email", email)
    before = Buyer(addresses, {"telegram": NOW - timedelta(hours=9)})  # they wrote there again since
    assert where(await book(databases, before).for_deal(deal)) == ("telegram", theirs)
    everywhere = Buyer(addresses, dict.fromkeys(("telegram", "email"), NOW))
    assert await book(databases, everywhere).for_deal(deal) is None


async def test_a_buyer_with_no_address_is_told_at_their_next_message(databases: Any) -> None:
    deal = uuid.uuid4()
    await chat(databases, "whatsapp", "anon:7f3a", deal=deal, hours_ago=1)  # an anonymised buyer's thread
    assert await book(databases, Buyer()).for_deal(deal) is None


async def test_the_subject_follows_the_buyers_language(databases: Any) -> None:
    found = await book(databases, Buyer((("email", mail()),), language="ar")).for_deal(uuid.uuid4())
    assert found is not None and found.subject is not None
    assert "D-2026-00003" in found.subject and not found.subject.startswith("Your enquiry")

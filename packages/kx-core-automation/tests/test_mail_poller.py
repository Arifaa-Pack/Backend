"""#145 (16 Dec, Hamthan): the mailbox poller reads the Junk folder too; a server with no Junk folder is fine."""

from __future__ import annotations

from typing import Any

import pytest

from kx.automation._shared.channels import ChannelError
from kx.automation.email.stalwart import MailboxPoller


class FakeJmap:
    def __init__(self, boxes: dict[str, list[str]]) -> None:
        self.boxes = boxes  # folder -> the email ids in it
        self.marked: list[str] = []

    async def mailbox(self, role: str) -> str:
        if role not in self.boxes:
            raise ChannelError("stalwart", f"no_{role}_mailbox", retryable=False)
        return f"box-{role}"

    async def call(self, *calls: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
        name, args = calls[0]
        if name == "Email/set":
            self.marked.extend(args["update"])
            return [{}]
        folder = args["filter"]["inMailbox"].removeprefix("box-")
        ids = self.boxes[folder]
        return [{"ids": ids}, {"list": [{"id": i, "blobId": f"blob-{i}"} for i in ids]}]

    async def download(self, blob_id: str, name: str = "message.eml") -> bytes:
        return blob_id.encode()


async def test_the_junk_folder_is_read_with_its_own_handler() -> None:
    jmap = FakeJmap({"inbox": ["a"], "junk": ["j1", "j2"]})
    poller = MailboxPoller(jmap)  # type: ignore[arg-type]
    seen: list[tuple[str, str]] = []

    async def inbox(email_id: str, raw: bytes) -> None:
        seen.append(("inbox", email_id))

    async def junk(email_id: str, raw: bytes) -> None:
        seen.append(("junk", email_id))

    assert await poller.poll(inbox) == 1
    assert await poller.poll(junk, folder="junk") == 2
    assert seen == [("inbox", "a"), ("junk", "j1"), ("junk", "j2")] and jmap.marked == ["a", "j1", "j2"]


async def test_no_junk_folder_reads_nothing_but_no_inbox_is_an_error() -> None:
    poller = MailboxPoller(FakeJmap({"inbox": []}))  # type: ignore[arg-type]

    async def handle(email_id: str, raw: bytes) -> None:
        raise AssertionError("nothing to read")

    assert await poller.poll(handle, folder="junk") == 0
    with pytest.raises(ChannelError):
        await MailboxPoller(FakeJmap({})).poll(handle)  # type: ignore[arg-type]

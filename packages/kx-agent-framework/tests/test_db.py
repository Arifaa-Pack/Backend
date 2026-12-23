from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text

from kx.agents.knowledge.service import NO_VECTORS, KbSource, KnowledgeBase, KnowledgeIndexer
from kx.agents.llm.service import ModelRouter
from kx.agents.memory.service import open_checkpointer
from kx.agents.orm import Base
from kx.agents.runtime.service import AgentService, InboundTurn
from kx.agents.testing import INTRO, FakeCrmGateway, HashEmbedder, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import AiRole, DealStage
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db


async def _scalar(dbs: Any, sql: str, **params: Any) -> Any:
    async with dbs.transaction(LogicalDb.AGENTS) as s:
        return (await s.execute(text(sql), params)).scalar()


async def test_orm_matches_ddl(databases: Any) -> None:
    async with databases.transaction(LogicalDb.AGENTS) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT table_name, column_name, is_nullable FROM information_schema.columns "
                    "WHERE table_schema = 'agents'"
                )
            )
        ).all()
    ddl = {(r.table_name, r.column_name): r.is_nullable == "YES" for r in rows}
    for table in Base.metadata.tables.values():
        for col in table.columns:
            assert (table.name, col.name) in ddl, f"{table.name}.{col.name} not in DDL"
            assert ddl[(table.name, col.name)] == bool(col.nullable) or col.primary_key, (
                f"{table.name}.{col.name}"
            )
        assert {c for t, c in ddl if t == table.name} == {c.name for c in table.columns}, table.name


async def test_one_run_per_trigger_event(databases: Any) -> None:
    deal = make_deal(DealStage.NEW, missing=["quantity"])
    model = ScriptedChatModel(script=["Hello! I'm the AI assistant. How many pieces do you need?"])
    svc = AgentService(databases=databases, gateway=FakeCrmGateway(deal), models=ModelRouter.static(model))
    sent: list[str] = []

    async def deliver(body: str, language: str) -> None:
        sent.append(body)

    turn = InboundTurn(
        channel="whatsapp",
        text="Hi, I need PET bottles",
        deal_id=deal.deal_id,
        thread_key=f"whatsapp:{uuid.uuid7()}",
        trigger_event="message.received.v1",
        trigger_event_id=uuid.uuid7(),
    )
    first = await svc.handle_turn(turn, deliver)
    second = await svc.handle_turn(turn, deliver)
    assert first.status == "ok" and second.status == "duplicate" and len(sent) == 1
    eid = turn.trigger_event_id
    assert await _scalar(databases, "SELECT count(*) FROM agent_runs WHERE trigger_event_id = :e", e=eid) == 1
    assert (
        await _scalar(databases, "SELECT input_tokens FROM agent_runs WHERE trigger_event_id = :e", e=eid)
        == 10
    )
    assert (
        await _scalar(
            databases,
            "SELECT count(*) FROM turns t JOIN conversations c ON c.id = t.conversation_id "
            "WHERE c.deal_ref = :d",
            d=deal.deal_id,
        )
        == 2
    )
    assert (
        await _scalar(
            databases,
            "SELECT count(*) FROM outbox_events WHERE event_type = 'agent.run_completed.v1' "
            "AND payload->>'deal_ref' = :d",
            d=str(deal.deal_id),
        )
        == 1
    )


class _Docs:
    def __init__(self, docs: dict[str, KbSource]) -> None:
        self.docs = docs

    async def fetch(self, collection: str, cms_id: str, language: str) -> KbSource | None:
        return self.docs.get(cms_id)


async def test_rrf_hybrid_search_ranks_and_flags_gaps(databases: Any) -> None:
    now = datetime.now(UTC)
    tag = uuid.uuid7().hex[:8]
    docs = {
        f"pet-{tag}": KbSource(
            "products",
            f"pet-{tag}",
            "1",
            "en",
            "PET bottles",
            f"PET bottles 500 ml crystal clear for water and juice {tag}. Food grade.",
            now,
        ),
        f"hdpe-{tag}": KbSource(
            "products",
            f"hdpe-{tag}",
            "1",
            "en",
            "HDPE jerrycans",
            "HDPE jerrycans 20 litre for chemicals and oil. UN certified.",
            now,
        ),
        f"iso-{tag}": KbSource(
            "certifications",
            f"iso-{tag}",
            "1",
            "en",
            "ISO 22000",
            "Our factory is ISO 22000 and FSSC certified for food packaging.",
            now,
        ),
    }
    embedder = HashEmbedder()
    indexer = KnowledgeIndexer(databases, embedder, _Docs(docs))
    for cms_id, d in docs.items():
        assert await indexer.reindex(d.collection, cms_id, "en") == 1
    assert await indexer.reindex("products", f"pet-{tag}", "en") == 0  # unchanged content is skipped
    kb = KnowledgeBase(databases, embedder)
    result = await kb.search(f"clear PET bottles for juice {tag}", "en")
    assert result.hits[0].title == "PET bottles" and not result.weak
    assert result.hits[0].score > result.hits[-1].score
    assert (await kb.search("zzqx unrelated wording", "en")).weak

    # D28: the embedding call fails or takes > 2 s -> full-text only, still the right document
    class Broken(HashEmbedder):
        async def embed_query(self, text: str) -> list[float]:
            raise ConnectionError("embeddings container down")

    class Slow(HashEmbedder):
        async def embed_query(self, text: str) -> list[float]:
            await asyncio.sleep(1)
            return await super().embed_query(text)

    for slow_or_broken in (Broken(), Slow()):
        fallback = KnowledgeBase(databases, slow_or_broken, query_timeout_seconds=0.05)
        result = await fallback.search(f"PET bottles juice {tag}", "en")
        assert result.hits and result.hits[0].title == "PET bottles" and not result.weak

    # 17 Nov: how buyers write. Not every word is in the content, so the strict query finds nothing; the any-word
    # step still finds the right document. Operator characters in the question are plain text, never syntax.
    down = KnowledgeBase(databases, Broken(), query_timeout_seconds=0.05)
    asked = await down.search(
        f"hi, do you make bottles suitable for my juice brand? {tag} (urgent) & thanks!", "en"
    )
    assert asked.hits and asked.hits[0].title == "PET bottles" and not asked.weak
    cert = await down.search("which ISO certificate does the plant hold", "en")
    assert "ISO 22000" in [h.title for h in cert.hits[:3]]  # the agent reads the top hits, not only the first
    assert (await down.search("zzqx qqwv", "en")).weak  # nothing at all: still a gap for the content team
    assert (await down.search("!!! :: &", "en")).weak  # no words: no query error


async def test_content_published_while_embeddings_are_down_still_reaches_the_ai(databases: Any) -> None:
    """WP-E3 (2 Dec e2e): with the embedding server down, a publish stores the chunks without vectors instead of
    failing; full-text search finds them at once; `kx reindex` (or the next publish) adds the vectors."""
    now = datetime.now(UTC)
    tag = uuid.uuid7().hex[:8]
    doc = KbSource(
        "products", f"foil-{tag}", "1", "en", "Foil rolls", f"Aluminium foil rolls 45 cm {tag}.", now
    )

    class Down(HashEmbedder):
        async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
            raise ConnectionError("embeddings container down")

        async def embed_query(self, text: str) -> list[float]:
            raise ConnectionError("embeddings container down")

    assert await KnowledgeIndexer(databases, Down(), _Docs({doc.cms_id: doc})).reindex(
        "products", doc.cms_id, "en"
    )
    async with databases.transaction(LogicalDb.AGENTS) as s:
        stored = (
            await s.execute(
                text(
                    "SELECT c.embedding IS NULL AS empty, c.embedding_model FROM kb_chunks c "
                    "JOIN kb_documents d ON d.id = c.document_id WHERE d.cms_id = :id"
                ),
                {"id": doc.cms_id},
            )
        ).all()
    assert stored and all(r.empty and r.embedding_model == NO_VECTORS for r in stored)
    found = await KnowledgeBase(databases, Down(), query_timeout_seconds=0.05).search(
        f"foil rolls {tag}", "en"
    )
    assert found.hits and found.hits[0].title == "Foil rolls"

    # the server is back: the next publish of the same content embeds it (it is not skipped as unchanged)
    up = KnowledgeIndexer(databases, HashEmbedder(), _Docs({doc.cms_id: doc}))
    assert await up.reindex("products", doc.cms_id, "en") == len(stored)
    assert await up.reindex("products", doc.cms_id, "en") == 0  # now really unchanged
    result = await KnowledgeBase(databases, HashEmbedder()).search(f"aluminium foil rolls {tag}", "en")
    assert result.hits[0].title == "Foil rolls" and result.hits[0].similarity > 0


async def test_a_qualified_deal_is_answered_by_the_quotation_role_and_nothing_waits(
    databases: Any, pg_databases: dict[str, str]
) -> None:
    """#246 (16 Dec): the CRM drafts the first quote at full qualification (`jobs.on_deal_qualified`). The
    buyer's turn on a qualified deal, with no price word, goes to the conversation agent as the quotation role
    (its request_quote never drafts twice) and no graph waits for the approval: automation sends the approved
    quote, as for a deal entered by hand. An approval outcome with nothing waiting says nothing."""
    deal = make_deal(DealStage.QUALIFIED)
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(
        script=[tool_call("request_quote"), "Your quotation is being prepared. Anything else I can note?"]
    )
    sent: list[str] = []

    async def deliver(body: str, language: str) -> None:
        sent.append(body)

    async with open_checkpointer(pg_databases["agents"]) as saver:
        svc = AgentService(
            databases=databases,
            gateway=gw,
            models=ModelRouter.static(model),
            checkpointer=saver,
            deal_summaries=False,  # the script holds exactly the graph's replies
        )
        turn = InboundTurn(
            channel="whatsapp",
            text="That is all for now, thanks",
            deal_id=deal.deal_id,
            thread_key=f"whatsapp:{uuid.uuid7()}",
            trigger_event="message.received.v1",
            trigger_event_id=uuid.uuid7(),
        )
        first = await svc.handle_turn(turn, deliver)
        assert first.route.graph and (first.route.graph.value, first.route.role) == (
            "conversation",
            AiRole.QUOTATION,
        )
        assert ("request_quote", None) in gw.calls
    async with open_checkpointer(pg_databases["agents"], setup=False) as saver2:  # fresh process
        svc2 = AgentService(
            databases=databases, gateway=gw, models=ModelRouter.static(model), checkpointer=saver2
        )
        done = await svc2.resume_quotation(
            deal.deal_id,
            {"kind": "rejected", "note": "x"},
            trigger_event="quote.rejected.v1",
            trigger_event_id=uuid.uuid7(),
            deliver=deliver,
        )
    assert done is not None and done.reply is None and done.status == "ok"
    assert sent == [f"{INTRO} Your quotation is being prepared. Anything else I can note?"]  # #229


# ---------------------------------------------------------------- D65 (#113, #7): READY_TO_CLOSE takeover
# #150 (16 Dec): the fixed line no longer offers product details or samples
FALLBACK = "Thank you for your message. Sara from our sales team will get back to you as soon as possible."


@pytest.mark.parametrize(("taken", "expected"), [("quiet", None), ("fallback", FALLBACK)])
async def test_taken_over_channel_is_quiet_then_holds_after_the_fallback_hours(
    databases: Any, taken: str, expected: str | None
) -> None:
    """The final quote's channel is taken over: the AI says nothing there; once 12 working hours passed
    without a staff reply it sends the holding line only (never payment or bank details) and re-alerts."""
    deal = make_deal(DealStage.READY_TO_CLOSE).model_copy(
        update={f"{taken}_channels": ("whatsapp",), "salesperson_name": "Sara"}
    )
    model = ScriptedChatModel(script=[])  # any model call would fail the test
    gw = FakeCrmGateway(deal)
    svc = AgentService(databases=databases, gateway=gw, models=ModelRouter.static(model))
    sent: list[str] = []

    async def deliver(body: str, language: str) -> None:
        sent.append(body)

    turn = InboundTurn(
        channel="whatsapp",
        text="How do I pay the advance? Can you send your bank details?",
        deal_id=deal.deal_id,
        thread_key=f"whatsapp:{uuid.uuid7()}",
        trigger_event="message.received.v1",
        trigger_event_id=uuid.uuid7(),
    )
    result = await svc.handle_turn(turn, deliver)
    assert model.calls == [] and result.reply == expected
    assert sent == ([] if expected is None else [expected])
    # D-3: the CRM records the WhatsApp message itself (message_in, which feeds the salesperson's inbox)
    assert not [c for c in gw.calls if c[0] == "add_timeline" or c == ("record_message", "in")]
    assert (("record_message", "out") in gw.calls) == (expected is not None)
    assert (("realert", "takeover_fallback") in gw.calls) == (expected is not None)
    assert result.status == ("silent" if expected is None else "held")

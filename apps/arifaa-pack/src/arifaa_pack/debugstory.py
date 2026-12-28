"""`kx debug deal <id>`: one deal's whole story from the databases, and what it waits for (8 Dec, WP-G5).

Why: in the end-to-end test a negotiation "froze" (the buyer's e-mail reply got no answer) and finding out
why meant opening four databases in pgAdmin. This command reads the CRM, automation and agents databases one
after another (read-only; never SQL across databases), merges the rows in time order and ends with "Waiting
for:", from fixed rules over the same rows: the AI paused or a channel taken over, an approval or a request
open, a reply held until a time or blocked, a job failed or overdue, a buyer message no AI run answered.

Never shown: quote prices, costs, the minimum price or ladder steps (no such column is read). Message texts
and timeline summaries only with `--texts`, masked; production refuses `--texts`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.db import Databases
from kx.core.logging import mask_pii
from kx.core.settings import CoreSettings, Environment, LogicalDb

JOB_OVERDUE: Final = timedelta(minutes=2)  # Beat sweeps every 30 s: two minutes late = nothing runs it
TEXT_CHARS: Final = 300
Row = dict[str, Any]
Fmt = Callable[[datetime | None], str]


@dataclass(frozen=True, slots=True)
class Step:
    at: datetime
    where: str  # crm | automation | agents
    what: str
    detail: str = ""


@dataclass(slots=True)
class Facts:
    """What the rules look at (filled from the three databases)."""

    now: datetime
    stage: str = ""
    ai_enabled: bool = True
    ai_paused_reason: str | None = None
    ai_paused_at: datetime | None = None
    opted_out_at: datetime | None = None
    followups_paused_at: datetime | None = None
    takeovers: list[Row] = field(default_factory=list)
    approvals: list[Row] = field(default_factory=list)  # pending only
    tasks: list[Row] = field(default_factory=list)  # open only
    changes: list[Row] = field(default_factory=list)  # open / in progress only
    outbound: list[Row] = field(default_factory=list)  # newest first
    jobs: list[Row] = field(default_factory=list)  # todo / running / failed
    runs: list[Row] = field(default_factory=list)  # newest first
    last_buyer_at: datetime | None = None


def _utc(at: datetime | None) -> str:
    return at.strftime("%d %b %H:%M:%S") if at else "-"


def _people(f: Facts, t: Fmt) -> list[str]:
    """Waiting for a person: stopped, AI off or paused, a channel taken over, an approval or a request."""
    out: list[str] = []
    if f.opted_out_at:
        out.append(f"The buyer stopped all messages ({t(f.opted_out_at)}): no AI replies, no follow-ups.")
    if not f.ai_enabled:
        out.append("The AI is switched off for this deal: a person answers.")
    if f.ai_paused_reason:
        out.append(f"The AI is paused ({f.ai_paused_reason}) since {t(f.ai_paused_at)}: a person resumes it.")
    out.extend(
        f"{r['channel']} is taken over by a person since {t(r['taken_at'])}: the AI is quiet there."
        for r in f.takeovers
    )
    out.extend(
        f"Approval '{r['kind']}' waits for the {r['required_role']} since {t(r['submitted_at'])}"
        f" (deadline {t(r['deadline_at'])})."
        for r in f.approvals
    )
    out.extend(
        f"Open task '{r['kind']}' since {t(r['created_at'])} (the AI holds the buyer)." for r in f.tasks
    )
    out.extend(
        f"Request '{r['type']}' is {r['status']} since {t(r['created_at'])}; it waits for: {r['waits_for']}."
        for r in f.changes
    )
    return out


def _machines(f: Facts, t: Fmt) -> list[str]:
    """Waiting for the system: a held or refused message, a failed or overdue job, an unanswered turn."""
    out = [
        f"A '{r['kind']}' message is held until {t(r['not_before'])} (contact hours / rate limit)."
        for r in f.outbound
        if r["status"] == "queued" and r["not_before"] and r["not_before"] > f.now
    ]
    if f.outbound and f.outbound[0]["status"] in ("blocked", "failed", "cancelled"):
        last = f.outbound[0]
        why = last["block_reason"] or last["error"] or "-"
        out.append(f"The last '{last['kind']}' message was not sent: {last['status']} ({why}).")
    for j in f.jobs:
        if j["status"] == "failed":
            out.append(f"Job {j['task']} failed after {j['attempts']} tries: {j['last_error'] or '-'}")
        elif j["status"] == "todo" and j["run_at"] <= f.now - JOB_OVERDUE:
            out.append(f"Job {j['task']} was due at {t(j['run_at'])} and has not run: are the workers up?")
    run = f.runs[0] if f.runs else None
    if f.last_buyer_at and (run is None or run["started_at"] < f.last_buyer_at):
        out.append(
            f"The buyer's last message ({t(f.last_buyer_at)}) has no AI run yet:"
            " check the jobs above and the worker-ai log."
        )
    elif run is not None and run["status"] in ("failed", "blocked", "handoff"):
        out.append(f"The last AI run ended '{run['status']}': {run['error'] or 'see turn.finished'}.")
    if f.followups_paused_at:
        out.append(f"Follow-ups are paused by a person since {t(f.followups_paused_at)}.")
    return out


def verdict(f: Facts, fmt: Fmt | None = None) -> list[str]:
    """What the deal is waiting for, people first, then the system. Pure: tested without a database. `fmt`
    writes a time (the company's timezone in the command)."""
    t = fmt or _utc
    return _people(f, t) + _machines(f, t)


def _txt(value: str | None, texts: bool) -> str:
    if not texts or not value:
        return ""
    clean = mask_pii(" ".join(value.split()))
    return clean if len(clean) <= TEXT_CHARS else clean[:TEXT_CHARS] + "…"


async def _rows(s: AsyncSession, sql: str, **params: Any) -> list[Row]:
    return [dict(r) for r in (await s.execute(text(sql), params)).mappings().all()]


async def find_deal(s: AsyncSession, ref: str) -> Row | None:
    """A deal by its id or its number (as the CRM shows it)."""
    found = await _rows(
        s,
        "SELECT id, number, stage, ai_enabled, ai_paused_reason, ai_paused_at, opted_out_at,"
        " followups_paused_at, next_action_at, next_action_kind, created_at"
        " FROM crm.deals WHERE id::text = :r OR number = :r",
        r=ref.strip(),
    )
    return found[0] if found else None


_TIMELINE: Final = (
    "SELECT kind, channel, direction, actor_type, summary, at FROM crm.timeline_events"
    " WHERE deal_id = :d ORDER BY at"
)
_AUDIT: Final = (
    "SELECT action, actor_type, trace_id, at FROM crm.audit_events WHERE entity_id = :d ORDER BY at"
)
_APPROVALS: Final = (
    "SELECT a.kind, a.required_role, a.submitted_at, a.deadline_at FROM crm.approvals a"
    " JOIN crm.quote_versions v ON v.id = a.quote_version_id JOIN crm.quotes q ON q.id = v.quote_id"
    " WHERE q.deal_id = :d AND a.status = 'pending'"
)
_VERSIONS: Final = (
    "SELECT v.version_no, v.kind, v.status, v.created_at FROM crm.quote_versions v"
    " JOIN crm.quotes q ON q.id = v.quote_id WHERE q.deal_id = :d"
)
_TASKS: Final = "SELECT kind, created_at FROM crm.tasks WHERE deal_id = :d AND status = 'open'"
_CHANGES: Final = (
    "SELECT type, status, waits_for, created_at FROM crm.change_requests"
    " WHERE deal_id = :d AND status IN ('open', 'in_progress')"
)
_TAKEOVERS: Final = "SELECT channel, taken_at, reason FROM crm.channel_takeovers WHERE deal_id = :d"


def _timeline_step(r: Row, texts: bool) -> Step:
    where = ", ".join(x for x in (r["direction"], r["channel"]) if x)
    return Step(r["at"], "crm", f"timeline {r['kind']} ({r['actor_type']}{', ' + where if where else ''})",
                _txt(r["summary"], texts))  # fmt: skip


async def _crm(s: AsyncSession, deal: uuid.UUID, f: Facts, steps: list[Step], texts: bool) -> None:
    steps.extend(_timeline_step(r, texts) for r in await _rows(s, _TIMELINE, d=deal))
    steps.extend(
        Step(r["at"], "crm", f"audit {r['action']} ({r['actor_type']})", f"trace {r['trace_id'] or '-'}")
        for r in await _rows(s, _AUDIT, d=str(deal))
    )
    steps.extend(
        Step(r["created_at"], "crm", f"quote v{r['version_no']} {r['kind']}", f"now {r['status']}")
        for r in await _rows(s, _VERSIONS, d=deal)
    )
    f.approvals = await _rows(s, _APPROVALS, d=deal)
    f.tasks = await _rows(s, _TASKS, d=deal)
    f.changes = await _rows(s, _CHANGES, d=deal)
    f.takeovers = await _rows(s, _TAKEOVERS, d=deal)


_INBOUND: Final = (
    "SELECT m.id, m.kind, m.text, m.received_at, a.channel FROM automation.inbound_messages m"
    " JOIN automation.threads t ON t.id = m.thread_id"
    " JOIN automation.channel_accounts a ON a.id = t.channel_account_id"
    " WHERE t.deal_ref = :d ORDER BY m.received_at"
)
_OUTBOUND: Final = (
    "SELECT id, kind, status, block_reason, error, not_before, sent_at, created_at, body"
    " FROM automation.outbound_messages WHERE deal_ref = :d ORDER BY created_at DESC"
)
_JOBS: Final = (
    "SELECT task, status, run_at, attempts, last_error FROM automation.scheduled_jobs"
    " WHERE status IN ('todo', 'running', 'failed') AND args::text LIKE ANY(:p) ORDER BY run_at"
)


def _outbound_step(o: Row, texts: bool) -> Step:
    held = f", held until {_utc(o['not_before'])} UTC" if o["not_before"] else ""
    why = f" ({o['block_reason'] or o['error']})" if o["block_reason"] or o["error"] else ""
    what = f"message out '{o['kind']}': {o['status']}{why}{held}"
    return Step(o["created_at"], "automation", what, _txt(o["body"], texts))


async def _automation(s: AsyncSession, deal: uuid.UUID, f: Facts, steps: list[Step], texts: bool) -> None:
    ids = [str(deal)]
    for r in await _rows(s, _INBOUND, d=deal):
        ids.append(str(r["id"]))
        f.last_buyer_at = max(f.last_buyer_at or r["received_at"], r["received_at"])
        what = f"buyer message in ({r['channel']}, {r['kind']})"
        steps.append(Step(r["received_at"], "automation", what, _txt(r["text"], texts)))
    f.outbound = await _rows(s, _OUTBOUND, d=deal)
    ids.extend(str(o["id"]) for o in f.outbound)
    steps.extend(_outbound_step(o, texts) for o in f.outbound)
    # a job names its deal or its message in its args (or in the event it carries)
    f.jobs = await _rows(s, _JOBS, p=[f"%{i}%" for i in ids])


_TURNS: Final = (
    "SELECT t.speaker, t.ai_role, t.text, t.created_at, c.channel FROM agents.turns t"
    " JOIN agents.conversations c ON c.id = t.conversation_id"
    " WHERE c.deal_ref = :d ORDER BY t.created_at"
)
_RUNS: Final = (
    "SELECT role, graph, status, error, input_tokens, output_tokens, latency_ms, started_at"
    " FROM agents.agent_runs WHERE deal_ref = :d ORDER BY started_at DESC"
)


def _run_step(r: Row) -> Step:
    detail = f"{r['input_tokens']}+{r['output_tokens']} tokens, {r['latency_ms'] or '-'} ms"
    if r["error"]:
        detail += f", error: {mask_pii(r['error'])[:200]}"
    return Step(r["started_at"], "agents", f"AI run {r['role']}/{r['graph']}: {r['status']}", detail)


async def _agents(s: AsyncSession, deal: uuid.UUID, f: Facts, steps: list[Step], texts: bool) -> None:
    for r in await _rows(s, _TURNS, d=deal):
        who = r["speaker"] + (f" ({r['ai_role']})" if r["ai_role"] else "")
        steps.append(Step(r["created_at"], "agents", f"{r['channel']}: {who}", _txt(r["text"], texts)))
    f.runs = await _rows(s, _RUNS, d=deal)
    steps.extend(_run_step(r) for r in f.runs)


@dataclass(frozen=True, slots=True)
class Story:
    deal: Row
    steps: Sequence[Step]
    facts: Facts


async def deal_story(
    dbs: Databases, ref: str, *, texts: bool = False, since: timedelta | None = None
) -> Story | None:
    """Read the three databases one after another (no cross-database SQL) and merge the rows by time."""
    async with dbs.transaction(LogicalDb.CRM) as s:
        deal = await find_deal(s, ref)
        if deal is None:
            return None
        deal_id = deal["id"]
        f = Facts(
            now=datetime.now(UTC),
            stage=deal["stage"],
            ai_enabled=deal["ai_enabled"],
            ai_paused_reason=deal["ai_paused_reason"],
            ai_paused_at=deal["ai_paused_at"],
            opted_out_at=deal["opted_out_at"],
            followups_paused_at=deal["followups_paused_at"],
        )
        steps = [Step(deal["created_at"], "crm", "deal created", f"stage now {deal['stage']}")]
        await _crm(s, deal_id, f, steps, texts)
    async with dbs.transaction(LogicalDb.AUTOMATION) as s:
        await _automation(s, deal_id, f, steps, texts)
    async with dbs.transaction(LogicalDb.AGENTS) as s:
        await _agents(s, deal_id, f, steps, texts)
    steps.sort(key=lambda st: st.at)
    if since is not None:
        steps = [st for st in steps if st.at >= f.now - since]
    return Story(deal, steps, f)


async def recent_deals(dbs: Databases, limit: int = 10) -> list[Row]:
    async with dbs.transaction(LogicalDb.CRM) as s:
        return await _rows(
            s,
            "SELECT id, number, stage, ai_paused_reason, updated_at FROM crm.deals"
            " WHERE deleted_at IS NULL ORDER BY updated_at DESC LIMIT :n",
            n=limit,
        )


def check_texts_allowed(core: CoreSettings, texts: bool) -> None:
    """WP-G10: on the server --texts follows the logs' own switch (KX_LOG_CONTENT, on by the server plan of
    9 Dec): where the logs may show the buyer's messages, this command may too."""
    if texts and core.env is Environment.PRODUCTION and not core.log_content:
        raise SystemExit("--texts shows buyer messages: refused in production unless KX_LOG_CONTENT=true")


def _local(at: datetime | None, zone: ZoneInfo) -> str:
    return at.astimezone(zone).strftime("%d %b %H:%M:%S") if at else "-"


def render(story: Story, tz: str) -> str:
    zone = ZoneInfo(tz)
    d = story.deal
    head = f"Deal {d['number']} ({d['id']})  stage {d['stage']}"
    if d["next_action_at"]:
        head += f"  next: {d['next_action_kind']} at {_local(d['next_action_at'], zone)}"
    lines = [head, f"Times in {tz}.", ""]
    width = max((len(st.what) for st in story.steps), default=10)
    for st in story.steps:
        detail = f"  | {st.detail}" if st.detail else ""
        lines.append(f"{_local(st.at, zone)}  {st.where:<10}  {st.what:<{width}}{detail}")
    if story.facts.jobs:
        lines += ["", "Jobs still open or failed:"]
        for j in story.facts.jobs:
            err = f"  last error: {j['last_error']}" if j["last_error"] else ""
            due = _local(j["run_at"], zone)
            lines.append(f"  {j['task']:<28} {j['status']:<8} due {due} tries {j['attempts']}{err}")
    waiting = verdict(story.facts, lambda at: _local(at, zone))
    lines += ["", "Waiting for:"]
    lines += [f"  - {w}" for w in waiting] or ["  nothing: no rule matched (read the last steps above)"]
    return "\n".join(lines)


def render_recent(rows: Sequence[Row], tz: str) -> str:
    zone = ZoneInfo(tz)
    return "\n".join(
        f"{r['number']:<12} {r['id']}  {r['stage']:<16} {r['ai_paused_reason'] or '':<14}"
        f" updated {_local(r['updated_at'], zone)}"
        for r in rows
    )

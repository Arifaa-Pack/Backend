"""Durable background jobs: a PostgreSQL schedule table that Celery Beat sweeps (11 Nov, D25).

Why a table and not Celery ETAs (Recommendation, Platform contest round 4):
* long waits (day 2/5/10 follow-ups, the 30/60/120-minute staff ladder) must survive a broker failover —
  Celery's Redis guide warns ETAs longer than the visibility timeout are "executed again, and again";
* "the broker is not a database": a lost Redis may cost a few seconds, never a reminder;
* replace / pull-forward / cancel by key are plain SQL.

Write path:  service -> `JobStore.enqueue(...)` (own transaction) -> `Kicker.kick(jobs)` for work due now.
             A wait shorter than the sweep (a reply held 4 seconds, a first retry) is handed over at once with
             that delay; the row stays the record, so a lost message is found by the sweep.
Dispatch:    Beat every 30 s -> `dispatch_due()` -> kick; the worker runs `JobRunner.run(job_id)`. The kicker
             routes each task to its queue (AI turns apart from sends, D-6) and does not resend a job whose
             queue still holds messages (it is waiting, not lost: D-7, live test 18 Nov).
Run:         `claim()` is atomic (one runner per job; one job at a time per `lock_key`, oldest first)
             -> handler -> `finish()` (kicks the next job on the same lock) or `fail()` (back-off retry).
Recovery:    rows left `running` by a dead worker go back to `todo` (`recover()`); every handler is idempotent
             because `acks_late` can redeliver (Fallback plan: "No job runs twice with effect").

Packages never import Celery: they get a `JobStore` (and the `Kicker` the app built over Celery).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

import orjson
from sqlalchemy import TextClause, text

from kx.core.causes import explain
from kx.core.db import Databases
from kx.core.identity import new_id
from kx.core.logging import bound_ids, get_logger, raised_at
from kx.core.settings import LogicalDb

log = get_logger(__name__)

# WP-G3 (8 Dec): the names a job's args or event payload use for the ids a log line carries
_ID_NAMES: Final[dict[str, tuple[str, ...]]] = {
    "deal_ref": ("deal_ref", "deal_id"),
    "message_ref": ("message_ref", "inbound_id", "message_id", "outbound_id"),
    "contact_ref": ("contact_ref", "contact_id"),
    "conversation_id": ("conversation_id",),
}


def ids_of(args: Mapping[str, Any]) -> dict[str, object]:
    """The deal / message / contact a job is about, from its args or (event jobs) the event, so every line the
    job writes carries them and a tester can follow one deal across api, worker and worker-ai."""
    ids: dict[str, object] = {}
    sources: list[Mapping[str, Any]] = [args]
    event = args.get("event")
    if isinstance(event, Mapping):
        ids["event_type"] = event.get("event_type")
        ids["event_id"] = event.get("event_id")
        if isinstance(payload := event.get("payload"), Mapping):
            sources.insert(0, payload)
        if event.get("aggregate_type") == "deal" and event.get("aggregate_id"):
            ids["deal_ref"] = event["aggregate_id"]
    for target, names in _ID_NAMES.items():
        for source in sources:
            found = next((source[n] for n in names if isinstance(source.get(n), str | uuid.UUID)), None)
            if found is not None and target not in ids:
                ids[target] = found
    return {k: v for k, v in ids.items() if v is not None}


_SCHEMAS: Final = frozenset({"automation"})
DISPATCH_GRACE: Final = timedelta(seconds=60)  # a kicked job not claimed by then may be kicked again
SWEEP: Final = timedelta(seconds=30)  # Beat's `dispatch_due`: what is due sooner is never left to it
_JUST_AFTER: Final = 0.3  # seconds: a job started before its time would not be claimed
STUCK_AFTER: Final = timedelta(minutes=15)  # longest legitimate task run (PDF + upload + send)
# 29 Dec: how long a running job keeps the others on its lock waiting. A worker stopped in the middle leaves
# its job "running" until STUCK_AFTER; the buyer's next message must not wait that long for its answer
LOCK_HELD: Final = timedelta(minutes=5)

# {t} = <schema>.scheduled_jobs (validated schema name, never user input)
_SQL: Final[dict[str, str]] = {
    "insert": (
        "INSERT INTO {t} (id, task, args, dedup_key, lock_key, run_at, max_attempts, created_at, updated_at) "
        "VALUES (:id, :task, CAST(:args AS jsonb), :dk, :lk, :at, :max, :now, :now) "
        "ON CONFLICT (dedup_key) WHERE status IN ('todo', 'running') DO NOTHING RETURNING id"
    ),
    "cancel_key": (
        "UPDATE {t} SET status = 'cancelled', updated_at = :now WHERE dedup_key = :v AND status = 'todo'"
    ),
    "cancel_prefix": (
        "UPDATE {t} SET status = 'cancelled', updated_at = :now "
        "WHERE starts_with(dedup_key, :v) AND status = 'todo'"
    ),
    "pull": (
        "UPDATE {t} SET run_at = :now, updated_at = :now WHERE dedup_key = :k AND status = 'todo' "
        "RETURNING id, task"
    ),
    "pull_prefix": (
        "UPDATE {t} SET run_at = :now, updated_at = :now "
        "WHERE starts_with(dedup_key, :k) AND status = 'todo' RETURNING id, task"
    ),
    "dispatched": "UPDATE {t} SET dispatched_at = :now WHERE id = ANY(:ids)",
    "due": (
        "SELECT id, task, dispatched_at IS NOT NULL AS resend FROM {t} "
        "WHERE status = 'todo' AND run_at <= :now "
        "AND (dispatched_at IS NULL OR dispatched_at < :grace) ORDER BY run_at, created_at LIMIT :n"
    ),
    "recover": (
        "UPDATE {t} SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'todo' END, "
        "last_error = 'recovered: worker lost', updated_at = :now, dispatched_at = NULL "
        "WHERE status = 'running' AND updated_at < :cut"
    ),
    "lag": "SELECT min(run_at) FROM {t} WHERE status = 'todo' AND run_at <= :now",
    "head": "SELECT lock_key, created_at FROM {t} WHERE id = :id AND status = 'todo' AND run_at <= :now",
    "lock": "SELECT pg_advisory_xact_lock(hashtextextended(:k, 7))",
    "blocked": (
        "SELECT EXISTS (SELECT 1 FROM {t} o WHERE o.lock_key = :k AND o.id <> :id AND ("
        "(o.status = 'running' AND o.updated_at > :alive) OR (o.status = 'todo' AND o.run_at <= :now "
        "AND (o.created_at, o.id) < (CAST(:created AS timestamptz), CAST(:id AS uuid)))))"
    ),
    "take": (
        "UPDATE {t} SET status = 'running', attempts = attempts + 1, updated_at = :now "
        "WHERE id = :id AND status = 'todo' "
        "RETURNING id, task, args, dedup_key, lock_key, run_at, attempts, max_attempts"
    ),
    "finish": (
        "UPDATE {t} SET status = 'done', finished_at = :now, updated_at = :now, last_error = NULL "
        "WHERE id = :id"
    ),
    "next_on_lock": (
        "SELECT id, task FROM {t} WHERE lock_key = :k AND status = 'todo' AND run_at <= :now "
        "ORDER BY created_at, id LIMIT 1"
    ),
    "fail": (
        "UPDATE {t} SET status = :st, run_at = :at, last_error = :err, updated_at = :now, "
        "dispatched_at = NULL, finished_at = CASE WHEN :st = 'failed' THEN CAST(:now AS timestamptz) END "
        "WHERE id = :id"
    ),
}


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Job:
    id: uuid.UUID
    task: str
    args: dict[str, Any]
    dedup_key: str | None
    lock_key: str | None
    run_at: datetime
    attempts: int
    max_attempts: int

    @property
    def final_attempt(self) -> bool:
        return self.attempts >= self.max_attempts


@dataclass(frozen=True, slots=True)
class NewJob:
    """What `enqueue` inserts."""

    task: str
    args: Mapping[str, Any]
    dedup_key: str | None = None
    lock_key: str | None = None
    run_at: datetime | None = None
    max_attempts: int = 5


@dataclass(frozen=True, slots=True)
class Kick:
    """A due job for the worker pool; the task name lets the kicker pick the queue."""

    job_id: uuid.UUID
    task: str
    after: float = 0.0  # seconds to wait before it runs (never longer than the sweep)


class Kicker(Protocol):
    """Hands due jobs to the worker pool (Celery `send_task` in the app) and returns the ids it sent. A broker
    outage may raise: the rows stay `todo` and the next Beat sweep sends them again. `resend`: these were
    sent over a minute ago and not claimed; the kicker may skip those whose queue still holds messages."""

    async def kick(self, jobs: Sequence[Kick], *, resend: bool = False) -> Sequence[uuid.UUID]: ...


class RetryLater(Exception):
    """Raised by a handler for a transient failure: retried with back-off until `max_attempts`."""


Handler = Callable[[Job], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class JobSpec:
    """One task type. `retry_on=None` retries any exception; otherwise only those (others fail at once)."""

    handler: Handler
    max_attempts: int = 5
    backoff_seconds: int = 6
    retry_on: tuple[type[BaseException], ...] | None = None


def backoff(attempts: int, base_seconds: int, cap: timedelta = timedelta(hours=1)) -> timedelta:
    """Exponential back-off: base, 2 x base, 4 x base ... capped (procrastinate's `exponential_wait` kept)."""
    return min(timedelta(seconds=base_seconds * 2 ** max(attempts - 1, 0)), cap)


def _ident(schema: str) -> str:
    if schema not in _SCHEMAS:
        raise ValueError(f"unknown schema {schema!r}")
    return schema


class JobStore:
    def __init__(
        self,
        databases: Databases,
        *,
        db: LogicalDb = LogicalDb.AUTOMATION,
        schema: str = "automation",
        kicker: Kicker | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._db = databases
        self._logical = db
        table = f"{_ident(schema)}.scheduled_jobs"
        self._q: dict[str, TextClause] = {k: text(v.format(t=table)) for k, v in _SQL.items()}
        self.kicker = kicker
        self._now = clock

    # ------------------------------------------------------------ write
    async def enqueue(
        self,
        task: str,
        args: Mapping[str, Any],
        *,
        dedup_key: str | None = None,
        lock_key: str | None = None,
        run_at: datetime | None = None,
        max_attempts: int = 5,
    ) -> uuid.UUID | None:
        """Insert one job; None when a pending job with the same `dedup_key` exists (procrastinate's
        queueing lock). Due work is kicked at once so chat replies never wait for the 30-second sweep."""
        job = NewJob(task, args, dedup_key, lock_key, run_at, max_attempts)
        async with self._db.transaction(self._logical) as s:
            job_id = await self._insert(s, job)
        log.debug(
            "job.queued",
            new_task=task,
            new_job_id=str(job_id) if job_id else None,
            run_at=run_at.isoformat() if run_at else "now",
            already_pending=job_id is None,
        )
        await self._kick_soon(job_id, job)
        return job_id

    async def replace(
        self,
        task: str,
        args: Mapping[str, Any],
        *,
        dedup_key: str,
        run_at: datetime | None,
        lock_key: str | None = None,
        max_attempts: int = 5,
    ) -> uuid.UUID | None:
        """The newest wins: cancel the pending (not running) job with this key, then insert."""
        job = NewJob(task, args, dedup_key, lock_key, run_at, max_attempts)
        async with self._db.transaction(self._logical) as s:
            await s.execute(self._q["cancel_key"], {"v": dedup_key, "now": self._now()})
            job_id = await self._insert(s, job)
        await self._kick_soon(job_id, job)
        return job_id

    async def pull_forward(self, dedup_key: str | None = None, *, dedup_prefix: str | None = None) -> int:
        """Run the waiting job with this key (or key prefix) now (e.g. the approver pressed 2: escalate at
        once; the §16 ladder's key carries the step, so its waiting step is found by the prefix)."""
        if (dedup_key is None) == (dedup_prefix is None):
            raise ValueError("give exactly one of dedup_key / dedup_prefix")
        query = self._q["pull"] if dedup_key is not None else self._q["pull_prefix"]
        async with self._db.transaction(self._logical) as s:
            rows = (await s.execute(query, {"k": dedup_key or dedup_prefix, "now": self._now()})).all()
        await self._kick([Kick(r.id, r.task) for r in rows])
        return len(rows)

    async def cancel(self, *, dedup_key: str | None = None, dedup_prefix: str | None = None) -> int:
        """Cancel pending jobs by exact key or key prefix (§8.1 step 2: an opt-out cancels every queued
        follow-up, reminder and template for that buyer)."""
        if (dedup_key is None) == (dedup_prefix is None):
            raise ValueError("give exactly one of dedup_key / dedup_prefix")
        query, value = (
            (self._q["cancel_key"], dedup_key) if dedup_key else (self._q["cancel_prefix"], dedup_prefix)
        )
        async with self._db.transaction(self._logical) as s:
            result = await s.execute(query, {"v": value, "now": self._now()})
        return int(getattr(result, "rowcount", 0) or 0)

    async def _insert(self, s: Any, job: NewJob) -> uuid.UUID | None:
        now = self._now()
        params = {
            "id": new_id(),
            "task": job.task,
            "args": orjson.dumps(dict(job.args), default=str).decode(),
            "dk": job.dedup_key,
            "lk": job.lock_key,
            "at": job.run_at or now,
            "max": job.max_attempts,
            "now": now,
        }
        found: uuid.UUID | None = (await s.execute(self._q["insert"], params)).scalar_one_or_none()
        return found

    async def _kick_soon(self, job_id: uuid.UUID | None, job: NewJob) -> None:
        if job_id is not None and (kick := self._at(job_id, job.task, job.run_at)) is not None:
            await self._kick([kick])

    def _at(self, job_id: uuid.UUID, task: str, run_at: datetime | None) -> Kick | None:
        """Now, or in a few seconds; None: the sweep finds it in time. 30 Dec (live check): a buyer who wrote
        quickly had their answer held for 4 seconds (the limit per buyer), and it left with the next sweep,
        up to half a minute later."""
        wait = timedelta(0) if run_at is None else run_at - self._now()
        if wait > SWEEP:
            return None
        seconds = wait.total_seconds()
        return Kick(job_id, task, after=seconds + _JUST_AFTER if seconds > 0 else 0.0)

    async def _kick(self, jobs: Sequence[Kick], *, resend: bool = False) -> None:
        if not jobs or self.kicker is None:
            return
        try:
            sent = list(await self.kicker.kick(jobs, resend=resend))
        except Exception:  # broker down: the rows stay todo; the next sweep sends them
            log.warning("jobs.kick_failed", count=len(jobs), exc_info=True)
            return
        if sent:
            async with self._db.transaction(self._logical) as s:
                await s.execute(self._q["dispatched"], {"ids": sent, "now": self._now()})

    # ------------------------------------------------------------ dispatch (Beat)
    async def due(self, limit: int = 500) -> list[uuid.UUID]:
        """Todo jobs whose time has come and that were not kicked in the last minute, oldest first."""
        return [k.job_id for k, _ in await self._due(limit)]

    async def _due(self, limit: int) -> list[tuple[Kick, bool]]:
        now = self._now()
        async with self._db.transaction(self._logical) as s:
            rows = await s.execute(self._q["due"], {"now": now, "grace": now - DISPATCH_GRACE, "n": limit})
            return [(Kick(r.id, r.task), bool(r.resend)) for r in rows]

    async def dispatch_due(self, limit: int = 500) -> int:
        """Beat's 30-second sweep: recover stuck rows, then kick everything due."""
        await self.recover()
        due = await self._due(limit)
        await self._kick([k for k, again in due if not again])
        await self._kick([k for k, again in due if again], resend=True)
        return len(due)

    async def recover(self, stuck_after: timedelta = STUCK_AFTER) -> int:
        """A worker died mid-job (or acks_late redelivery lost the race): back to todo, attempt counted."""
        now = self._now()
        async with self._db.transaction(self._logical) as s:
            result = await s.execute(self._q["recover"], {"now": now, "cut": now - stuck_after})
        return int(getattr(result, "rowcount", 0) or 0)

    async def lag_seconds(self) -> float:
        """Age of the oldest due job (CloudWatch `Kairox/QueueLagSeconds`)."""
        now = self._now()
        async with self._db.transaction(self._logical) as s:
            oldest: datetime | None = await s.scalar(self._q["lag"], {"now": now})
        return max((now - oldest).total_seconds(), 0.0) if oldest else 0.0

    # ------------------------------------------------------------ run (worker)
    async def claim(self, job_id: uuid.UUID) -> Job | None:
        """Atomically take a due todo job. A job with a `lock_key` waits while another job on that key is
        running or an older one is still to do (per-thread delivery order, as procrastinate's `lock`)."""
        now = self._now()
        async with self._db.transaction(self._logical) as s:
            head = (await s.execute(self._q["head"], {"id": job_id, "now": now})).first()
            if head is None:
                return None
            if head.lock_key is not None:
                await s.execute(self._q["lock"], {"k": head.lock_key})
                blocked = await s.scalar(
                    self._q["blocked"],
                    {
                        "k": head.lock_key,
                        "id": job_id,
                        "now": now,
                        "alive": now - LOCK_HELD,
                        "created": head.created_at,
                    },
                )
                if blocked:
                    return None
            row = (await s.execute(self._q["take"], {"id": job_id, "now": now})).first()
        if row is None:
            return None
        return Job(
            id=row.id,
            task=row.task,
            args=dict(row.args),
            dedup_key=row.dedup_key,
            lock_key=row.lock_key,
            run_at=row.run_at,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
        )

    async def _next_on_lock(self, s: Any, job: Job) -> list[Kick]:
        """The next job on the same thread runs straight away."""
        if job.lock_key is None:
            return []
        row = (await s.execute(self._q["next_on_lock"], {"k": job.lock_key, "now": self._now()})).first()
        return [] if row is None else [Kick(row.id, row.task)]

    async def finish(self, job: Job) -> None:
        async with self._db.transaction(self._logical) as s:
            await s.execute(self._q["finish"], {"id": job.id, "now": self._now()})
            nxt = await self._next_on_lock(s, job)
        await self._kick(nxt)

    async def fail(self, job: Job, error: str, *, retry: bool, backoff_seconds: int = 6) -> str:
        """Retry later (back-off) while attempts remain; else `failed`. Returns the new status."""
        now = self._now()
        status = "todo" if retry and not job.final_attempt else "failed"
        run_at = now + backoff(job.attempts, backoff_seconds) if status == "todo" else job.run_at
        async with self._db.transaction(self._logical) as s:
            await s.execute(
                self._q["fail"], {"id": job.id, "st": status, "at": run_at, "err": error[:2000], "now": now}
            )
            nxt = await self._next_on_lock(s, job)  # 29 Dec: a failure frees the thread as well
        again = self._at(job.id, job.task, run_at) if status == "todo" else None
        await self._kick([*nxt, *([again] if again is not None else [])])
        return status


@dataclass
class JobRunner:
    """Runs one job id: claim -> handler -> finish / fail. One runner serves every package's task types."""

    store: JobStore
    specs: dict[str, JobSpec] = field(default_factory=dict)

    def register(self, task: str, spec: JobSpec) -> None:
        if task in self.specs:
            raise ValueError(f"task {task!r} registered twice")
        self.specs[task] = spec

    async def run(self, job_id: uuid.UUID) -> str:
        job = await self.store.claim(job_id)
        if job is None:
            log.debug("job.skipped", skipped_job_id=str(job_id))  # done, cancelled, not due, or taken
            return "skipped"
        # WP-G3: every line the handler writes carries the job, its task and the deal / message it is about
        with bound_ids(job_id=job.id, task=job.task, **ids_of(job.args)):
            return await self._run(job)

    async def _run(self, job: Job) -> str:
        spec = self.specs.get(job.task)
        if spec is None:
            log.error("jobs.unknown_task")
            return await self.store.fail(job, f"unknown task {job.task}", retry=False)
        job = replace(job, max_attempts=spec.max_attempts)  # the task type owns its retry policy
        started = time.perf_counter()
        log.debug("job.started", attempt=job.attempts, max_attempts=job.max_attempts)
        try:
            await spec.handler(job)
        except Exception as exc:
            retry = isinstance(exc, RetryLater) or spec.retry_on is None or isinstance(exc, spec.retry_on)
            # WP-G12: where it broke goes with the error (kx debug deal shows scheduled_jobs.last_error)
            at = raised_at(exc)
            why = explain(exc)  # 10 Dec: the cause and the fix go into scheduled_jobs.last_error too
            error = f"{type(exc).__name__}: {exc}" + (f" (at {at})" if at else "") + f" | fix: {why.fix}"
            status = await self.store.fail(job, error, retry=retry, backoff_seconds=spec.backoff_seconds)
            ms = round((time.perf_counter() - started) * 1000)
            fields = {"tries": job.attempts, "status": status, "error_type": type(exc).__name__, "ms": ms}
            if status == "failed":  # given up: the stack trace says where (also in scheduled_jobs.last_error)
                log.error("job.failed_final", **fields, error=str(exc)[:1000], exc_info=True)
            elif isinstance(exc, RetryLater):
                log.info("job.retry_later", **fields, error=str(exc)[:1000], cause=why.cause, fix=why.fix)
            else:
                # 9 Dec: the message and where it broke, so a retrying job is never a mystery
                log.warning("job.retry", **fields, error=str(exc)[:1000], exc_info=True)
            return status
        await self.store.finish(job)
        log.debug("job.done", ms=round((time.perf_counter() - started) * 1000))
        return "done"

"""WP20 (D25): the PostgreSQL schedule table behind Celery, and the TaskScheduler built on it.

Platform contest round 4 conditions checked here: long waits are rows (not ETAs); a job runs once even when
claimed twice (acks_late redelivery); jobs sharing a lock key run one at a time, oldest first; a row left
`running` by a dead worker is recovered; retries back off; cancel-by-key serves the §8.1 opt-out.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from kx.automation._shared.ladder import LadderTicket
from kx.automation.jobs import DELIVER, FOLLOWUP, LADDER, JobScheduler
from kx.core.db import Databases
from kx.core.event_payloads import DealNextActionSet, QuoteSubmitted, StaffContact
from kx.core.followups import FOLLOWUP_DAYS, reason_for_day
from kx.core.jobs import Job, JobRunner, JobSpec, JobStore, Kick, RetryLater, backoff
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
NOW = datetime(2026, 11, 3, 6, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class Kicks:
    """Records what was sent; `waiting` > 0 plays a broker whose queue still holds messages."""

    def __init__(self) -> None:
        self.ids: list[uuid.UUID] = []
        self.tasks: list[str] = []
        self.after: list[float] = []
        self.waiting = 0

    async def kick(self, jobs: Sequence[Kick], *, resend: bool = False) -> list[uuid.UUID]:
        if resend and self.waiting:
            return []
        self.ids.extend(j.job_id for j in jobs)
        self.tasks.extend(j.task for j in jobs)
        self.after.extend(j.after for j in jobs)
        return [j.job_id for j in jobs]


@pytest.fixture
async def store(databases: Databases) -> AsyncIterator[tuple[JobStore, Clock, Kicks]]:
    async with databases.transaction(LogicalDb.AUTOMATION) as s:
        await s.execute(text("DELETE FROM automation.scheduled_jobs"))
    clock, kicks = Clock(), Kicks()
    yield JobStore(databases, kicker=kicks, clock=clock), clock, kicks


async def rows(dbs: Databases, task: str | None = None) -> list[Any]:
    async with dbs.transaction(LogicalDb.AUTOMATION) as s:
        q = "SELECT task, args, status, dedup_key, lock_key, run_at, attempts FROM automation.scheduled_jobs"
        result = await s.execute(
            text(q + (" WHERE task = :t" if task else "") + " ORDER BY created_at, id"), {"t": task}
        )
        return list(result.all())


def test_backoff_is_exponential_and_capped() -> None:
    assert [backoff(n, 4).total_seconds() for n in (1, 2, 3)] == [4, 8, 16]
    assert backoff(30, 6) == timedelta(hours=1)


async def test_enqueue_dedupes_and_kicks_only_due_work(
    store: tuple[JobStore, Clock, Kicks], databases: Databases
) -> None:
    js, clock, kicks = store
    first = await js.enqueue("t.a", {"x": 1}, dedup_key="k1")
    assert first is not None and kicks.ids == [first]  # due now: kicked at once (no 30 s wait for chat)
    assert await js.enqueue("t.a", {"x": 2}, dedup_key="k1") is None  # pending: de-duplicated
    later = await js.enqueue("t.a", {}, dedup_key="k2", run_at=NOW + timedelta(days=2))
    assert later is not None and later not in kicks.ids  # a long wait is a row, never a Celery ETA
    assert await js.due() == []  # k1 was kicked a moment ago; k2 is not due
    clock.now = NOW + timedelta(days=2, seconds=1)
    assert set(await js.due()) == {first, later}  # k1 never claimed -> kicked again after the grace


async def test_a_wait_of_a_few_seconds_is_never_left_to_the_sweep(
    store: tuple[JobStore, Clock, Kicks],
) -> None:
    """30 Dec (live check): a reply held for 4 seconds by the limit per buyer left with the next sweep, up to half a
    minute later. It is handed over at once with its delay, and so is the first retry of a failed job."""
    js, clock, kicks = store
    held = await js.enqueue("t.held", {}, run_at=NOW + timedelta(seconds=4))
    assert held is not None and kicks.ids == [held]
    assert 4 < kicks.after[0] < 5  # just after its time: a job started too early is not claimed
    clock.now = NOW + timedelta(seconds=5)
    assert await js.due() == []  # on its way: the sweep does not send it a second time
    job = await js.claim(held)
    assert job is not None

    assert await js.fail(job, "vendor hiccup", retry=True, backoff_seconds=6) == "todo"
    assert kicks.ids[-1] == held and 6 < kicks.after[-1] < 7
    clock.now += timedelta(minutes=2)
    assert await js.due() == [held]  # the message was lost with the broker: the row is still there


async def test_two_claims_run_a_job_once(store: tuple[JobStore, Clock, Kicks]) -> None:
    js, _, _ = store
    runs: list[uuid.UUID] = []

    async def handler(job: Job) -> None:
        runs.append(job.id)

    runner = JobRunner(js)
    runner.register("t.once", JobSpec(handler))
    job_id = await js.enqueue("t.once", {})
    assert job_id is not None
    assert await runner.run(job_id) == "done"
    assert await runner.run(job_id) == "skipped"  # acks_late redelivery: a no-op
    assert runs == [job_id]


async def test_lock_key_runs_one_at_a_time_oldest_first(
    store: tuple[JobStore, Clock, Kicks], databases: Databases
) -> None:
    js, clock, kicks = store
    a = await js.enqueue("t.d", {"n": 1}, lock_key="thread:t1")
    clock.now = NOW + timedelta(seconds=1)
    b = await js.enqueue("t.d", {"n": 2}, lock_key="thread:t1")
    assert a is not None and b is not None
    assert await js.claim(b) is None  # an older job on the same thread is still to do
    job_a = await js.claim(a)
    assert job_a is not None and await js.claim(b) is None  # and now it is running
    kicks.ids.clear()
    await js.finish(job_a)
    assert kicks.ids == [b]  # the next on the thread is kicked straight away
    assert await js.claim(b) is not None


async def test_a_dead_worker_does_not_hold_the_lock_for_long(
    store: tuple[JobStore, Clock, Kicks],
) -> None:
    """29 Dec: the turns of one chat share a lock. A worker stopped in the middle of one leaves it "running"
    for a quarter of an hour; the buyer's next message waits five minutes at most."""
    js, clock, _ = store
    lock = f"thread:{uuid.uuid4()}"
    a = await js.enqueue("t.dead", {"n": 1}, lock_key=lock)
    b = await js.enqueue("t.dead", {"n": 2}, lock_key=lock)
    assert a is not None and b is not None and await js.claim(a) is not None
    clock.now += timedelta(minutes=4)
    assert await js.claim(b) is None
    clock.now += timedelta(minutes=2)
    assert await js.claim(b) is not None


async def test_retry_backs_off_then_fails(store: tuple[JobStore, Clock, Kicks], databases: Databases) -> None:
    js, clock, _ = store

    async def flaky(job: Job) -> None:
        raise RetryLater("provider 503")

    async def broken(job: Job) -> None:
        raise ValueError("bad payload")

    runner = JobRunner(js)
    runner.register("t.flaky", JobSpec(flaky, max_attempts=2, backoff_seconds=10))
    runner.register("t.strict", JobSpec(broken, retry_on=(RetryLater,)))
    job_id = await js.enqueue("t.flaky", {})
    assert job_id is not None and await runner.run(job_id) == "todo"
    [(_, _, status, _, _, run_at, attempts)] = await rows(databases, "t.flaky")
    assert (status, attempts, run_at) == ("todo", 1, NOW + timedelta(seconds=10))
    clock.now = run_at
    assert await runner.run(job_id) == "failed"  # attempts exhausted
    strict = await js.enqueue("t.strict", {})
    assert strict is not None and await runner.run(strict) == "failed"  # not a retryable error: no retry


async def test_dead_worker_row_is_recovered(
    store: tuple[JobStore, Clock, Kicks], databases: Databases
) -> None:
    js, clock, _ = store
    job_id = await js.enqueue("t.r", {})
    assert job_id is not None and await js.claim(job_id) is not None  # running... and the worker dies
    clock.now = NOW + timedelta(minutes=16)
    assert await js.recover() == 1
    assert (await rows(databases, "t.r"))[0].status == "todo"
    assert await js.lag_seconds() == pytest.approx(16 * 60)


async def test_scheduler_delivery_dedupes_and_orders_per_thread(
    store: tuple[JobStore, Clock, Kicks], databases: Databases
) -> None:
    js, _, _ = store
    scheduler = JobScheduler(js)
    message = uuid.uuid4()
    await scheduler.enqueue_delivery(message, lock="thread:t1", at=None, template_params=("Q-1",))
    await scheduler.enqueue_delivery(message, lock="thread:t1", at=None)  # requeue sweep: no duplicate
    await scheduler.enqueue_delivery(uuid.uuid4(), lock="thread:t1", at=None)
    jobs = await rows(databases, DELIVER)
    assert len(jobs) == 2 and {j.lock_key for j in jobs} == {"thread:t1"}
    assert jobs[0].args == {"message_id": str(message), "template_params": ["Q-1"]}


async def test_every_followup_day_stays_scheduled_and_opt_out_cancels_all(
    store: tuple[JobStore, Clock, Kicks], databases: Databases
) -> None:
    """#97 (1 Dec live defect): one shared key let day 5 cancel day 2, so only one follow-up was ever sent.
    Now each day has its own key; the same day of a re-sent quote replaces the old one."""
    js, _, _ = store
    scheduler = JobScheduler(js)
    deal, other = uuid.uuid4(), uuid.uuid4()

    def action(d: uuid.UUID, days: int) -> DealNextActionSet:
        return DealNextActionSet(
            deal_ref=d,
            contact_ref=uuid.uuid4(),
            due_at=NOW + timedelta(days=days),
            reason=reason_for_day(days),
            buyer_timezone="Asia/Dubai",
        )

    for days in FOLLOWUP_DAYS:
        await scheduler.schedule_followup(action(deal, days), NOW + timedelta(days=days))
    await scheduler.schedule_followup(action(deal, 2), NOW + timedelta(days=3))  # a re-sent quote's day 2
    await scheduler.schedule_followup(action(other, 2), NOW + timedelta(days=2))
    # a job written before 1 Dec under the old single key is still cancelled with the deal
    await js.enqueue(FOLLOWUP, {"action": {}}, dedup_key=f"followup:{deal}", run_at=NOW)
    pending = [j for j in await rows(databases, FOLLOWUP) if j.status == "todo" and str(deal) in j.dedup_key]
    assert sorted(j.args["action"]["reason"] for j in pending if j.args["action"]) == sorted(
        reason_for_day(d) for d in FOLLOWUP_DAYS
    )
    asked = action(deal, 2).model_copy(update={"reason": "custom"})  # #378: the buyer's own reminder
    await scheduler.schedule_followup(asked, NOW + timedelta(days=6))
    assert await scheduler.cancel_reminder(deal) == 1  # they moved it: our own days stay
    assert await scheduler.cancel_followups(deal) == 6  # §8.1 step 2: all five + the old-key job
    left = [j for j in await rows(databases, FOLLOWUP) if j.status == "todo"]
    assert [j.dedup_key for j in left] == [f"followup:{other}:followup_d2"]  # another deal untouched


async def test_press_2_pulls_the_waiting_step_forward(
    store: tuple[JobStore, Clock, Kicks], databases: Databases
) -> None:
    js, _, kicks = store
    scheduler = JobScheduler(js)
    staff = StaffContact(user_ref=uuid.uuid4(), name="Sara", phone="+971501111111", email=None)
    sub = QuoteSubmitted(
        approval_ref=uuid.uuid4(),
        quote_ref=uuid.uuid4(),
        quote_version_ref=uuid.uuid4(),
        deal_ref=uuid.uuid4(),
        kind="commercial",
        required_role="sales",
        approver=staff,
        escalate_to=staff,
        due_at=NOW,
        quote_number="Q-1",
        total_display="AED 1",
    )
    await scheduler.schedule_ladder_step(LadderTicket.for_approval(sub), 3, NOW + timedelta(minutes=60))
    kicks.ids.clear()
    await scheduler.pull_ladder_forward(sub.approval_ref)
    [job] = await rows(databases, LADDER)
    assert job.args["step"] == 3 and job.run_at == NOW and len(kicks.ids) == 1
    await scheduler.pull_ladder_forward(uuid.uuid4())  # nothing waiting: nothing kicked
    assert len(kicks.ids) == 1


async def test_the_sweep_does_not_resend_jobs_still_waiting_in_the_queue(
    store: tuple[JobStore, Clock, Kicks],
) -> None:
    """D-7 (live test 18 Nov): under a backlog every unclaimed job was resent on each 30-second sweep (1,098
    broker messages for about 370 jobs). A resend now happens only when the queue is empty (message lost)."""
    js, clock, kicks = store
    first = await js.enqueue("t.a", {})
    assert first is not None and kicks.tasks == ["t.a"]  # the task name travels with the kick (queue choice)
    clock.now = NOW + timedelta(minutes=2)
    kicks.ids.clear()
    kicks.waiting = 5  # the broker still holds messages: the job is waiting, not lost
    assert await js.dispatch_due() == 1 and kicks.ids == []
    kicks.waiting = 0  # the queue is empty yet the job was never claimed: the message was lost
    assert await js.dispatch_due() == 1 and kicks.ids == [first]
    fresh = await js.enqueue("t.b", {}, run_at=clock.now)  # never kicked: sent at once, backlog or not
    assert fresh is not None and kicks.ids[-1] == fresh

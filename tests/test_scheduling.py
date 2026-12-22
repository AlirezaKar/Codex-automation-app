import time
from datetime import datetime, timezone

from sqlalchemy import select

from core.schedule_manager import preview
from core.task_queue import Definition, make_task
from core.usage_monitor import Snapshot, Window
from database.models import (
    Delivery, Execution, Notification, Occurrence, Project, ResetCycle, ResetEvent,
    ResetRule, Schedule, Setting, Task,
)
from database.repositories import rows


def task_definition(runtime):
    with runtime.db.transaction(write=True) as db:
        db.add(Project(id="test", name="Test", path="test", base_branch="main"))
    return Definition(project_id="test", name="Implement", prompt="Test a feature").columns()


def snapshot(used, reset, *, weekly=20, timestamp=None):
    now = timestamp or time.time()
    return Snapshot(now, True, "account", (
        Window("codex/primary", 300, used, reset, False),
        Window("codex/secondary", 10080, weekly, None, False),
    ))


def observe(runtime, data):
    runtime.monitor.persist(data)
    runtime.monitor.current = data


def test_confirmed_reset_is_delivered_independently_and_claimed_once(runtime):
    fields = task_definition(runtime)
    now = int(time.time())
    with runtime.db.transaction(write=True) as db:
        db.add_all([
            Setting(key="runtime", value={"ntfy_enabled": True, "ntfy_topic": "private",
                                          "telegram_enabled": True, "telegram_chat_id": "1234"}),
            ResetRule(**fields, repeat=True),
        ])
    observe(runtime, snapshot(1, now - 1, timestamp=now - 70))
    assert runtime.scheduler.dispatch() is None
    data = snapshot(0, now + 14000, weekly=100)
    observe(runtime, data)
    assert runtime.scheduler.dispatch() is None
    observe(runtime, data)
    with runtime.db.transaction() as db:
        assert len(rows(db, ResetEvent)) == 1
        assert {d.provider for d in rows(db, Delivery)} == {"ntfy", "telegram"}
        assert "blocked" in rows(db, Notification)[0].message
    observe(runtime, snapshot(0, now + 14000))
    identifier = runtime.scheduler.dispatch()
    assert identifier
    assert runtime.scheduler.dispatch() is None
    runtime.executor.update(identifier, status="FAILED")
    with runtime.db.transaction() as db:
        assert rows(db, ResetCycle)[0].execution_id == identifier
    assert runtime.scheduler.dispatch() is None


def test_initial_full_is_eligible_without_notification(runtime):
    fields = task_definition(runtime)
    with runtime.db.transaction(write=True) as db:
        db.add(ResetRule(**fields))
    observe(runtime, snapshot(0, int(time.time()) + 6000))
    assert runtime.scheduler.dispatch()
    with runtime.db.transaction() as db:
        assert rows(db, ResetEvent) == []
        assert rows(db, ResetRule)[0].consumed_at


def test_manual_priority_and_scheduled_grace(runtime):
    fields = task_definition(runtime)
    now = int(time.time())
    observe(runtime, snapshot(60, now + 1000))
    with runtime.db.transaction(write=True) as db:
        for index, seconds in enumerate((5, 600)):
            due = now - seconds
            db.add(Schedule(**{**fields, "name": f"Schedule {index}"},
                            recurrence="once", expression=datetime.fromtimestamp(due, timezone.utc).replace(
                                tzinfo=None).isoformat(), timezone="UTC", next_due_at=due, grace_seconds=300))
        manual = make_task(db, runtime.config, fields, "draft")
        runtime.scheduler.request_manual(db, manual)
    first = runtime.scheduler.dispatch()
    with runtime.db.transaction() as db:
        assert db.get(Execution, first).task_id == manual.id
        assert {row.status for row in rows(db, Occurrence)} == {"SKIPPED", "QUEUED"}
    runtime.executor.update(first, status="COMPLETED")
    second = runtime.scheduler.dispatch()
    assert second
    runtime.executor.update(second, status="FAILED")
    assert runtime.scheduler.dispatch() is None
    with runtime.db.transaction() as db:
        assert len(rows(db, Occurrence)) == 2


def test_pause_allows_manual_and_queued_manual_requires_new_action(runtime):
    fields = task_definition(runtime)
    now = int(time.time())
    observe(runtime, snapshot(0, now + 1000))
    with runtime.db.transaction(write=True) as db:
        db.add(Setting(key="runtime", value={"automation_enabled": False}))
        db.add(ResetRule(**fields))
    assert runtime.scheduler.dispatch() is None
    with runtime.db.transaction(write=True) as db:
        first = make_task(db, runtime.config, fields, "draft")
        runtime.scheduler.request_manual(db, first)
    identifier = runtime.scheduler.dispatch()
    with runtime.db.transaction(write=True) as db:
        second = make_task(db, runtime.config, fields, "draft")
        runtime.scheduler.request_manual(db, second, queue_if_busy=True)
    runtime.executor.update(identifier, status="COMPLETED")
    observe(runtime, snapshot(100, now + 1000))
    assert runtime.scheduler.dispatch() is None
    observe(runtime, snapshot(55, now + 1000))
    assert runtime.scheduler.dispatch() is None
    with runtime.db.transaction() as db:
        assert db.get(Task, second.id).status == "PENDING"
        assert not db.scalar(select(ResetCycle)).claimed_at


def test_dst_skips_missing_time_and_deduplicates_fold():
    start = datetime(2026, 3, 7, 18, tzinfo=timezone.utc).timestamp()
    spring = preview("daily", "02:30", "America/New_York", start, count=2)
    assert datetime.fromtimestamp(spring[0], timezone.utc).isoformat() == "2026-03-09T06:30:00+00:00"
    start = datetime(2026, 10, 31, 18, tzinfo=timezone.utc).timestamp()
    fall = preview("daily", "01:30", "America/New_York", start, count=2)
    assert [datetime.fromtimestamp(value, timezone.utc).isoformat() for value in fall] == [
        "2026-11-01T05:30:00+00:00", "2026-11-02T06:30:00+00:00",
    ]


def test_standard_cron_weekday_numbers():
    start = datetime(2026, 12, 25, 12, tzinfo=timezone.utc).timestamp()
    (first,) = preview("cron", "0 9 * * 1-5", "UTC", start, count=1)
    assert datetime.fromtimestamp(first, timezone.utc).weekday() == 0

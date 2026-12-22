import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from core.schedule_manager import next_due
from core.task_queue import active_job, definition_columns, make_task
from database.models import Execution, Occurrence, Project, ResetCycle, ResetRule, Schedule, Task, utcnow
from database.repositories import record, settings

log = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, config, db, monitor, executor, wake):
        self.config, self.db, self.monitor, self.executor = config, db, monitor, executor
        self.wake = wake
        self.job = None
        self.clock = AsyncIOScheduler(timezone="UTC")

    def occurrences(self, db, now):
        for schedule in db.scalars(select(Schedule).where(
            Schedule.archived.is_(False), Schedule.next_due_at <= now)):
            for _ in range(100):
                due = schedule.next_due_at
                if due is None or due > now:
                    break
                due_next = next_due(schedule.recurrence, schedule.expression, schedule.timezone, due)
                schedule.next_due_at = due_next
                columns = definition_columns(schedule)
                deadline = due + schedule.grace_seconds
                reason = "Exceeded missed-run grace" if deadline < now else (
                    "Superseded by a later occurrence" if due_next and due_next <= now else None)
                project = db.get(Project, schedule.project_id)
                if not project.enabled:
                    reason = "Project is disabled"
                elif not schedule.enabled and deadline < now:
                    reason = "Schedule paused beyond grace"
                task = make_task(db, self.config, columns, "scheduled",
                                 "CANCELLED" if reason else "QUEUED", allow_disabled=True)
                task.reason = reason
                db.add(Occurrence(schedule_id=schedule.id, scheduled_at_utc=due, deadline=deadline,
                                  task_id=task.id, status="SKIPPED" if reason else "QUEUED", skip_reason=reason))

        expired = db.scalars(select(Occurrence).where(
            Occurrence.status == "QUEUED", Occurrence.deadline < now))
        for occurrence in expired:
            task = db.get(Task, occurrence.task_id)
            project = db.get(Project, task.project_id)
            schedule = db.get(Schedule, occurrence.schedule_id)
            if not project.enabled or not schedule.enabled:
                reason = "Project or schedule paused"
            elif not settings(db, self.config).automation_enabled:
                reason = "Automation paused beyond grace"
            elif not self.monitor.current.eligible(self.monitor.max_age):
                reason = "Quota or sign-in unavailable beyond grace"
            else:
                reason = "No execution slot within grace"
            occurrence.status = "SKIPPED"
            occurrence.skip_reason = reason
            task.status = "CANCELLED"
            task.reason = reason

    def _manual(self, db, eligible):
        for task in db.scalars(select(Task).where(Task.execution_mode == "manual", Task.status == "QUEUED")
                               .order_by(Task.priority.desc(), Task.id)):
            project = db.get(Project, task.project_id)
            if not project.enabled or not eligible:
                task.status = "INTERRUPTED" if task.resume_execution_id else "PENDING"
                task.reason = "Project disabled" if not project.enabled else "ChatGPT quota unavailable. Use Run now to try again."
                task.resume_execution_id = None
                continue
            return task, project
        return None, None

    def _automatic(self, db, snapshot):
        occurrence = db.scalar(select(Occurrence).join(Task, Occurrence.task_id == Task.id)
                               .join(Schedule, Occurrence.schedule_id == Schedule.id)
                               .join(Project, Project.id == Task.project_id).where(
                                   Occurrence.status == "QUEUED", Task.status == "QUEUED",
                                   Schedule.enabled.is_(True), Project.enabled.is_(True),
                               ).order_by(Task.priority.desc(), Occurrence.scheduled_at_utc, Task.id).limit(1))
        scheduled = db.get(Task, occurrence.task_id) if occurrence else None
        cycle = rule = None
        if snapshot.short.used == 0 and snapshot.cycle:
            cycle = db.scalar(select(ResetCycle).filter_by(**snapshot.cycle, claimed_at=None))
            if cycle:
                rule = db.scalar(select(ResetRule).join(Project).where(
                    Project.enabled.is_(True), ResetRule.enabled.is_(True),
                    ResetRule.consumed_at.is_(None),
                ).order_by(ResetRule.priority.desc(), ResetRule.id).limit(1))
        if rule and (scheduled is None or (-rule.priority, rule.created_at) <
                     (-scheduled.priority, occurrence.scheduled_at_utc)):
            return make_task(db, self.config, definition_columns(rule), "on_reset", "QUEUED"), cycle, rule, None
        return scheduled, None, None, occurrence

    def dispatch(self):
        now = utcnow()
        snapshot = self.monitor.current
        eligible = snapshot.eligible(self.monitor.max_age)
        with self.db.transaction(write=True) as db:
            self.occurrences(db, now)
            if active_job(db):
                return None
            task, project = self._manual(db, eligible)
            cycle = rule = occurrence = None
            if task is None and eligible and settings(db, self.config).automation_enabled:
                task, cycle, rule, occurrence = self._automatic(db, snapshot)
                if task:
                    project = db.get(Project, task.project_id)
            if task is None:
                return None
            payload = {"name": task.name, "project": record(project), "steps": task.steps,
                       "options": task.options, "account_scope": snapshot.account_scope}
            original = db.get(Execution, task.resume_execution_id) if task.resume_execution_id else None
            if original and original.snapshot["account_scope"] != snapshot.account_scope:
                task.status = "INTERRUPTED"
                task.resume_execution_id = None
                task.reason = "Sign into the original ChatGPT account to resume this session"
                return None
            state = {}
            if original:
                payload = dict(original.snapshot)
                state = {key: getattr(original, key) for key in ("worktree", "branch", "base_commit", "step", "session_id")}
            job = Execution(task_id=task.id, status="RUNNING", snapshot=payload, **state)
            task.status = "RUNNING"
            task.reason = None
            task.resume_execution_id = None
            db.add(job)
            db.flush()
            if occurrence:
                occurrence.status = "RUNNING"
            if cycle:
                cycle.claimed_at = now
                cycle.execution_id = job.id
                if not rule.repeat:
                    rule.consumed_at = now
                    rule.enabled = False
            return job.id

    async def tick(self):
        self.wake.set()

    async def run(self):
        self.clock.add_job(self.tick, "interval", seconds=1, coalesce=True)
        self.clock.start()
        self.wake.set()
        try:
            while True:
                await self.wake.wait()
                self.wake.clear()
                try:
                    if self.job and self.job.done():
                        self.job.result()
                        self.job = None
                    if identifier := self.dispatch():
                        self.job = asyncio.create_task(self.executor.execute(identifier))
                except Exception:
                    if self.job and self.job.done():
                        self.job = None
                    log.exception("Scheduler tick failed")
        finally:
            self.clock.shutdown(wait=False)
            if self.job:
                self.job.cancel()
                await asyncio.gather(self.job, return_exceptions=True)

    def request_manual(self, db, task, *, queue_if_busy=False, resume=None):
        project = db.get(Project, task.project_id)
        if not project.enabled:
            raise ValueError("This project is disabled")
        busy = active_job(db) or db.scalar(select(Task.id).where(
            Task.execution_mode == "manual", Task.status == "QUEUED",
        ).limit(1))
        if busy and not queue_if_busy:
            raise ValueError("A task is running or already submitted. Select queueing to wait")
        if not busy and not self.monitor.current.eligible(self.monitor.max_age):
            raise ValueError("Current ChatGPT usage is unavailable or exhausted. Refresh usage and try again")
        task.status = "QUEUED"
        task.reason = None
        task.execution_mode = "manual"
        task.resume_execution_id = resume

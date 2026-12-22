from datetime import datetime, timezone

from sqlalchemy import ForeignKey, Index, JSON, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> float:
    return datetime.now(timezone.utc).timestamp()


class Base(DeclarativeBase):
    pass


class Record:
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[float] = mapped_column(default=utcnow)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    path: Mapped[str] = mapped_column(unique=True)
    base_branch: Mapped[str]
    enabled: Mapped[bool] = mapped_column(default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)


class PromptTemplate(Record, Base):
    __tablename__ = "prompt_templates"

    name: Mapped[str]
    content: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(default="")


class Workflow(Record, Base):
    __tablename__ = "workflows"

    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str]
    configuration: Mapped[dict] = mapped_column(JSON, default=dict)


class WorkflowStep(Record, Base):
    __tablename__ = "workflow_steps"
    __table_args__ = (UniqueConstraint("workflow_id", "position"),)

    workflow_id: Mapped[int] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    position: Mapped[int]
    name: Mapped[str]
    prompt: Mapped[str] = mapped_column(Text)


class TaskDefinition:
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    workflow_id: Mapped[int | None] = mapped_column(ForeignKey("workflows.id"))
    name: Mapped[str]
    prompt: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[int] = mapped_column(default=1)
    options: Mapped[dict] = mapped_column(JSON, default=dict)


class Task(TaskDefinition, Record, Base):
    __tablename__ = "tasks"

    execution_mode: Mapped[str]
    status: Mapped[str] = mapped_column(default="PENDING", index=True)
    reason: Mapped[str | None]
    steps: Mapped[list] = mapped_column(JSON, default=list)
    resume_execution_id: Mapped[int | None]


class Schedule(TaskDefinition, Record, Base):
    __tablename__ = "schedules"

    recurrence: Mapped[str]
    expression: Mapped[str]
    timezone: Mapped[str]
    next_due_at: Mapped[float | None] = mapped_column(index=True)
    grace_seconds: Mapped[int]
    enabled: Mapped[bool] = mapped_column(default=True)
    archived: Mapped[bool] = mapped_column(default=False)


class Occurrence(Record, Base):
    __tablename__ = "schedule_occurrences"
    __table_args__ = (UniqueConstraint("schedule_id", "scheduled_at_utc"),)

    schedule_id: Mapped[int] = mapped_column(ForeignKey("schedules.id"))
    scheduled_at_utc: Mapped[float]
    deadline: Mapped[float]
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    status: Mapped[str]
    skip_reason: Mapped[str | None]


class ResetRule(TaskDefinition, Record, Base):
    __tablename__ = "reset_rules"

    repeat: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
    consumed_at: Mapped[float | None]


class Execution(Record, Base):
    __tablename__ = "executions"
    __table_args__ = (Index("one_active_execution", text("1"), unique=True,
                            sqlite_where=text("status IN ('RUNNING','VALIDATING','COMMITTING')")),)

    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    status: Mapped[str]
    snapshot: Mapped[dict] = mapped_column(JSON)
    end_time: Mapped[float | None]
    session_id: Mapped[str | None]
    worktree: Mapped[str | None]
    branch: Mapped[str | None]
    base_commit: Mapped[str | None]
    precommit_head: Mapped[str | None]
    commit_hash: Mapped[str | None]
    step: Mapped[int] = mapped_column(default=0)
    exit_code: Mapped[int | None]
    error: Mapped[str | None]


class ExecutionEvent(Record, Base):
    __tablename__ = "execution_events"

    execution_id: Mapped[int] = mapped_column(ForeignKey("executions.id"), index=True)
    event_type: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSON)


class GitCommit(Record, Base):
    __tablename__ = "git_commits"

    execution_id: Mapped[int] = mapped_column(ForeignKey("executions.id"), unique=True)
    commit_hash: Mapped[str]
    branch: Mapped[str]
    message: Mapped[str] = mapped_column(Text)


class UsageSnapshot(Record, Base):
    __tablename__ = "usage_snapshots"

    account_scope: Mapped[str | None] = mapped_column(index=True)
    authenticated: Mapped[bool]
    valid: Mapped[bool]
    raw_response: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None]


class UsageWindow(Record, Base):
    __tablename__ = "usage_windows"

    snapshot_id: Mapped[int] = mapped_column(ForeignKey("usage_snapshots.id", ondelete="CASCADE"), index=True)
    limit_id: Mapped[str]
    duration_minutes: Mapped[int]
    used_percent: Mapped[float]
    resets_at: Mapped[float | None]


class ResetCycle(Record, Base):
    __tablename__ = "reset_cycles"
    __table_args__ = (UniqueConstraint("account_scope", "window_id", "cycle_key"),)

    account_scope: Mapped[str]
    window_id: Mapped[str]
    cycle_key: Mapped[str]
    claimed_at: Mapped[float | None]
    execution_id: Mapped[int | None] = mapped_column(ForeignKey("executions.id"))


class ResetEvent(Record, Base):
    __tablename__ = "reset_events"
    __table_args__ = (UniqueConstraint("account_scope", "window_id", "cycle_key"),)

    account_scope: Mapped[str]
    window_id: Mapped[str]
    cycle_key: Mapped[str]
    snapshot_id: Mapped[int | None] = mapped_column(ForeignKey("usage_snapshots.id", ondelete="SET NULL"))
    detected_late: Mapped[bool]


class Notification(Record, Base):
    __tablename__ = "notifications"

    reset_event_id: Mapped[int | None] = mapped_column(ForeignKey("reset_events.id"), unique=True)
    event_type: Mapped[str]
    message: Mapped[str] = mapped_column(Text)
    read_at: Mapped[float | None]


class Delivery(Record, Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (UniqueConstraint("event_id", "provider", "destination"),)

    event_id: Mapped[int] = mapped_column(ForeignKey("notifications.id"), index=True)
    provider: Mapped[str]
    destination: Mapped[str]
    status: Mapped[str] = mapped_column(default="PENDING")
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[float] = mapped_column(default=utcnow)
    last_error: Mapped[str | None]


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[float] = mapped_column(default=utcnow, onupdate=utcnow)

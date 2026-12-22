from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from database.models import Execution, Project, Task, Workflow, WorkflowStep
from database.repositories import settings

ACTIVE = ("RUNNING", "VALIDATING", "COMMITTING")
PRIORITIES = {"low": 0, "normal": 1, "high": 2, "critical": 3}


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9._/-]{1,128}$")
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"] | None = None
    timeout_minutes: int | None = Field(default=None, ge=1, le=1440)
    auto_commit: bool | None = None
    auto_push: Literal[False] = False
    auto_resume: Literal[False] = False
    use_worktree: Literal[True] = True
    run_validation: bool = True


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str
    workflow_id: int | None = None
    name: str = Field(min_length=1, max_length=160)
    prompt: str = Field(default="", max_length=150000)
    priority: Literal["low", "normal", "high", "critical"] = "normal"
    options: Options = Field(default_factory=Options)

    @model_validator(mode="after")
    def prompt_or_workflow(self):
        if not self.workflow_id and not self.prompt.strip():
            raise ValueError("Enter a prompt or select a workflow")
        return self

    def columns(self):
        return {**self.model_dump(include=set(Definition.model_fields)), "priority": PRIORITIES[self.priority]}


class TaskInput(Definition):
    execution_mode: Literal["draft", "manual", "on_reset"] = "draft"
    queue_if_busy: bool = False


class ScheduleInput(Definition):
    recurrence: Literal["once", "daily", "weekly", "cron"]
    expression: str = Field(min_length=1, max_length=128)
    timezone: str
    grace_seconds: int | None = Field(default=None, ge=1, le=3600)
    enabled: bool = True


class RuleInput(Definition):
    repeat: bool = False
    enabled: bool = True


def check_definition(db, columns, *, allow_disabled=False):
    project = db.get(Project, columns["project_id"])
    if not project or (not project.enabled and not allow_disabled):
        raise ValueError("Select an enabled project")
    if columns["workflow_id"]:
        workflow = db.get(Workflow, columns["workflow_id"])
        if not workflow or workflow.project_id != project.id:
            raise ValueError("Select a workflow that belongs to the project")
    return project


def make_task(db, config, columns, mode, state="PENDING", *, allow_disabled=False):
    project = check_definition(db, columns, allow_disabled=allow_disabled)
    options = dict(columns["options"])
    runtime = settings(db, config)
    for key in ("timeout_minutes", "auto_commit"):
        if options.get(key) is None:
            options[key] = project.config.get(key, getattr(runtime, key))
    for key in ("model", "reasoning_effort"):
        if options.get(key) is None:
            options[key] = project.config.get(key)
    options["commands"] = project.config.get("commands", []) if options.get("run_validation", True) else []
    steps = []
    if workflow := columns["workflow_id"]:
        definition = db.get(Workflow, workflow)
        if definition.configuration.get("commands") and options.get("run_validation", True):
            options["commands"] = definition.configuration["commands"]
        steps = [{"name": s.name, "prompt": s.prompt} for s in db.scalars(select(WorkflowStep).where(
            WorkflowStep.workflow_id == workflow).order_by(WorkflowStep.position))]
    if not steps:
        steps = [{"name": columns["name"], "prompt": columns["prompt"]}]
    elif columns["prompt"].strip():
        steps = [{**step, "prompt": columns["prompt"] + "\n\n" + step["prompt"]} for step in steps]
    task = Task(**{**columns, "options": options}, execution_mode=mode, status=state, steps=steps)
    db.add(task)
    db.flush()
    return task


def definition_columns(row):
    return {name: getattr(row, name) for name in
            ("project_id", "workflow_id", "name", "prompt", "priority", "options")}


def active_job(db):
    return db.scalar(select(Execution).where(Execution.status.in_(ACTIVE)).limit(1))

from dataclasses import asdict
import asyncio
import json

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from core.config_manager import Settings
from core.notifications import validate_destinations
from core.project_manager import ProjectInput
from core.schedule_manager import preview
from core.task_queue import (
    ACTIVE, PRIORITIES, Definition, Options, RuleInput, ScheduleInput, TaskInput, active_job,
    check_definition, definition_columns, make_task,
)
from database.models import (
    Delivery, Execution, ExecutionEvent, Notification, Occurrence, Project, PromptTemplate,
    ResetEvent, ResetRule, Schedule, Setting, Task, UsageSnapshot, Workflow, WorkflowStep, utcnow,
)
from database.repositories import record, rows, settings

router = APIRouter(prefix="/api/v1")


def runtime(request: Request):
    return request.app.state.runtime


def find(db, table, identifier):
    if (item := db.get(table, identifier)) is None or getattr(item, "archived", False):
        raise HTTPException(404, "Record not found")
    return item


class RunInput(BaseModel):
    queue_if_busy: bool = False


class PromptInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=150000)
    category: str = Field(default="", max_length=100)


class StepInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    prompt: str = Field(min_length=1, max_length=150000)


class WorkflowInput(BaseModel):
    project_id: str
    name: str = Field(min_length=1, max_length=160)
    steps: list[StepInput] = Field(min_length=1, max_length=30)
    commands: list[list[str]] = Field(default_factory=list, max_length=30)


class EnqueueInput(RunInput):
    execution_mode: str = "draft"
    prompt: str = ""
    priority: str = "normal"
    options: Options = Field(default_factory=Options)


class TaskChanges(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    prompt: str | None = None
    priority: str | None = None
    project_id: str | None = None
    options: Options | None = None


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/session")
async def session(request: Request):
    return {"csrf_token": request.state.csrf}


def usage_data(rt):
    snapshot = rt.monitor.current
    return {"timestamp": snapshot.timestamp, "authenticated": snapshot.authenticated,
            "error": snapshot.error, "eligible": snapshot.eligible(rt.monitor.max_age),
            "windows": [{**asdict(w), "remaining": w.remaining} for w in snapshot.windows]}


@router.get("/usage")
async def usage(request: Request):
    return usage_data(runtime(request))


@router.get("/usage/history")
async def usage_history(request: Request):
    with runtime(request).db.transaction() as db:
        return {"snapshots": [record(row) for row in rows(db, UsageSnapshot, limit=500)],
                "resets": [record(row) for row in rows(db, ResetEvent)]}


@router.post("/usage/refresh")
async def refresh(request: Request):
    rt = runtime(request)
    await rt.monitor.refresh()
    return usage_data(rt)


@router.get("/models")
async def models(request: Request):
    return await runtime(request).models()


@router.get("/projects")
async def projects(request: Request):
    with runtime(request).db.transaction() as db:
        return [record(row) for row in rows(db, Project)]


@router.get("/projects/{identifier}")
async def project_details(identifier: str, request: Request):
    rt = runtime(request)
    with rt.db.transaction() as db:
        project = record(find(db, Project, identifier))
        last = db.scalar(select(Task).where(Task.project_id == identifier).order_by(Task.id.desc()).limit(1))
        project["last_task"] = record(last) if last else None
    try:
        project["current_branch"] = (await rt.git.git(project["path"], "branch", "--show-current")).strip()
        project["working_status"] = (await rt.git.git(project["path"], "status", "--short"))[:4000]
    except (ValueError, OSError):
        project["working_status"] = "Repository unavailable"
    return project


async def save_project(rt, data, identifier=None):
    columns = await data.columns(rt.git)
    with rt.db.transaction(write=True) as db:
        if identifier is None:
            row = Project(**columns)
            db.add(row)
        else:
            row = find(db, Project, identifier)
            for key, value in columns.items():
                if key != "id":
                    setattr(row, key, value)
        db.flush()
        return record(row)


@router.post("/projects", status_code=201)
async def register_project(data: ProjectInput, request: Request):
    return await save_project(runtime(request), data)


@router.patch("/projects/{identifier}")
async def edit_project(identifier: str, request: Request, changes: dict = Body(...)):
    rt = runtime(request)
    with rt.db.transaction() as db:
        previous = record(find(db, Project, identifier))
    config = previous.pop("config")
    previous["commands"] = config.pop("commands", [])
    previous["options"] = config
    if "options" in changes:
        changes["options"] = {**config, **changes["options"]}
    data = ProjectInput.model_validate({**previous, **changes, "id": identifier})
    return await save_project(rt, data, identifier)


@router.delete("/projects/{identifier}")
async def remove_project(identifier: str, request: Request):
    with runtime(request).db.transaction(write=True) as db:
        item = find(db, Project, identifier)
        for table in (Task, Schedule, ResetRule, Workflow):
            if db.scalar(select(table.id).where(table.project_id == identifier).limit(1)) is not None:
                item.enabled = False
                return {"disabled": True}
        db.delete(item)
        return {"removed": True}


def current_manual(db, rt, task, queue=False, resume=None):
    try:
        rt.scheduler.request_manual(db, task, queue_if_busy=queue, resume=resume)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    rt.wake.set()


def create_task(rt, data):
    with rt.db.transaction(write=True) as db:
        columns = data.columns()
        if data.execution_mode == "on_reset":
            check_definition(db, columns)
            item = ResetRule(**columns)
            db.add(item)
            db.flush()
            return {"reset_rule": record(item)}
        task = make_task(db, rt.config, columns, data.execution_mode)
        if data.execution_mode == "manual":
            current_manual(db, rt, task, data.queue_if_busy)
        return record(task)


@router.get("/tasks")
async def tasks(request: Request, status: str | None = None):
    with runtime(request).db.transaction() as db:
        filters = [Task.status == status] if status else []
        return [record(row) for row in rows(db, Task, *filters)]


@router.post("/tasks", status_code=201)
async def add_task(data: TaskInput, request: Request):
    return create_task(runtime(request), data)


@router.patch("/tasks/{identifier}")
async def edit_task(identifier: int, data: TaskChanges, request: Request):
    rt = runtime(request)
    with rt.db.transaction(write=True) as db:
        task = find(db, Task, identifier)
        if task.status != "PENDING" or task.execution_mode == "scheduled":
            raise HTTPException(409, "Only draft or unsubmitted tasks may be edited")
        columns = definition_columns(task)
        columns["priority"] = next(key for key, value in PRIORITIES.items() if value == task.priority)
        columns["options"] = {key: value for key, value in columns["options"].items() if key != "commands"}
        merged = Definition.model_validate({**columns, **data.model_dump(exclude_none=True)})
        replacement = make_task(db, rt.config, merged.columns(), task.execution_mode)
        for key in (*columns, "steps"):
            setattr(task, key, getattr(replacement, key))
        db.delete(replacement)
        return record(task)


@router.post("/tasks/{identifier}/run")
async def run_task(identifier: int, request: Request, data: RunInput = RunInput()):
    rt = runtime(request)
    with rt.db.transaction(write=True) as db:
        task = find(db, Task, identifier)
        if task.status != "PENDING":
            raise HTTPException(409, "Only pending tasks can be submitted. Use Retry or Resume for previous attempts.")
        current_manual(db, rt, task, data.queue_if_busy)
        return record(task)


@router.post("/tasks/{identifier}/cancel")
async def cancel_task(identifier: int, request: Request):
    rt = runtime(request)
    with rt.db.transaction(write=True) as db:
        task = find(db, Task, identifier)
        if task.status in ("RUNNING", "VALIDATING"):
            execution = active_job(db)
            rt.executor.cancel(execution.id)
            return {"cancelling": True}
        if task.status not in {"PENDING", "QUEUED"}:
            raise HTTPException(409, "Task cannot be cancelled at this stage")
        task.status = "CANCELLED"
        if occurrence := db.scalar(select(Occurrence).filter_by(task_id=task.id)):
            occurrence.status = "CANCELLED"
        return record(task)


def resubmit_task(rt, identifier, data, resume=False):
    with rt.db.transaction(write=True) as db:
        task = find(db, Task, identifier)
        statuses = {"INTERRUPTED", "FAILED"} if resume else {"INTERRUPTED", "FAILED", "CANCELLED"}
        if task.status not in statuses:
            raise HTTPException(409, "Task status does not allow this action")
        last = db.scalar(select(Execution).where(Execution.task_id == identifier).order_by(Execution.id.desc()).limit(1))
        if resume and (not last or not last.worktree or (not last.session_id and last.step == 0)):
            raise HTTPException(409, "No saved Codex session is available for this attempt")
        occurrence = db.scalar(select(Occurrence).filter_by(task_id=task.id))
        if occurrence and not resume:
            task = Task(**definition_columns(task), steps=task.steps, execution_mode="draft")
            db.add(task)
            db.flush()
        elif not task.steps:
            task = make_task(db, rt.config, definition_columns(task), "draft")
        current_manual(db, rt, task, data.queue_if_busy, last.id if resume else None)
        return record(task)


@router.post("/tasks/{identifier}/retry")
async def retry_task(identifier: int, request: Request, data: RunInput = RunInput()):
    return resubmit_task(runtime(request), identifier, data)


@router.post("/tasks/{identifier}/resume")
async def resume_task(identifier: int, request: Request, data: RunInput = RunInput()):
    return resubmit_task(runtime(request), identifier, data, resume=True)


@router.get("/executions")
async def executions(request: Request, status: str | None = None, q: str = ""):
    filters = [Execution.status == status] if status else []
    if q:
        filters.append(Execution.task_id.in_(select(Task.id).where(Task.name.icontains(q, autoescape=True))))
    with runtime(request).db.transaction() as db:
        return [record(row) for row in rows(db, Execution, *filters)]


@router.get("/executions/{identifier}")
async def execution_details(identifier: int, request: Request):
    with runtime(request).db.transaction() as db:
        row = find(db, Execution, identifier)
        return {**record(row), "events": [record(event) for event in
                                        rows(db, ExecutionEvent, ExecutionEvent.execution_id == identifier, limit=100)][::-1]}


@router.get("/executions/{identifier}/events")
async def events(identifier: int, request: Request):
    rt = runtime(request)
    with rt.db.transaction() as db:
        find(db, Execution, identifier)
    try:
        initial = max(0, int(request.headers.get("last-event-id", request.query_params.get("after", "0"))))
    except ValueError:
        initial = 0

    async def stream():
        cursor = initial
        while not await request.is_disconnected():
            with rt.db.transaction() as db:
                batch = list(db.scalars(select(ExecutionEvent).where(
                    ExecutionEvent.execution_id == identifier, ExecutionEvent.id > cursor,
                ).order_by(ExecutionEvent.id).limit(100)))
                status = db.get(Execution, identifier).status
            for event in batch:
                cursor = event.id
                yield f"id: {event.id}\ndata: {json.dumps(record(event), ensure_ascii=True)}\n\n"
            if status not in ACTIVE and len(batch) < 100:
                yield f"event: finished\ndata: {status}\n\n"
                return
            yield ": keepalive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/executions/{identifier}/diff", response_class=PlainTextResponse)
async def execution_diff(identifier: int, request: Request):
    rt = runtime(request)
    with rt.db.transaction() as db:
        execution = find(db, Execution, identifier)
    return await rt.git.diff(execution)


def save_workflow(rt, data, identifier=None):
    commands = ProjectInput.commands_are_argv(data.commands)
    with rt.db.transaction(write=True) as db:
        if not find(db, Project, data.project_id).enabled:
            raise ValueError("Select an enabled project")
        if identifier:
            row = find(db, Workflow, identifier)
            if row.project_id != data.project_id:
                raise ValueError("Create a new workflow to use a different project")
            row.name = data.name
            row.configuration = {"commands": commands}
            for step in db.scalars(select(WorkflowStep).filter_by(workflow_id=identifier)):
                db.delete(step)
            db.flush()
        else:
            row = Workflow(project_id=data.project_id, name=data.name, configuration={"commands": commands})
            db.add(row)
            db.flush()
        db.add_all([WorkflowStep(workflow_id=row.id, position=index, **step.model_dump())
                    for index, step in enumerate(data.steps)])
        return record(row)


def workflow_records(db):
    result = []
    for row in rows(db, Workflow):
        steps = db.scalars(select(WorkflowStep).filter_by(workflow_id=row.id).order_by(WorkflowStep.position))
        result.append({**record(row), "steps": [record(step) for step in steps]})
    return result


@router.get("/workflows")
async def workflows(request: Request):
    with runtime(request).db.transaction() as db:
        return workflow_records(db)


@router.post("/workflows", status_code=201)
async def add_workflow(data: WorkflowInput, request: Request):
    return save_workflow(runtime(request), data)


@router.patch("/workflows/{identifier}")
async def edit_workflow(identifier: int, data: WorkflowInput, request: Request):
    return save_workflow(runtime(request), data, identifier)


@router.post("/workflows/{identifier}/enqueue")
async def enqueue_workflow(identifier: int, request: Request, data: EnqueueInput = EnqueueInput()):
    rt = runtime(request)
    with rt.db.transaction() as db:
        workflow = find(db, Workflow, identifier)
    return create_task(rt, TaskInput.model_validate({
        **data.model_dump(), "name": workflow.name, "project_id": workflow.project_id, "workflow_id": identifier,
    }))


@router.get("/prompts")
async def prompts(request: Request):
    with runtime(request).db.transaction() as db:
        return [record(row) for row in rows(db, PromptTemplate)]


def save_prompt(rt, data, identifier=None):
    with rt.db.transaction(write=True) as db:
        columns = data.model_dump()
        if identifier:
            row = find(db, PromptTemplate, identifier)
            for key, value in columns.items():
                setattr(row, key, value)
        else:
            row = PromptTemplate(**columns)
            db.add(row)
        db.flush()
        return record(row)


@router.post("/prompts", status_code=201)
async def add_prompt(data: PromptInput, request: Request):
    return save_prompt(runtime(request), data)


@router.patch("/prompts/{identifier}")
async def edit_prompt(identifier: int, data: PromptInput, request: Request):
    return save_prompt(runtime(request), data, identifier)


@router.delete("/prompts/{identifier}")
async def delete_prompt(identifier: int, request: Request):
    with runtime(request).db.transaction(write=True) as db:
        db.delete(find(db, PromptTemplate, identifier))
    return {"removed": True}


def save_settings(rt, changes):
    with rt.db.transaction(write=True) as db:
        from zoneinfo import ZoneInfo
        current = settings(db, rt.config).model_dump()
        if unknown := changes.keys() - current.keys():
            raise ValueError(f"Unknown settings: {', '.join(unknown)}")
        updated = Settings.model_validate({**current, **changes})
        ZoneInfo(updated.timezone)
        validate_destinations(rt.config, updated)
        row = db.get(Setting, "runtime")
        overrides = {**(row.value if row else {}), **{key: getattr(updated, key) for key in changes}}
        db.merge(Setting(key="runtime", value=overrides))
    rt.wake.set()
    return updated.model_dump()


@router.get("/settings")
async def read_settings(request: Request):
    rt = runtime(request)
    with rt.db.transaction() as db:
        return {**settings(db, rt.config).model_dump(), "dashboard_url": rt.config.remote}


@router.patch("/settings")
async def change_settings(request: Request, changes: dict = Body(...)):
    return save_settings(runtime(request), changes)


@router.get("/scheduler/status")
async def scheduler_status(request: Request):
    rt = runtime(request)
    with rt.db.transaction() as db:
        active = active_job(db)
        return {"enabled": settings(db, rt.config).automation_enabled, "active_execution": active.id if active else None}


@router.post("/scheduler/pause")
async def pause_scheduler(request: Request):
    return save_settings(runtime(request), {"automation_enabled": False})


@router.post("/scheduler/start")
async def start_scheduler(request: Request):
    return save_settings(runtime(request), {"automation_enabled": True})


def save_schedule(rt, data, identifier=None):
    with rt.db.transaction(write=True) as db:
        values = data.columns()
        columns = {key: values[key] for key in Definition.model_fields}
        check_definition(db, columns)
        dates = preview(data.recurrence, data.expression, data.timezone, utcnow())
        if not dates:
            raise ValueError("Schedule has no future occurrences")
        columns.update(recurrence=data.recurrence, expression=data.expression, timezone=data.timezone,
                       grace_seconds=data.grace_seconds or settings(db, rt.config).grace_seconds,
                       enabled=data.enabled, next_due_at=dates[0])
        if identifier:
            row = find(db, Schedule, identifier)
            for key, value in columns.items():
                setattr(row, key, value)
        else:
            row = Schedule(**columns)
            db.add(row)
        db.flush()
        rt.wake.set()
        return record(row)


@router.post("/schedules/preview")
async def preview_schedule(recurrence: str, expression: str, timezone: str):
    if recurrence not in {"once", "daily", "weekly", "cron"}:
        raise ValueError("Invalid recurrence")
    return {"upcoming": preview(recurrence, expression, timezone, utcnow())}


@router.get("/schedules")
async def schedules(request: Request):
    with runtime(request).db.transaction() as db:
        return [record(row) for row in rows(db, Schedule, Schedule.archived.is_(False))]


@router.post("/schedules", status_code=201)
async def add_schedule(data: ScheduleInput, request: Request):
    return save_schedule(runtime(request), data)


@router.get("/schedules/{identifier}")
async def schedule(identifier: int, request: Request):
    with runtime(request).db.transaction() as db:
        return record(find(db, Schedule, identifier))


@router.patch("/schedules/{identifier}")
async def edit_schedule(identifier: int, request: Request, changes: dict = Body(...)):
    rt = runtime(request)
    with rt.db.transaction() as db:
        item = find(db, Schedule, identifier)
        base = {key: getattr(item, key) for key in ScheduleInput.model_fields}
        base["priority"] = next(key for key, val in PRIORITIES.items() if val == item.priority)
    return save_schedule(rt, ScheduleInput.model_validate({**base, **changes}), identifier)


def schedule_state(rt, identifier, action):
    with rt.db.transaction(write=True) as db:
        schedule = find(db, Schedule, identifier)
        schedule.enabled = action == "enable"
        if action == "delete":
            schedule.archived = True
        rt.wake.set()
        return record(schedule)


@router.delete("/schedules/{identifier}")
async def remove_schedule(identifier: int, request: Request):
    return schedule_state(runtime(request), identifier, "delete")


@router.post("/schedules/{identifier}/pause")
async def pause_schedule(identifier: int, request: Request):
    return schedule_state(runtime(request), identifier, "pause")


@router.post("/schedules/{identifier}/enable")
async def enable_schedule(identifier: int, request: Request):
    return schedule_state(runtime(request), identifier, "enable")


@router.post("/schedules/{identifier}/run")
async def run_schedule(identifier: int, request: Request, data: RunInput = RunInput()):
    rt = runtime(request)
    with rt.db.transaction(write=True) as db:
        row = find(db, Schedule, identifier)
        task = make_task(db, rt.config, definition_columns(row), "draft")
        current_manual(db, rt, task, data.queue_if_busy)
        return record(task)


@router.get("/schedules/{identifier}/occurrences")
async def occurrences(identifier: int, request: Request):
    with runtime(request).db.transaction() as db:
        if db.get(Schedule, identifier) is None:
            raise HTTPException(404, "Schedule not found")
        return [record(row) for row in rows(db, Occurrence, Occurrence.schedule_id == identifier)]


@router.post("/schedules/{identifier}/occurrences/{occurrence_id}/run")
async def run_occurrence(identifier: int, occurrence_id: int, request: Request, data: RunInput = RunInput()):
    rt = runtime(request)
    with rt.db.transaction(write=True) as db:
        occurrence = find(db, Occurrence, occurrence_id)
        if occurrence.schedule_id != identifier or occurrence.status != "SKIPPED":
            raise HTTPException(409, "Only a skipped occurrence from this schedule can be rerun")
        original = find(db, Task, occurrence.task_id)
        if original.steps:
            task = Task(**definition_columns(original), steps=original.steps, execution_mode="draft")
            db.add(task)
            db.flush()
        else:
            task = make_task(db, rt.config, definition_columns(original), "draft")
        current_manual(db, rt, task, data.queue_if_busy)
        return record(task)


@router.get("/reset-rules")
async def rules(request: Request):
    with runtime(request).db.transaction() as db:
        return [record(row) for row in rows(db, ResetRule)]


def save_rule(rt, data, identifier=None):
    with rt.db.transaction(write=True) as db:
        columns = data.columns()
        check_definition(db, columns)
        if identifier:
            rule = find(db, ResetRule, identifier)
            if rule.consumed_at and data.enabled:
                raise ValueError("Create a new rule to replace a consumed one-shot rule")
            for key, value in columns.items():
                setattr(rule, key, value)
            rule.repeat = data.repeat
            rule.enabled = data.enabled
        else:
            rule = ResetRule(**columns, repeat=data.repeat, enabled=data.enabled)
            db.add(rule)
        db.flush()
        rt.wake.set()
        return record(rule)


@router.post("/reset-rules", status_code=201)
async def add_rule(data: RuleInput, request: Request):
    return save_rule(runtime(request), data)


@router.patch("/reset-rules/{identifier}")
async def edit_rule(identifier: int, request: Request, changes: dict = Body(...)):
    rt = runtime(request)
    with rt.db.transaction() as db:
        item = find(db, ResetRule, identifier)
        base = {key: getattr(item, key) for key in RuleInput.model_fields}
        base["priority"] = next(key for key, val in PRIORITIES.items() if val == item.priority)
    return save_rule(rt, RuleInput.model_validate({**base, **changes}), identifier)


@router.delete("/reset-rules/{identifier}")
async def remove_rule(identifier: int, request: Request):
    with runtime(request).db.transaction(write=True) as db:
        db.delete(find(db, ResetRule, identifier))
    return {"removed": True}


@router.get("/notifications")
async def notifications(request: Request):
    with runtime(request).db.transaction() as db:
        return {"events": [record(row) for row in rows(db, Notification)],
                "deliveries": [record(row) for row in rows(db, Delivery)]}


@router.post("/notifications/test")
async def test_notification(request: Request, data: dict = Body(...)):
    rt = runtime(request)
    provider = data.get("provider")
    if provider not in ("ntfy", "telegram"):
        raise ValueError("Select ntfy or Telegram")
    with rt.db.transaction(write=True) as db:
        return {"event_id": rt.notifications.add(
            db, "notification.test", "Test from Codex Workflow Manager.", only=provider)}


@router.post("/notifications/{identifier}/retry")
async def retry_delivery(identifier: int, request: Request):
    with runtime(request).db.transaction(write=True) as db:
        row = find(db, Delivery, identifier)
        if row.status != "FAILED":
            raise HTTPException(409, "Only failed deliveries can be retried")
        row.status = "PENDING"
        row.attempts = 0
        row.next_attempt_at = utcnow()
        row.last_error = None
        return record(row)

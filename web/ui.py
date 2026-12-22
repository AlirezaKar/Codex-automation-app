import asyncio
from datetime import datetime
import hmac
import json
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from core.app_server import AppServerError
from core.config_manager import ROOT
from core.schedule_manager import preview
from core.project_manager import ProjectInput
from core.task_queue import PRIORITIES, Options, RuleInput, ScheduleInput, TaskInput, active_job
from database.models import (
    Delivery, Execution, Notification, Occurrence, Project, PromptTemplate,
    ResetEvent, ResetRule, Schedule, Task, UsageSnapshot, utcnow,
)
from database.repositories import record, rows, settings
from web import api
from web.auth import COOKIE, check_csrf, signin

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=ROOT / "web/templates")
templates.env.filters["localtime"] = lambda value, zone: (
    datetime.fromtimestamp(value, ZoneInfo(zone)).strftime("%b %d, %Y · %H:%M %Z") if value else "—")
templates.env.filters["priority"] = lambda value: next((key for key, n in PRIORITIES.items() if n == value), "normal")
NAV = {
    "dashboard": ("Overview", "/"),
    "tasks": ("Tasks", "/tasks"),
    "schedules": ("Schedules", "/schedules"),
    "reset-rules": ("Reset rules", "/reset-rules"),
    "projects": ("Projects", "/projects"),
    "workflows": ("Workflows", "/workflows"),
    "prompts": ("Prompt library", "/prompts"),
    "history": ("History", "/history"),
    "usage": ("Usage history", "/usage"),
    "notifications": ("Notifications", "/notifications"),
    "settings": ("Settings", "/settings"),
}
TABLES = {
    "tasks": Task, "schedules": Schedule, "reset-rules": ResetRule, "projects": Project,
    "prompts": PromptTemplate, "history": Execution, "notifications": Notification, "usage": UsageSnapshot,
}
EDITABLE = {"tasks", "schedules", "reset-rules", "projects", "workflows", "prompts"}


def render(request, template, status=200, **values):
    return templates.TemplateResponse(request=request, name=template,
                                      context={"nav": NAV, "csrf": request.state.csrf, **values},
                                      status_code=status)


def error_page(request, detail, status):
    return render(request, "error.html", status, detail=detail)


@router.get("/login")
async def login_page(request: Request):
    return render(request, "login.html")


@router.post("/login")
async def login(request: Request):
    basic_origin = request.headers.get("origin") or request.headers.get("referer", "").partition("/login")[0]
    if basic_origin != request.state.origin:
        return error_page(request, "Invalid login origin. Open the dashboard directly and try again.", 403)
    rt = api.runtime(request)
    now = monotonic()
    hits = getattr(request.app.state, "login_attempts", [])
    hits = [hit for hit in hits if now - hit < 60]
    request.app.state.login_attempts = hits
    if len(hits) >= 10:
        return render(request, "login.html", 429, message="Too many attempts. Try again in a minute.")
    form = await request.form()
    password = str(form.get("password", ""))
    hits.append(now)
    if not hmac.compare_digest(password.encode(), rt.config.password.encode()):
        await asyncio.sleep(.2)
        return render(request, "login.html", 401, message="Incorrect dashboard password.")
    hits.clear()
    return signin(request, RedirectResponse("/", 303))


@router.post("/logout")
async def logout(request: Request):
    form = await request.form()
    if not check_csrf(request, form.get("csrf")):
        return error_page(request, "Invalid form token", 403)
    response = RedirectResponse("/login", 303)
    response.delete_cookie(COOKIE, secure=request.state.secure, httponly=True, samesite="strict")
    return response


@router.get("/docs")
async def docs(request: Request):
    return render(request, "docs.html", title="API documentation")


def page_data(request, section, edit=None, **extra):
    rt = api.runtime(request)
    with rt.db.transaction() as db:
        cfg = settings(db, rt.config)
        status = api.usage_data(rt)
        active = active_job(db)
        project_list = rows(db, Project)
        workflows = api.workflow_records(db)
        prompt_list = rows(db, PromptTemplate)
        data = {"section": section, "title": NAV.get(section, ("Execution",))[0],
                "settings": cfg, "usage": status, "active": active, "now": utcnow(),
                "projects": project_list, "project_by_id": {p.id: p for p in project_list},
                "workflows": workflows, "prompts": prompt_list, "models": rt.model_catalog,
                "remote": rt.config.remote, "edit": None, "items": [], **extra}
        filters = [Schedule.archived.is_(False)] if section == "schedules" else []
        if section == "history":
            if value := request.query_params.get("status"):
                filters.append(Execution.status == value)
            if value := request.query_params.get("q"):
                filters.append(Execution.task_id.in_(select(Task.id).where(Task.name.icontains(value, autoescape=True))))
        if section in TABLES:
            data["items"] = rows(db, TABLES[section], *filters)
        if section == "workflows":
            data["items"] = workflows
        if section == "dashboard":
            data["counts"] = dict(db.execute(select(Task.status, func.count()).group_by(Task.status)).all())
            data["recent"] = rows(db, Execution, limit=8)
        elif section == "schedules":
            data["occurrences"] = rows(db, Occurrence, limit=50)
        elif section == "notifications":
            data["deliveries"] = rows(db, Delivery)
            data["tokens"] = {key: bool(rt.config.env.get(key)) for key in ("NTFY_TOKEN", "TELEGRAM_BOT_TOKEN")}
        elif section == "usage":
            data["resets"] = rows(db, ResetEvent)
        if edit is not None:
            if section == "workflows":
                data["edit"] = next((w for w in workflows if w["id"] == edit), None)
                if data["edit"]:
                    data["edit"]["steps"] = [{key: entry[key] for key in ("name", "prompt")}
                                             for entry in data["edit"]["steps"]]
            else:
                data["edit"] = record(api.find(db, TABLES[section], edit))
        return data


@router.get("/")
async def dashboard(request: Request):
    return render(request, "page.html", **page_data(request, "dashboard"))


@router.get("/fragments/dashboard")
async def dashboard_fragment(request: Request):
    return render(request, "dashboard.html", **page_data(request, "dashboard"))


@router.get("/execution/{identifier}")
async def execution(identifier: int, request: Request):
    rt = api.runtime(request)
    with rt.db.transaction() as db:
        job = api.find(db, Execution, identifier)
    return render(request, "execution.html", title=f"Execution #{identifier}", job=job,
                  settings=settings_for(rt))


def settings_for(rt):
    with rt.db.transaction() as db:
        return settings(db, rt.config)


@router.get("/{section}")
async def page(section: str, request: Request, edit: str | None = None):
    if section not in NAV or section == "dashboard":
        return error_page(request, "Page not found", 404)
    if edit and section not in EDITABLE:
        return error_page(request, "This page has no editor", 404)
    try:
        edit_id = (edit if section == "projects" else int(edit)) if edit else None
        details = await api.project_details(edit_id, request) if section == "projects" and edit_id else None
        return render(request, "page.html", **page_data(request, section, edit_id, project_details=details))
    except HTTPException as exc:
        return error_page(request, exc.detail, exc.status_code)


def fields(form, *names):
    return {name: str(form.get(name, "")).strip() for name in names}


def checked(form, key):
    return form.get(key) == "on"


def options(form):
    return Options.model_validate({key: form.get(key) or None for key in
                                   ("model", "reasoning_effort", "timeout_minutes", "auto_commit")}
                                  | {"run_validation": not checked(form, "skip_validation")})


def definition(form):
    return {**fields(form, "name", "project_id", "priority"),
            "prompt": str(form.get("prompt", "")), "workflow_id": form.get("workflow_id") or None,
            "options": options(form)}


async def mutate(section, action, identifier, request, form):
    rt = api.runtime(request)
    run = api.RunInput(queue_if_busy=checked(form, "queue_if_busy"))
    if action == "models":
        await rt.models()
    elif action == "refresh_usage":
        await rt.monitor.refresh()
    elif section in {"settings", "dashboard"}:
        if action in {"pause", "enable"}:
            api.save_settings(rt, {"automation_enabled": action == "enable"})
        else:
            api.save_settings(rt, {**fields(form, "timezone", "grace_seconds", "timeout_minutes"),
                                   "auto_commit": checked(form, "auto_commit"),
                                   "automation_enabled": checked(form, "automation_enabled")})
    elif section == "notifications":
        if action == "test":
            await api.test_notification(request, fields(form, "provider"))
        elif action == "retry":
            await api.retry_delivery(int(identifier), request)
        else:
            api.save_settings(rt, {**fields(form, "ntfy_server", "ntfy_topic", "telegram_chat_id"),
                                   "ntfy_enabled": checked(form, "ntfy_enabled"),
                                   "telegram_enabled": checked(form, "telegram_enabled")})
    elif section == "projects":
        if action == "remove":
            await api.remove_project(identifier, request)
        else:
            data = ProjectInput.model_validate({
                **fields(form, "name", "path", "base_branch"), "id": identifier or form.get("project_id"),
                "options": options(form), "enabled": checked(form, "enabled"),
                "commands": json.loads(form.get("commands") or "[]"),
            })
            await api.save_project(rt, data, identifier or None)
    elif section == "prompts":
        if action == "remove":
            await api.delete_prompt(int(identifier), request)
        else:
            data = api.PromptInput.model_validate({**fields(form, "name", "category"), "content": form.get("content")})
            api.save_prompt(rt, data, int(identifier) if identifier else None)
    elif section == "workflows":
        data = api.WorkflowInput.model_validate({
            **fields(form, "name", "project_id"), "steps": json.loads(form.get("steps") or "[]"),
            "commands": json.loads(form.get("commands") or "[]"),
        })
        api.save_workflow(rt, data, int(identifier) if identifier else None)
    elif section == "tasks":
        if action in {"run", "cancel", "retry", "resume"}:
            operation = {"run": api.run_task, "retry": api.retry_task, "resume": api.resume_task,
                         "cancel": api.cancel_task}[action]
            await operation(int(identifier), request, *([] if action == "cancel" else [run]))
        elif identifier:
            values = definition(form)
            values.pop("workflow_id")
            await api.edit_task(int(identifier), api.TaskChanges.model_validate(values), request)
        else:
            data = TaskInput.model_validate({**definition(form), "execution_mode": form.get("execution_mode"),
                                            "queue_if_busy": run.queue_if_busy})
            api.create_task(rt, data)
            if data.execution_mode == "on_reset":
                return "/reset-rules"
    elif section == "schedules":
        if action in {"pause", "enable", "delete"}:
            api.schedule_state(rt, int(identifier), action)
        elif action == "run":
            await api.run_schedule(int(identifier), request, run)
        elif action == "rerun":
            await api.run_occurrence(int(identifier), int(form["occurrence_id"]), request, run)
        else:
            data = ScheduleInput.model_validate({**definition(form), **fields(form, "recurrence", "expression", "timezone"),
                                                "grace_seconds": form.get("grace_seconds") or None,
                                                "enabled": checked(form, "enabled")})
            if action == "preview":
                dates = preview(data.recurrence, data.expression, data.timezone, utcnow())
                return render(request, "preview.html", dates=dates, zone=data.timezone)
            api.save_schedule(rt, data, int(identifier) if identifier else None)
    elif section == "reset-rules":
        if action == "delete":
            await api.remove_rule(int(identifier), request)
        elif action == "toggle":
            with rt.db.transaction(write=True) as db:
                rule = api.find(db, ResetRule, int(identifier))
                if rule.consumed_at:
                    raise ValueError("This one-shot rule has already been consumed")
                rule.enabled = not rule.enabled
            rt.wake.set()
        else:
            data = RuleInput.model_validate({**definition(form), "repeat": checked(form, "repeat"),
                                            "enabled": checked(form, "enabled")})
            api.save_rule(rt, data, int(identifier) if identifier else None)
    return NAV[section][1]


@router.post("/actions/{section}")
async def actions(section: str, request: Request):
    from web.app import error_text
    if section not in NAV:
        return error_page(request, "Page not found", 404)
    form = await request.form()
    if not check_csrf(request, form.get("csrf")):
        return error_page(request, "Invalid form token. Reload the page and try again.", 403)
    try:
        result = await mutate(section, form.get("action"), form.get("id"), request, form)
    except HTTPException as exc:
        if request.headers.get("hx-request") == "true":
            return render(request, "preview.html", detail=exc.detail)
        return error_page(request, exc.detail, exc.status_code)
    except (ValueError, KeyError, OSError, ValidationError, IntegrityError, ZoneInfoNotFoundError, AppServerError) as exc:
        detail = error_text(exc, api.runtime(request).config)
        if request.headers.get("hx-request") == "true":
            return render(request, "preview.html", detail=detail)
        return error_page(request, detail, 422)
    return RedirectResponse(result, 303) if isinstance(result, str) else result

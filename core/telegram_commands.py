"""Read-only bot commands for the configured private Telegram chat."""

import asyncio
from datetime import datetime
import hashlib
import logging
import re
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from core.task_queue import ACTIVE
from database.models import Project, ResetRule, Schedule, Setting, Task, Workflow, WorkflowStep, utcnow
from database.repositories import settings

log = logging.getLogger(__name__)
COMMANDS = {
    "help": "Show available commands",
    "quota": "Show current Codex quota",
    "reset": "Show reported reset times",
    "queue": "Show queued and planned prompts",
    "workflows": "List saved workflows",
    "workflow": "Show workflow steps by ID",
}


class TelegramCommands:
    def __init__(self, config, db, monitor, notifications):
        self.config, self.db, self.monitor, self.notifications = config, db, monitor, notifications

    def reply(self, db, current, command, argument):
        zone = ZoneInfo(current.timezone)

        def local(at):
            return datetime.fromtimestamp(at, zone).strftime("%Y-%m-%d %H:%M %Z")

        if command in {"quota", "reset"}:
            snapshot = self.monitor.current
            if (not snapshot.authenticated or snapshot.error or not snapshot.windows
                    or utcnow() - snapshot.timestamp > self.monitor.max_age):
                return "Current quota data is unavailable. Check usage in the dashboard."
            windows = sorted(snapshot.windows, key=lambda window: window.duration)
            if command == "quota":
                lines = [f"{w.limit_id} ({w.duration} min) · {w.remaining:g}% remaining · {w.used:g}% used"
                         for w in windows]
            else:
                lines = [f"{w.limit_id} · {local(w.resets_at) if w.resets_at else 'No reset time reported'}"
                         for w in windows]
                lines.append("Replenishment is confirmed by a fresh quota check.")
            return "\n".join([*lines, f"Observed {local(snapshot.timestamp)}"])

        if command == "queue":
            tasks = db.scalars(select(Task).where(Task.status.in_((*ACTIVE, "QUEUED")))
                               .order_by(Task.priority.desc(), Task.id).limit(10)).all()
            schedules = db.scalars(select(Schedule).join(Project).where(
                Project.enabled.is_(True), Schedule.enabled.is_(True), Schedule.archived.is_(False),
                Schedule.next_due_at.is_not(None)).order_by(Schedule.next_due_at).limit(5)).all()
            rules = db.scalars(select(ResetRule).join(Project).where(
                Project.enabled.is_(True), ResetRule.enabled.is_(True), ResetRule.consumed_at.is_(None))
                .order_by(ResetRule.priority.desc(), ResetRule.id).limit(5)).all()

            def title(row):
                suffix = f" · workflow #{row.workflow_id}" if row.workflow_id else ""
                return row.name[:100] + suffix

            return "\n".join([
                "Active and queued", *([f"#{t.id} · {t.status} · {title(t)}" for t in tasks] or ["None"]),
                "\nScheduled", *([f"{local(s.next_due_at)} · {title(s)}" for s in schedules] or ["None"]),
                "\nAt quota reset", *([title(r) for r in rules] or ["None"]),
                *([] if current.automation_enabled else ["\nAutomatic dispatch is paused."]),
            ])

        if command == "workflows":
            workflows = db.scalars(select(Workflow).order_by(Workflow.id).limit(20)).all()
            return "\n".join(["Saved workflows",
                              *([f"#{w.id} · {w.name[:100]}" for w in workflows] or ["None"]),
                              "\nSend /workflow ID to view its steps."])

        if command == "workflow":
            if not re.fullmatch(r"[1-9][0-9]{0,17}", argument):
                return "Send /workflow ID. Use /workflows to find an ID."
            workflow = db.get(Workflow, int(argument))
            if workflow is None:
                return "Workflow not found. Use /workflows to see saved workflows."
            steps = db.scalars(select(WorkflowStep).where(WorkflowStep.workflow_id == workflow.id)
                               .order_by(WorkflowStep.position).limit(25)).all()
            return "\n".join([
                f"Workflow #{workflow.id} · {workflow.name[:100]}",
                f"Project · {db.get(Project, workflow.project_id).name[:100]}",
                *([f"{i}. {step.name[:100]}" for i, step in enumerate(steps, 1)] or ["No steps"]),
            ])

        return "\n".join(f"/{name} · {description}" for name, description in COMMANDS.items())

    def accept(self, key, update):
        with self.db.transaction(write=True) as db:
            cursor = db.get(Setting, key)
            identifier = update["update_id"]
            if cursor and identifier < cursor.value["offset"]:
                return
            current = settings(db, self.config)
            message = update.get("message", {})
            chat = message.get("chat", {})
            match = re.fullmatch(r"/([a-z]+)(?:@[A-Za-z0-9_]+)?(?:\s+([^\n]*))?",
                                 (message.get("text") or "").strip())
            if (current.telegram_enabled and chat.get("type") == "private"
                    and str(chat.get("id")) == current.telegram_chat_id and match
                    and match[1] in {*COMMANDS, "start"}):
                result = self.reply(db, current, match[1], (match[2] or "").strip())
                self.notifications.add(db, "telegram.command", self.config.redact(result), only="telegram")
            db.merge(Setting(key=key, value={"offset": identifier + 1}))

    async def run(self):
        token = self.config.env.get("TELEGRAM_BOT_TOKEN") or ""
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            return
        key = "telegram_cursor:" + hashlib.sha256(token.encode()).hexdigest()[:24]
        url = f"https://api.telegram.org/bot{token}/"
        menu_registered = False
        async with httpx.AsyncClient(timeout=30, trust_env=False, follow_redirects=False,
                                     proxy=self.config.telegram_proxy) as client:
            while True:
                delay = 2
                try:
                    with self.db.transaction() as db:
                        current = settings(db, self.config)
                        cursor = db.get(Setting, key)
                        offset = cursor.value["offset"] if cursor else 0
                    if current.telegram_enabled and re.fullmatch(r"[1-9][0-9]{0,18}", current.telegram_chat_id):
                        if not menu_registered:
                            menu = [{"command": name, "description": text} for name, text in COMMANDS.items()]
                            result = await client.post(url + "setMyCommands", json={"commands": menu})
                            menu_registered = result.is_success and result.json().get("ok") is True
                        response = await client.post(url + "getUpdates", json={
                            "offset": offset, "timeout": 20, "allowed_updates": ["message"],
                        })
                        if response.is_success and response.json().get("ok") is True:
                            for update in response.json()["result"]:
                                self.accept(key, update)
                            delay = 0
                        else:
                            log.warning("Telegram command polling returned HTTP %s", response.status_code)
                            delay = max(15, int(response.headers.get("Retry-After", "0")))
                except (httpx.HTTPError, ValueError):
                    log.warning("Telegram command polling failed")
                    delay = 15
                except Exception:
                    log.warning("Telegram command processing failed")
                    delay = 15
                await asyncio.sleep(delay)

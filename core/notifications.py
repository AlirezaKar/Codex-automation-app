import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
import re

import httpx
from sqlalchemy import select

from core.config_manager import https_origin
from database.models import Delivery, Notification, ResetRule, Execution, utcnow
from database.repositories import settings

log = logging.getLogger(__name__)


def fmt(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def validate_destinations(config, data):
    data.ntfy_server = https_origin(data.ntfy_server)
    if data.ntfy_server not in config.approved_ntfy:
        raise ValueError("Add this ntfy HTTPS origin to approved_ntfy_origins in config.yaml")
    if data.ntfy_topic and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", data.ntfy_topic):
        raise ValueError("Invalid ntfy topic")
    if data.telegram_chat_id and not re.fullmatch(r"-?[1-9][0-9]{0,18}", data.telegram_chat_id):
        raise ValueError("Telegram chat ID must be numeric")
    for enabled, destination, token in (
        (data.ntfy_enabled, data.ntfy_topic, "NTFY_TOKEN"),
        (data.telegram_enabled, data.telegram_chat_id, "TELEGRAM_BOT_TOKEN"),
    ):
        if enabled and (not destination or not config.env.get(token)):
            raise ValueError(f"Configure the destination and {token} before enabling delivery")


class Notifications:
    def __init__(self, config, db):
        self.config, self.db = config, db

    def add(self, db, event_type, message, *, reset_id=None, only=None):
        config = settings(db, self.config)
        destinations = {}
        if config.ntfy_enabled and config.ntfy_topic and self.config.env.get("NTFY_TOKEN"):
            destinations["ntfy"] = f"{config.ntfy_server}/{config.ntfy_topic}"
        if config.telegram_enabled and config.telegram_chat_id and self.config.env.get("TELEGRAM_BOT_TOKEN"):
            destinations["telegram"] = config.telegram_chat_id
        if only and only not in destinations:
            raise ValueError("Enable and configure this provider first")
        if self.config.remote:
            message += f"\nDashboard: {self.config.remote}"
        event = Notification(event_type=event_type, message=message, reset_event_id=reset_id)
        db.add(event)
        db.flush()
        db.add_all([Delivery(event_id=event.id, provider=provider, destination=destination)
                    for provider, destination in destinations.items() if not only or provider == only])
        return event.id

    def reset(self, db, event, snapshot):
        short = snapshot.short
        status = settings(db, self.config)
        busy = db.scalar(select(Execution.id).where(Execution.status.in_(("RUNNING", "VALIDATING", "COMMITTING"))).limit(1))
        rule = db.scalar(select(ResetRule.id).where(ResetRule.enabled.is_(True)).limit(1))
        eligible = snapshot.eligible(self.config.raw["usage"]["max_snapshot_age_seconds"])
        labels = ["Codex short-term allowance replenished" + (" (detected late)" if event.detected_late else ""),
                  f"Detected {fmt(event.created_at)} · Short-term remaining: {short.remaining:g}%"]
        for window in snapshot.windows:
            if window != short:
                labels.append(f"{window.limit_id} ({window.duration} min): {window.remaining:g}% remaining")
        if short.resets_at:
            labels.append(f"Next reported reset: {fmt(short.resets_at)}")
        labels.append("Automatic jobs paused." if not status.automation_enabled else
                      "Reset rule waiting for dispatch." if rule and eligible else "No eligible reset rule observed.")
        labels.append("A job is active." if busy else
                      "Manual submission available at detection time." if eligible else
                      "Manual submission blocked by current limits.")
        self.add(db, "usage.reset", "\n".join(labels), reset_id=event.id)

    async def send(self, client, provider, destination, message):
        if provider == "ntfy":
            origin, _, topic = destination.rpartition("/")
            if origin not in self.config.approved_ntfy or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
                return "ntfy destination is no longer approved", None, True
            token = self.config.env.get("NTFY_TOKEN")
            if not token:
                return "NTFY_TOKEN is missing", None, True
            headers = {"Authorization": f"Bearer {token}", "Title": "Codex Workflow Manager"}
            if self.config.remote:
                headers["Click"] = self.config.remote
            response = await client.post(destination, headers=headers, content=message.encode("utf-8"))
        else:
            token = self.config.env.get("TELEGRAM_BOT_TOKEN")
            if not token or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
                return "Telegram token is missing or invalid", None, True
            response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                         json={"chat_id": destination, "text": message[:4096],
                                               "link_preview_options": {"is_disabled": True}})
        if response.is_success and (provider != "telegram" or response.json().get("ok") is True):
            return None, None, False
        delay = response.headers.get("Retry-After")
        if provider == "telegram" and response.status_code == 429:
            try:
                delay = response.json().get("parameters", {}).get("retry_after", delay)
            except ValueError:
                pass
        try:
            delay = max(0, float(delay))
        except (ValueError, TypeError):
            try:
                delay = max(0, parsedate_to_datetime(delay).timestamp() - utcnow()) if delay else None
            except (ValueError, TypeError):
                delay = None
        return f"{provider} returned HTTP {response.status_code}", delay, (
            300 <= response.status_code < 500 and response.status_code not in (408, 429))

    async def deliver(self, client, delivery_id, *, telegram_client=None):
        with self.db.transaction(write=True) as db:
            row = db.get(Delivery, delivery_id)
            if row.status != "PENDING":
                return
            state = settings(db, self.config)
            current_destination = (f"{state.ntfy_server}/{state.ntfy_topic}" if row.provider == "ntfy"
                                   else state.telegram_chat_id)
            if not getattr(state, f"{row.provider}_enabled") or row.destination != current_destination:
                row.status = "FAILED"
                row.last_error = "Provider disabled or destination changed"
                return
            message = db.get(Notification, row.event_id).message
            row.attempts += 1
        try:
            route = telegram_client if row.provider == "telegram" and telegram_client else client
            error, delay, permanent = await self.send(route, row.provider, row.destination, message)
        except (httpx.HTTPError, ValueError):
            error, delay, permanent = f"{row.provider} connection or response error", None, False
        with self.db.transaction(write=True) as db:
            current = db.get(Delivery, delivery_id)
            current.last_error = error
            if error is None:
                current.status = "SENT"
            elif permanent or current.attempts >= self.config.raw["notifications"]["max_delivery_attempts"]:
                current.status = "FAILED"
            else:
                current.next_attempt_at = utcnow() + max(min(900, 2 ** current.attempts * 5), delay or 0)

    async def run(self):
        async with (
            httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False) as client,
            httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False,
                              proxy=self.config.telegram_proxy) as telegram_client,
        ):
            while True:
                try:
                    with self.db.transaction() as db:
                        ids = db.scalars(select(Delivery.id).where(
                            Delivery.status == "PENDING", Delivery.next_attempt_at <= utcnow(),
                        ).order_by(Delivery.id).limit(10)).all()
                    await asyncio.gather(*(self.deliver(client, identifier, telegram_client=telegram_client)
                                           for identifier in ids))
                except Exception:
                    log.exception("Notification outbox unavailable")
                await asyncio.sleep(2)

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import logging
import math
from sqlalchemy import delete, select

from database.models import (
    Notification, ResetCycle, ResetEvent, UsageSnapshot, UsageWindow, utcnow,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Window:
    limit_id: str
    duration: int
    used: float
    resets_at: int | None
    blocked: bool

    @property
    def remaining(self):
        return 100 - self.used


@dataclass(frozen=True)
class Snapshot:
    timestamp: float
    authenticated: bool
    account_scope: str | None = None
    windows: tuple[Window, ...] = ()
    error: str | None = None

    @property
    def short(self):
        return min(self.windows, key=lambda w: (w.duration, w.limit_id))

    def eligible(self, age):
        now = utcnow()
        return (
            self.authenticated and not self.error and 0 <= now - self.timestamp <= age
            and bool(self.windows) and all(
                w.remaining > 0 and not w.blocked and (w.resets_at is None or w.resets_at > now)
                for w in self.windows
            )
        )

    @property
    def cycle(self):
        if not self.account_scope or not self.windows:
            return None
        window = self.short
        if window.resets_at is None or not self.timestamp < window.resets_at <= self.timestamp + 60 * window.duration + 60:
            return None
        return dict(account_scope=self.account_scope, window_id=window.limit_id,
                    cycle_key=f"{window.duration}:{window.resets_at}")


def normalize(response):
    base = response.get("rateLimits")
    if not isinstance(base, dict) or not isinstance(base.get("primary"), dict):
        raise ValueError("Missing primary Codex rate-limit window")
    buckets = response.get("rateLimitsByLimitId") or {}
    if not isinstance(buckets, dict):
        raise ValueError("Invalid rate-limit buckets")
    buckets = {base.get("limitId") or "codex": base, **buckets}
    result = []
    for key, bucket in buckets.items():
        if not isinstance(bucket, dict):
            raise ValueError("Incomplete rate-limit bucket")
        blocked = bucket.get("rateLimitReachedType") is not None
        if not bucket.get("primary") and not bucket.get("secondary"):
            raise ValueError("Missing rate-limit windows")
        for slot in ("primary", "secondary"):
            item = bucket.get(slot)
            if item is None:
                continue
            if not isinstance(item, dict):
                raise ValueError("Invalid rate-limit window")
            used = item.get("usedPercent")
            duration = item.get("windowDurationMins")
            reset = item.get("resetsAt")
            if (type(used) not in (int, float) or not math.isfinite(used) or not 0 <= used <= 100
                    or type(duration) is not int or duration < 1
                    or (reset is not None and (type(reset) is not int or reset <= 0))):
                raise ValueError("Incomplete or invalid rate-limit data")
            result.append(Window(f"{key}/{slot}", duration, float(used), reset, blocked))
    if not result:
        raise ValueError("No rate-limit windows")
    return tuple(result)


class UsageMonitor:
    def __init__(self, config, db, server, notify, wake):
        self.config = config
        self.db = db
        self.server = server
        self.notify = notify
        self.wake = wake
        self.current = Snapshot(utcnow(), False, error="Waiting for Codex")
        self.interval = config.raw["usage"]["polling_interval_seconds"]
        self.max_age = config.raw["usage"]["max_snapshot_age_seconds"]
        self.retry_interval = config.raw["codex"]["reconnect_interval_seconds"]
        self.lock = asyncio.Lock()

    async def refresh(self):
        async with self.lock:
            authenticated = False
            try:
                account = (await self.server.get_account()).get("account") or {}
                authenticated = account.get("type") == "chatgpt"
                if not authenticated:
                    snapshot = Snapshot(utcnow(), False, error="Sign into Codex with ChatGPT")
                else:
                    identity = account.get("accountId") or account.get("email")
                    workspace = account.get("workspaceName") or ""
                    scope = (sha256(f"{identity.strip().casefold()}\0{workspace.strip().casefold()}".encode()).hexdigest()
                             if identity else None)
                    windows = normalize(await self.server.get_rate_limits())
                    account_after = (await self.server.get_account()).get("account") or {}
                    if account_after != account:
                        raise ValueError("Codex account changed while reading rate limits")
                    snapshot = Snapshot(utcnow(), True, scope, windows)
            except Exception:
                snapshot = Snapshot(utcnow(), authenticated, error="Codex usage unavailable or incomplete")
                await self.server.stop()
            self.persist(snapshot)
            self.current = snapshot
            self.wake.set()
            return snapshot

    def persist(self, snapshot):
        with self.db.transaction(write=True) as db:
            prior = db.scalar(select(UsageSnapshot).where(
                UsageSnapshot.account_scope == snapshot.account_scope,
                UsageSnapshot.valid.is_(True),
            ).order_by(UsageSnapshot.id.desc()).limit(1)) if snapshot.account_scope else None
            previous = db.scalar(select(UsageSnapshot).order_by(UsageSnapshot.id.desc()).limit(1))
            row = UsageSnapshot(
                account_scope=snapshot.account_scope, authenticated=snapshot.authenticated,
                valid=bool(snapshot.windows and not snapshot.error), error=snapshot.error,
                raw_response={"windows": [vars(window) for window in snapshot.windows]},
                created_at=snapshot.timestamp,
            )
            db.add(row)
            db.flush()
            if previous and previous.authenticated and not snapshot.authenticated:
                db.add(Notification(event_type="auth.expired", message="Codex ChatGPT sign-in is unavailable."))
            db.add_all([UsageWindow(snapshot_id=row.id, limit_id=w.limit_id,
                                    duration_minutes=w.duration, used_percent=w.used, resets_at=w.resets_at)
                        for w in snapshot.windows])
            if snapshot.cycle and snapshot.short.used == 0:
                self._record_full_cycle(db, snapshot, row, prior)
            cutoff = snapshot.timestamp - self.config.raw["usage"]["history_retention_days"] * 86400
            db.execute(delete(UsageSnapshot).where(UsageSnapshot.created_at < cutoff))

    def _record_full_cycle(self, db, snapshot, row, prior):
        identity = snapshot.cycle
        window = snapshot.short
        previous = db.scalar(select(UsageWindow).filter_by(
            snapshot_id=prior.id, limit_id=window.limit_id)) if prior else None
        cycle = db.scalar(select(ResetCycle).filter_by(**identity))
        if not cycle:
            latest = db.scalar(select(ResetCycle).filter_by(
                account_scope=snapshot.account_scope, window_id=window.limit_id,
            ).order_by(ResetCycle.id.desc()).limit(1))
            if latest and snapshot.timestamp < int(latest.cycle_key.rsplit(":", 1)[1]):
                return
            if previous and previous.resets_at and previous.resets_at != window.resets_at:
                if snapshot.timestamp < previous.resets_at or window.resets_at < previous.resets_at:
                    return
            db.add(ResetCycle(**identity))
        if (previous is None or previous.duration_minutes != window.duration
                or previous.used_percent <= 0 or previous.resets_at is None
                or window.resets_at <= previous.resets_at or snapshot.timestamp < previous.resets_at
                or db.scalar(select(ResetEvent.id).filter_by(**identity)) is not None):
            return
        late = snapshot.timestamp - previous.resets_at > self.interval + 30
        event = ResetEvent(**identity, snapshot_id=row.id, detected_late=late, created_at=snapshot.timestamp)
        db.add(event)
        db.flush()
        self.notify.reset(db, event, snapshot)

    async def run(self):
        delay = self.interval
        while True:
            try:
                snapshot = await self.refresh()
                delay = (min(self.retry_interval, self.interval)
                         if snapshot.error == "Codex usage unavailable or incomplete" else self.interval)
            except Exception:
                self.current = Snapshot(utcnow(), False, error="Usage storage unavailable")
                log.exception("Usage refresh failed")
                delay = min(self.retry_interval, self.interval)
            await asyncio.sleep(delay)

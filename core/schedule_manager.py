from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import re

from apscheduler.triggers.cron import CronTrigger

UTC = timezone.utc


def local_instant(naive, zone):
    # fold=0 selects the first occurrence of an ambiguous clock time.
    aware = naive.replace(tzinfo=zone, fold=0)
    if aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != naive:
        return None
    return aware.timestamp()


def _cron_weekdays(field):
    # Standard five-field cron uses Sunday=0 (or 7); APScheduler uses Monday=0.
    if not re.fullmatch(r"[0-9*/,-]+", field):
        return field
    values = set()
    for part in field.split(","):
        span, slash, increment = part.partition("/")
        step = int(increment) if slash else 1
        if span == "*":
            start, end = 0, 6
        else:
            first, dash, last = span.partition("-")
            start = int(first)
            end = int(last) if dash else (7 if slash else start)
        if not 0 <= start <= end <= 7 or step < 1:
            raise ValueError("Invalid cron weekday")
        values.update((day - 1) % 7 for day in range(start, end + 1, step))
    return ",".join(str(day) for day in sorted(values))


def _trigger(recurrence, expression):
    if recurrence in {"daily", "weekly"}:
        parts = expression.split()
        if len(parts) != (2 if recurrence == "weekly" else 1):
            raise ValueError("Use HH:MM for daily or 'mon HH:MM' for weekly")
        clock = datetime.strptime(parts[-1], "%H:%M")
        return CronTrigger(hour=clock.hour, minute=clock.minute,
                           day_of_week=parts[0] if recurrence == "weekly" else "*", timezone=UTC)
    minute, hour, day, month, weekday = expression.split()
    if day != "*" and weekday != "*":
        raise ValueError("Set either day of month or day of week to * in advanced cron")
    return CronTrigger(minute=minute, hour=hour, day=day, month=month,
                       day_of_week=_cron_weekdays(weekday), timezone=UTC)


def next_due(recurrence, expression, zone_name, after):
    zone = ZoneInfo(zone_name)
    if recurrence == "once":
        wall = datetime.fromisoformat(expression)
        if wall.tzinfo is not None:
            raise ValueError("Use a local date and time with a separate IANA timezone")
        result = local_instant(wall, zone)
        if result is None:
            raise ValueError("This date and time do not exist in the selected timezone")
        return result if result > after else None
    trigger = _trigger(recurrence, expression)
    wall = datetime.fromtimestamp(after, zone).replace(tzinfo=UTC)
    # A previous UTC instant can be in fold=1. Comparing the candidate in UTC
    # discards already executed fold=0 occurrences.
    for _ in range(250):
        candidate = trigger.get_next_fire_time(None, wall)
        if candidate is None:
            return None
        result = local_instant(candidate.replace(tzinfo=None), zone)
        if result is not None and result > after:
            return result
        wall = candidate + timedelta(seconds=1)
    raise ValueError("No valid occurrence near the requested date")


def preview(recurrence, expression, zone, after, count=5):
    result = []
    for _ in range(count):
        after = next_due(recurrence, expression, zone, after)
        if after is None:
            break
        result.append(after)
    return result

import asyncio
import time

import pytest

from core.usage_monitor import normalize
from database.models import ResetCycle
from database.repositories import rows
from test_scheduling import observe, snapshot, task_definition


def test_api_key_authentication_does_not_read_quota(runtime):
    class APIAccount:
        async def get_account(self):
            return {"account": {"type": "apiKey"}}

        async def get_rate_limits(self):
            raise AssertionError("Quota should not be requested for an API key")

    runtime.monitor.server = APIAccount()
    result = asyncio.run(runtime.monitor.refresh())
    assert not result.authenticated
    assert not result.eligible(runtime.monitor.max_age)


def test_incomplete_windows_are_invalid():
    with pytest.raises(ValueError):
        normalize({"rateLimits": {"primary": {"usedPercent": 0, "windowDurationMins": None}}})


def test_shifted_reset_timestamp_does_not_create_overlapping_cycles(runtime):
    task_definition(runtime)
    now = int(time.time())
    observe(runtime, snapshot(0, now + 6000))
    observe(runtime, snapshot(0, now + 6001))
    observe(runtime, snapshot(0, now + 6002))
    with runtime.db.transaction() as db:
        assert len(rows(db, ResetCycle)) == 1

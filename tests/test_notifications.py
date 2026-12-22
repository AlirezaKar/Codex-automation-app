import asyncio
import time

import httpx

from database.models import Delivery, Setting
from database.repositories import rows


def test_provider_failure_keeps_other_delivery_independent(runtime):
    with runtime.db.transaction(write=True) as db:
        db.add(Setting(key="runtime", value={
            "ntfy_enabled": True, "ntfy_topic": "private", "telegram_enabled": True, "telegram_chat_id": "1234",
        }))
        db.flush()
        runtime.notifications.add(db, "notification.test", "Test message")
    with runtime.db.transaction() as db:
        ids = {row.provider: row.id for row in rows(db, Delivery)}

    def mock_provider(request):
        if request.url.host == "ntfy.sh":
            assert request.headers["authorization"] == "Bearer fixture-ntfy-token"
            return httpx.Response(429, headers={"Retry-After": "90"})
        assert request.url.host == "api.telegram.org"
        assert b'"chat_id":"1234"' in request.content
        return httpx.Response(200, json={"ok": True})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock_provider)) as client:
            await asyncio.gather(*(runtime.notifications.deliver(client, item) for item in ids.values()))

    started = time.time()
    asyncio.run(run())
    with runtime.db.transaction() as db:
        ntfy = db.get(Delivery, ids["ntfy"])
        telegram = db.get(Delivery, ids["telegram"])
        assert (ntfy.status, ntfy.attempts) == ("PENDING", 1)
        assert ntfy.next_attempt_at >= started + 90
        assert (telegram.status, telegram.attempts) == ("SENT", 1)
        assert "fixture" not in ntfy.last_error

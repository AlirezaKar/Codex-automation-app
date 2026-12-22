from fastapi.testclient import TestClient

from database.models import Project
from web.app import create_app

ORIGIN = "http://127.0.0.1:8765"


class FakeServer:
    async def get_account(self):
        return {"account": {"type": "chatgpt", "email": "fake@example.invalid"}}

    async def get_rate_limits(self):
        return {"rateLimits": {"primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": None}}}

    async def get_models(self):
        return [{"model": "codex-test", "displayName": "Test Model",
                 "supportedReasoningEfforts": [{"reasoningEffort": "high"}]}]

    async def stop(self):
        pass


def test_auth_origin_csrf_pages_and_api(config):
    app = create_app(config, server=FakeServer())
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/health").status_code == 401
        assert client.get("/", follow_redirects=False).headers["location"] == "/login"
        assert client.get("/", headers={"host": "foreign.example.invalid"}).status_code == 400
        assert client.post("/login", headers={"origin": "http://foreign.example.invalid"},
                           data={"password": config.password}).status_code == 403
        assert client.post("/login", headers={"origin": ORIGIN},
                           data={"password": config.password}, follow_redirects=False).status_code == 303
        assert client.get("/api/v1/health").json() == {"status": "ok"}
        assert client.post("/api/v1/scheduler/pause").status_code == 403
        token = client.get("/api/v1/session").json()["csrf_token"]
        headers = {"x-csrf-token": token, "origin": ORIGIN}
        assert client.post("/api/v1/scheduler/pause", headers=headers).status_code == 200
        assert not client.get("/api/v1/scheduler/status").json()["enabled"]
        assert client.get("/api/v1/settings").json().get("NTFY_TOKEN") is None
        rt = app.state.runtime
        with rt.db.transaction(write=True) as db:
            db.add(Project(id="demo", name="Demo", path="D:/fake", base_branch="main"))
        task = {"project_id": "demo", "name": "Task", "prompt": "Make changes"}
        assert client.post("/api/v1/tasks", json=task, headers=headers).status_code == 201
        schedule = {**task, "recurrence": "daily", "expression": "10:00", "timezone": "UTC"}
        response = client.post("/api/v1/schedules", json=schedule, headers=headers)
        assert response.status_code == 201, response.text
        assert len(client.get("/api/v1/schedules").json()) == 1
        response = client.post("/actions/schedules", headers={"origin": ORIGIN, "hx-request": "true"},
                               data={**schedule, "csrf": token, "action": "preview", "priority": "normal"})
        assert response.status_code == 200 and '<ol class="preview">' in response.text
        assert client.post("/api/v1/reset-rules", json=task, headers=headers).status_code == 201
        workflow = {"project_id": "demo", "name": "Workflow", "steps": [{"name": "Step", "prompt": "Proceed."}]}
        assert client.post("/api/v1/workflows", json=workflow, headers=headers).status_code == 201
        assert client.post("/api/v1/prompts", json={"name": "Test", "content": "<script>bad()</script>"},
                           headers=headers).status_code == 201
        for path in ("/", "/tasks", "/tasks?edit=1", "/schedules", "/schedules?edit=1", "/reset-rules",
                     "/projects", "/workflows", "/workflows?edit=1", "/prompts", "/history", "/usage",
                     "/settings", "/notifications", "/docs", "/api/v1/openapi.json"):
            response = client.get(path)
            assert response.status_code == 200, (path, response.text)
        assert "<script>bad()</script>" not in client.get("/tasks").text


def test_remote_session_requires_secure_cookie(config):
    config.remote = "https://host.example.ts.net"
    origin = config.remote
    with TestClient(create_app(config, server=FakeServer()), base_url=origin) as client:
        response = client.post("/login", data={"password": config.password}, headers={"origin": origin})
        assert "Secure" in response.history[0].headers["set-cookie"]
        assert client.get("/").status_code == 200

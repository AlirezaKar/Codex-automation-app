import asyncio
from pathlib import Path
import subprocess
import sys
import time

from core.task_queue import Definition, make_task
from core.usage_monitor import Snapshot, Window
from database.models import Execution, Project
from database.repositories import rows


def run_test(runtime, tmp_path, monkeypatch, *, validation, change):
    async def run():
        project = tmp_path / "repo"
        project.mkdir()
        for args in (["init", "-b", "main"], ["config", "user.name", "Test User"],
                     ["config", "user.email", "test@example.invalid"]):
            subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
        (project / "original.txt").write_text("committed")
        for args in (["add", "."], ["commit", "-m", "Original"]):
            subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
        (project / "original.txt").write_text("user working change")
        # Use a sibling worktree directory and app root for this Git integration fixture.
        runtime.config.root = tmp_path / "app"
        script = ("import json; import sys; from pathlib import Path; sys.stdin.read(); "
                  "print(json.dumps({'type':'thread.started','thread_id':'82e40efe-9833-4412-9b1b-66fa7fac1d86'})); ")
        if change:
            script += "Path('automated.txt').write_text('automated change'); "
        script += "print(json.dumps({'type':'turn.completed','usage':{'input_tokens':2}}))"
        monkeypatch.setattr(runtime.executor, "command", lambda *_: [sys.executable, "-c", script])
        now = time.time()
        runtime.monitor.current = Snapshot(now, True, "test",
                                           (Window("codex/primary", 300, 10, int(now + 1000), False),))
        with runtime.db.transaction(write=True) as db:
            db.add(Project(id="test", name="Test", path=str(project), base_branch="main", config={
                "commands": [[sys.executable, "-c", f"raise SystemExit({validation})"]],
            }))
            db.flush()
            task = make_task(db, runtime.config, Definition(
                project_id="test", name="Work", prompt="test",
            ).columns(), "draft")
            runtime.scheduler.request_manual(db, task)
        identifier = runtime.scheduler.dispatch()
        assert identifier
        await runtime.executor.execute(identifier)
        with runtime.db.transaction() as db:
            execution = db.get(Execution, identifier)
        assert (project / "original.txt").read_text() == "user working change"
        assert not (project / "automated.txt").exists()
        return execution

    return asyncio.run(run())


def test_success_commits_isolated_changes(runtime, tmp_path, monkeypatch):
    execution = run_test(runtime, tmp_path, monkeypatch, validation=0, change=True)
    assert execution.status == "COMPLETED", execution.error
    assert execution.commit_hash
    assert (Path(execution.worktree) / "automated.txt").exists()


def test_no_changes_does_not_make_an_empty_commit(runtime, tmp_path, monkeypatch):
    execution = run_test(runtime, tmp_path, monkeypatch, validation=0, change=False)
    assert execution.status == "COMPLETED", execution.error
    assert execution.commit_hash is None


def test_failing_validation_retains_worktree(runtime, tmp_path, monkeypatch):
    execution = run_test(runtime, tmp_path, monkeypatch, validation=1, change=True)
    assert execution.status == "FAILED"
    assert execution.commit_hash is None
    assert (Path(execution.worktree) / "automated.txt").exists()


def test_recovery_interrupts_orphan_without_retry(runtime):
    from database.models import Task
    with runtime.db.transaction(write=True) as db:
        db.add(Project(id="test", name="Test", path="test", base_branch="main"))
        db.flush()
        task = Task(project_id="test", name="Work", execution_mode="manual", status="RUNNING")
        db.add(task)
        db.flush()
        db.add(Execution(task_id=task.id, status="RUNNING", snapshot={}))
    asyncio.run(runtime.executor.recover())
    with runtime.db.transaction() as db:
        assert rows(db, Execution)[0].status == "INTERRUPTED"
        assert rows(db, Task)[0].status == "INTERRUPTED"

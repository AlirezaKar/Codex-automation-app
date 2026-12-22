import asyncio
import json
import logging
import os
from pathlib import Path
import re
from uuid import UUID

from sqlalchemy import select

from core.processes import child_env, codex_command, release_tree, spawn, stop_tree
from core.task_queue import ACTIVE
from database.models import Execution, ExecutionEvent, GitCommit, Occurrence, Task, utcnow

log = logging.getLogger(__name__)


class Interrupted(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


class Executor:
    def __init__(self, config, db, git, monitor):
        self.config, self.db, self.git, self.monitor = config, db, git, monitor
        self.cancel_flags = {}

    def cancel(self, execution_id):
        self.cancel_flags.setdefault(execution_id, asyncio.Event()).set()

    def update(self, execution_id, **changes):
        with self.db.transaction(write=True) as db:
            execution = db.get(Execution, execution_id)
            for name, value in changes.items():
                setattr(execution, name, value)
            if "status" in changes:
                task = db.get(Task, execution.task_id)
                task.status = changes["status"]
                task.reason = changes.get("error")
                occurrence = db.scalar(select(Occurrence).filter_by(task_id=task.id))
                if occurrence:
                    occurrence.status = task.status
            return execution

    def event(self, identifier, kind, payload):
        safe = json.loads(self.config.redact(json.dumps(payload, ensure_ascii=False))) if isinstance(payload, dict) else {
            "message": self.config.redact(payload)[:64000],
        }
        with self.db.transaction(write=True) as db:
            db.add(ExecutionEvent(execution_id=identifier, event_type=kind, payload=safe))

    def command(self, options, session):
        args = [*codex_command(self.config.executable), "-a", "never",
                "-c", 'approval_policy="never"',
                "-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"',
                "-c", 'sandbox_mode="workspace-write"', "-c", 'sandbox_workspace_write.network_access=false',
                "-c", 'sandbox_workspace_write.writable_roots=[]',
                "-c", 'shell_environment_policy.inherit="core"',
                "-c", 'features.multi_agent=false', "-c", 'features.multi_agent_v2=false']
        if os.name == "nt":
            sandbox = self.config.raw["execution"].get("windows_sandbox", "mxc")
            if sandbox not in {"mxc", "elevated"}:
                raise ValueError("execution.windows_sandbox must be mxc or elevated")
            args += ["-c", f'windows.sandbox="{sandbox}"']
        args.append("exec")
        if session:
            args.append("resume")
        else:
            args += ["--sandbox", "workspace-write"]
        args.append("--ignore-user-config")
        args.append("--json")
        if options.get("model"):
            args += ["-m", options["model"]]
        if options.get("reasoning_effort"):
            args += ["-c", f'model_reasoning_effort="{options["reasoning_effort"]}"']
        return [*args, *([str(UUID(session))] if session else []), "-"]

    async def stream(self, execution_id, argv, path, *, prompt=None):
        flag = self.cancel_flags[execution_id]
        if flag.is_set():
            raise Cancelled("Cancelled by user")
        process = await spawn(
            argv, cwd=path, env=child_env(self.config), manage_tree=True,
            stdin=asyncio.subprocess.PIPE if prompt is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=4 * 1024 * 1024,
        )
        stopped = asyncio.create_task(flag.wait())
        signals = {"rate": False, "error": False}

        async def receive(reader, default):
            while line := await reader.readline():
                content = line.decode("utf-8", errors="replace").rstrip()
                if not content:
                    continue
                try:
                    parsed = json.loads(content) if prompt is not None and default == "stdout" else None
                except ValueError:
                    parsed = None
                payload = parsed if isinstance(parsed, dict) and len(line) <= 128000 else content[:64000]
                kind = str(payload.get("type", default))[:90] if isinstance(payload, dict) else default
                if kind == "thread.started":
                    try:
                        self.update(execution_id, session_id=str(UUID(payload["thread_id"])))
                    except (ValueError, KeyError, TypeError):
                        pass
                if kind in {"error", "turn.failed"} or default == "stderr":
                    signals["rate"] |= bool(re.search(
                        r"(?i)usage.limit|rate.limit|too many requests|\b429\b", content))
                if kind in {"error", "turn.failed"}:
                    signals["error"] = True
                self.event(execution_id, kind, payload)

        async def run():
            async def write_prompt():
                if prompt is not None:
                    try:
                        process.stdin.write(prompt.encode("utf-8"))
                        await process.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    finally:
                        process.stdin.close()

            async with asyncio.TaskGroup() as group:
                group.create_task(write_prompt())
                group.create_task(receive(process.stdout, "stdout"))
                group.create_task(receive(process.stderr, "stderr"))
            return await process.wait()

        output = asyncio.create_task(run())
        try:
            await asyncio.wait((output, stopped), return_when=asyncio.FIRST_COMPLETED)
            if stopped.done():
                raise Cancelled("Cancelled by user")
            code = await output
            self.update(execution_id, exit_code=code)
            if signals["rate"]:
                raise Interrupted("Codex reported a usage or rate limit")
            if code or signals["error"]:
                raise RuntimeError(f"{'Codex' if prompt is not None else 'Validation'} failed (exit {code})")
        finally:
            if not output.done() or process.returncode is None:
                await stop_tree(process)
            else:
                release_tree(process)
            output.cancel()
            stopped.cancel()
            await asyncio.gather(output, stopped, return_exceptions=True)

    def commit_message(self, execution):
        snapshot = execution.snapshot
        name = " ".join(snapshot["name"].split())
        return (f"{name}\n\nAutomated by Codex Workflow Manager\n"
                f"Task-ID: {execution.task_id:04}\nProject: {snapshot['project']['id']}\n"
                f"Execution-ID: {execution.id}")

    def complete(self, identifier, commit=None):
        with self.db.transaction(write=True) as db:
            job = db.get(Execution, identifier)
            job.status = "COMPLETED"
            job.end_time = utcnow()
            job.commit_hash = commit
            task = db.get(Task, job.task_id)
            task.status = job.status
            occurrence = db.scalar(select(Occurrence).filter_by(task_id=task.id))
            if occurrence:
                occurrence.status = job.status
            if commit:
                db.add(GitCommit(execution_id=identifier, commit_hash=commit,
                                 branch=job.branch, message=self.commit_message(job)))

    async def execute(self, identifier):
        flag = self.cancel_flags.setdefault(identifier, asyncio.Event())
        with self.db.transaction() as db:
            execution = db.get(Execution, identifier)
        snapshot = execution.snapshot
        options = snapshot["options"]
        try:
            async with asyncio.timeout(options["timeout_minutes"] * 60):
                if not execution.worktree:
                    worktree, branch, base = await self.git.create(
                        snapshot["project"], execution.task_id, identifier, snapshot["name"])
                    execution = self.update(identifier, worktree=worktree, branch=branch, base_commit=base)
                path = self.git.worktree_path(execution)
                await self.git.check_worktree(path, execution.branch, execution.base_commit)
                for index in range(execution.step, len(snapshot["steps"])):
                    if flag.is_set():
                        raise Cancelled("Cancelled by user")
                    if index != execution.step:
                        await self.monitor.refresh()
                    use = self.monitor.current
                    if not use.eligible(self.monitor.max_age) or use.account_scope != snapshot["account_scope"]:
                        raise Interrupted("ChatGPT quota or account changed between execution steps")
                    step = snapshot["steps"][index]
                    session = execution.session_id if index == execution.step else None
                    prompt = snapshot.get("resume_prompt") if session else None
                    prompt = prompt or step["prompt"]
                    context = ("Work only in this isolated repository worktree. Leave changes for the workflow "
                               "manager to validate and commit. Do not commit, push, merge, or modify Git configuration.\n\n")
                    self.event(identifier, "step.started", {"position": index + 1, "name": step["name"]})
                    await self.stream(identifier, self.command(options, session), path, prompt=context + prompt)
                    self.update(identifier, step=index + 1, session_id=None)
                if flag.is_set():
                    raise Cancelled("Cancelled by user")
                self.update(identifier, status="VALIDATING")
                for command in options["commands"]:
                    self.event(identifier, "validation.started", {"executable": Path(command[0]).name})
                    await self.stream(identifier, command, path)
                await self.git.check_worktree(path, execution.branch, execution.base_commit)
                await self.git.changed_paths(path)
                if flag.is_set():
                    raise Cancelled("Cancelled by user")
                commit = None
                if options["auto_commit"]:
                    self.update(identifier, status="COMMITTING", precommit_head=execution.base_commit)
                    commit = await self.git.commit(path, execution, self.commit_message(execution))
                self.complete(identifier, commit)
        except asyncio.CancelledError:
            self.update(identifier, status="INTERRUPTED", end_time=utcnow(), error="Application stopped")
            raise
        except Exception as exc:
            status = ("CANCELLED" if isinstance(exc, Cancelled) else "INTERRUPTED"
                      if isinstance(exc, Interrupted) else "FAILED")
            if isinstance(exc, BaseExceptionGroup):
                reason = "Execution output could not be processed"
            else:
                reason = "Execution timed out" if isinstance(exc, TimeoutError) else str(exc)
            self.update(identifier, status=status, end_time=utcnow(), error=self.config.redact(reason)[:1600])
        finally:
            self.cancel_flags.pop(identifier, None)
            self.monitor.wake.set()

    async def recover(self):
        with self.db.transaction() as db:
            active = list(db.scalars(select(Execution).where(Execution.status.in_(ACTIVE))))
        for item in active:
            if item.status == "COMMITTING" and item.precommit_head and item.worktree:
                try:
                    path = self.git.worktree_path(item)
                    head = await self.git.head(path)
                    info = await self.git.git(path, "show", "-s", "--format=%P%n%B", head)
                    parent, _, message = info.partition("\n")
                    if parent == item.precommit_head and message.strip() == self.commit_message(item).strip():
                        await self.git.check_worktree(path, item.branch, head)
                        self.complete(item.id, head)
                        continue
                except (OSError, ValueError, TimeoutError):
                    pass
            self.update(item.id, status="INTERRUPTED", end_time=utcnow(),
                        error="Previous application instance stopped during execution")

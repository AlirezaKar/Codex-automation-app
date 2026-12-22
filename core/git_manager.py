import asyncio
from pathlib import Path, PurePosixPath
import os
import re

from core.processes import child_env, spawn, stop_tree


class GitError(ValueError):
    pass


class GitManager:
    def __init__(self, config):
        self.config = config

    async def git(self, path, *args, timeout=60):
        process = await spawn(
            ["git", "-c", "core.hooksPath=" + ("NUL" if os.name == "nt" else "/dev/null"),
             "-c", "core.fsmonitor=false", "-C", str(path), *args],
            env=child_env(self.config), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        except (TimeoutError, asyncio.CancelledError):
            await stop_tree(process)
            raise
        if process.returncode:
            raise GitError(self.config.redact(stderr.decode("utf-8", "replace").strip())[:1000]
                           or f"Git {args[0]} failed")
        return stdout.decode("utf-8", "surrogateescape")

    async def inspect(self, path, base_branch):
        path = Path(path).resolve(strict=True)
        if not path.is_dir() or not Path(await self.root(path)).samefile(path):
            raise GitError("Use the root of a local Git working tree")
        if path == self.config.root.resolve() or path in self.config.root.resolve().parents:
            raise GitError("The workflow manager directory must be outside the registered repository")
        if self.config.worktrees == path or path in self.config.worktrees.parents:
            raise GitError("The automation worktree directory must be outside the registered repository")
        await self.git(path, "check-ref-format", "--branch", base_branch)
        await self.git(path, "rev-parse", "--verify", f"refs/heads/{base_branch}^{{commit}}")
        await self.git(path, "var", "GIT_AUTHOR_IDENT")
        await self.git(path, "var", "GIT_COMMITTER_IDENT")
        return path

    async def root(self, path):
        return (await self.git(path, "rev-parse", "--show-toplevel")).strip()

    async def preflight(self, path):
        for state in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                      "rebase-apply", "sequencer", "BISECT_LOG"):
            marker = Path((await self.git(path, "rev-parse", "--git-path", state)).strip())
            if (path / marker).exists():
                raise GitError("Finish the Git operation in the project before running this task")

    def worktree_path(self, execution):
        if not execution.worktree:
            raise GitError("No worktree has been created")
        path = Path(execution.worktree).resolve(strict=True)
        if not path.is_relative_to(self.config.worktrees) or path == self.config.worktrees:
            raise GitError("The recorded worktree is outside the configured worktree directory")
        return path

    async def create(self, project, task_id, execution_id, name):
        path = await self.inspect(project["path"], project["base_branch"])
        await self.preflight(path)
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:45].rstrip("-") or "task"
        branch = f"{self.config.raw['git']['branch_prefix']}task-{task_id:04}-{slug}-{execution_id}"
        target = self.config.worktrees / project["id"] / f"task-{task_id:04}-{execution_id}"
        # Never follow a redirected worktree directory out of its root.
        if target.resolve() != target or not target.resolve().is_relative_to(self.config.worktrees):
            raise GitError("Unexpected worktree path")
        target.parent.mkdir(parents=True, exist_ok=True)
        base = (await self.git(path, "rev-parse", f"refs/heads/{project['base_branch']}")).strip()
        await self.git(path, "worktree", "add", "-b", branch, str(target), base, timeout=300)
        return str(target), branch, base

    async def head(self, path):
        return (await self.git(path, "rev-parse", "HEAD")).strip()

    async def check_worktree(self, path, branch, expected_head):
        if not Path(await self.root(path)).samefile(path):
            raise GitError("Worktree root changed")
        await self.preflight(path)
        current_branch = (await self.git(path, "branch", "--show-current")).strip()
        if current_branch != branch or await self.head(path) != expected_head:
            raise GitError("Worktree HEAD or branch changed outside the workflow manager")
        if await self.git(path, "ls-files", "-u"):
            raise GitError("Worktree has unresolved conflicts")

    @staticmethod
    def restricted(name):
        for part in PurePosixPath(name.replace("\\", "/")).parts:
            part = part.casefold()
            if (part in {".git", ".ssh", ".aws", ".azure", ".gnupg", ".codex", ".netrc", ".npmrc",
                         ".pypirc", "credentials", "credentials.json", "auth.json", "id_rsa", "id_ed25519"}
                    or (part.startswith(".env") and part not in {".env.sample", ".env.example"})
                    or part.endswith((".key", ".pem", ".pfx", ".p12", ".kdbx"))):
                return True
        return False

    async def changed_paths(self, path):
        status = await self.git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
        paths = []
        for entry in status.split("\0"):
            if not entry:
                continue
            name = entry[3:]
            if any(0xDC80 <= ord(character) <= 0xDCFF for character in name):
                raise GitError("A changed filename cannot be decoded safely")
            item = path / name
            if (not item.resolve().is_relative_to(path) or item.is_symlink() or self.restricted(name)
                    or (item.is_dir() and entry[:2] != "D ")):
                raise GitError("A restricted file, symbolic link, or submodule was changed")
            paths.append(name)
        return paths

    async def commit(self, path, execution, message):
        await self.check_worktree(path, execution.branch, execution.base_commit)
        changes = await self.changed_paths(path)
        if not changes:
            return None
        await self.git(path, "add", "-A", "--", ".")
        staged = await self.git(path, "diff", "--cached", "--name-only", "-z", "--no-renames")
        if any(self.restricted(name) or name not in changes for name in staged.strip("\0").split("\0") if name):
            raise GitError("Unexpected staged changes. Worktree retained for review")
        if not staged:
            return None
        await self.git(path, "-c", "commit.gpgSign=false", "commit", "-m", message)
        return await self.head(path)

    async def diff(self, execution):
        path = self.worktree_path(execution)
        value = await self.git(path, "diff", "--no-ext-diff", "--no-textconv", execution.base_commit, "--")
        untracked = await self.git(path, "ls-files", "--others", "--exclude-standard")
        if untracked:
            value += "\nUntracked files:\n" + untracked
        return self.config.redact(value[:200000]).encode("utf-8", "replace").decode()

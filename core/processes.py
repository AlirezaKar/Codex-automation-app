import asyncio
import os
from pathlib import Path
import shutil
import signal
import subprocess


def codex_command(executable: str) -> list[str]:
    path = Path(shutil.which(executable) or executable)
    if os.name == "nt" and path.suffix.lower() in {".cmd", ".ps1", ""}:
        shim = path.with_suffix(".cmd")
        if not shim.is_file():
            shim = Path(shutil.which(f"{executable}.cmd") or str(shim))
        entry = shim.parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if entry.is_file():
            node = shim.parent / "node.exe"
            return [str(node) if node.is_file() else "node.exe", str(entry)]
    if path.suffix.lower() == ".js":
        return ["node", str(path.resolve())]
    if path.suffix.lower() in {".cmd", ".bat", ".ps1"}:
        raise ValueError("Set CODEX_EXECUTABLE to codex.exe or the npm codex.js shim")
    return [str(path)]


def child_env(config) -> dict:
    blocked = {"DASHBOARD_PASSWORD", "SESSION_SECRET", "NTFY_TOKEN", "TELEGRAM_BOT_TOKEN",
               "OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "CODEX_ACCESS_TOKEN",
               "CODEX_MANAGED_BY_NPM", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
               "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_COMMITTER_NAME",
               "GIT_COMMITTER_EMAIL", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL"}
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in blocked and not key.upper().startswith("GIT_CONFIG_KEY_")
           and not key.upper().startswith("GIT_CONFIG_VALUE_")}
    if config.env.get("CODEX_HOME"):
        env["CODEX_HOME"] = config.env["CODEX_HOME"]
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["NO_COLOR"] = "1"
    return env


async def spawn(argv, *, manage_tree=False, **kwargs):
    platform = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt" else {"start_new_session": True})
    process = await asyncio.create_subprocess_exec(*argv, **platform, **kwargs)
    if os.name == "nt" and manage_tree:
        from core.windows_jobs import ProcessJob
        try:
            process.tree_job = ProcessJob(process)
        except OSError:
            if process.returncode is None:
                await stop_tree(process)
                raise
    return process


def release_tree(process):
    if job := getattr(process, "tree_job", None):
        job.close()


async def stop_tree(process):
    if os.name == "nt":
        if getattr(process, "tree_job", None):
            release_tree(process)
        elif process.returncode is None:
            kill = await spawn(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await kill.wait()
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await process.wait()

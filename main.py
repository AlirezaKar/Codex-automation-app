import argparse
import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler
import sys

import uvicorn

from core.app_server import CodexAppServer
from core.config_manager import Config
from core.processes import codex_command
from core.usage_monitor import normalize
from core.workflow_files import read_workflow_file
from database.connection import instance_lock
from web.api import WorkflowInput, save_workflow
from web.app import create_app


async def check_codex(config):
    server = CodexAppServer(config)
    try:
        version = codex_command(config.executable)
        print(f"Codex command: {version[0]}")
        if not await server.is_authenticated():
            print("ChatGPT sign-in required. Run codex login in the scheduled Windows user profile.")
            return 1
        windows = normalize(await server.get_rate_limits())
        models = await server.get_models()
        print(json.dumps({"authentication": "chatgpt", "models": len(models),
                          "windows": [{"id": w.limit_id, "duration_minutes": w.duration,
                                       "remaining_percent": w.remaining, "resets_at": w.resets_at}
                                      for w in windows]}, indent=2))
        return 0
    except Exception as exc:
        print(f"Codex check failed: {config.redact(str(exc)) or type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        await server.stop()


def main():
    parser = argparse.ArgumentParser(description="Run the Codex Workflow Manager dashboard")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check-codex", action="store_true", help="Inspect authentication and limits without a prompt")
    modes.add_argument("--import-workflow", metavar="YAML", help="Import a workflow into the local database")
    args = parser.parse_args()
    config = Config()
    if args.check_codex:
        return asyncio.run(check_codex(config))
    if args.import_workflow:
        runtime = create_app(config).state.runtime
        with instance_lock(config.db_path.with_suffix(".lock")):
            runtime.db.migrate()
            workflow = save_workflow(runtime, WorkflowInput.model_validate(read_workflow_file(args.import_workflow)))
        print(f"Imported workflow #{workflow['id']}: {workflow['name']}")
        return 0
    config.logs.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(config.logs / "application.log", maxBytes=20 * 1024 * 1024,
                                       backupCount=4, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root_logger = logging.getLogger()
    root_logger.addHandler(file_handler)
    root_logger.setLevel(logging.INFO)
    for name in ("httpx", "httpcore", "apscheduler"):
        logging.getLogger(name).setLevel(logging.WARNING)
    server = uvicorn.Server(uvicorn.Config(
        create_app(config), host="127.0.0.1", port=config.port, workers=1,
        proxy_headers=False, access_log=False, timeout_graceful_shutdown=5,
    ))
    logging.getLogger("uvicorn.error").addHandler(file_handler)
    asyncio.run(server.serve())
    return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())

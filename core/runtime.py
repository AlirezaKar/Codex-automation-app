from contextlib import asynccontextmanager
import asyncio
from sqlalchemy import case, update

from core.app_server import CodexAppServer
from core.executor import Executor
from core.git_manager import GitManager
from core.notifications import Notifications
from core.scheduler import Scheduler
from core.telegram_commands import TelegramCommands
from core.usage_monitor import UsageMonitor
from database.connection import Database, instance_lock
from database.models import Task


class Runtime:
    def __init__(self, config, *, server=None):
        self.config = config
        self.db = Database(config.db_path)
        self.wake = asyncio.Event()
        self.git = GitManager(config)
        self.server = server or CodexAppServer(config)
        self.notifications = Notifications(config, self.db)
        self.monitor = UsageMonitor(config, self.db, self.server, self.notifications, self.wake)
        self.telegram = TelegramCommands(config, self.db, self.monitor, self.notifications)
        self.executor = Executor(config, self.db, self.git, self.monitor)
        self.scheduler = Scheduler(config, self.db, self.monitor, self.executor, self.wake)
        self.model_catalog = []

    async def models(self):
        self.model_catalog = await self.server.get_models()
        return self.model_catalog

    async def load_model_catalog(self):
        try:
            await self.models()
        except (RuntimeError, OSError, TimeoutError):
            return

    @asynccontextmanager
    async def lifespan(self):
        with instance_lock(self.config.db_path.with_suffix(".lock")):
            self.db.migrate()
            await self.executor.recover()
            with self.db.transaction(write=True) as db:
                db.execute(update(Task).where(Task.status == "QUEUED", Task.execution_mode == "manual")
                           .values(status=case((Task.resume_execution_id.is_not(None), "INTERRUPTED"), else_="PENDING"),
                                   resume_execution_id=None,
                                   reason="Application restarted. Use Run now to submit again."))
            workers = [asyncio.create_task(run()) for run in
                       (self.monitor.run, self.scheduler.run, self.notifications.run,
                        self.telegram.run, self.load_model_catalog)]
            try:
                yield
            finally:
                for worker in workers:
                    worker.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                await self.server.stop()
                self.db.engine.dispose()

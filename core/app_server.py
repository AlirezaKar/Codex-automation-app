import asyncio
import json
import logging

from core.processes import child_env, codex_command, spawn, stop_tree

log = logging.getLogger(__name__)


class AppServerError(RuntimeError):
    pass


class CodexAppServer:
    def __init__(self, config):
        self.config = config
        self.timeout = config.raw["codex"]["request_timeout_seconds"]
        self.process = None
        self.reader = None
        self.next_id = 0
        self.pending = {}
        self.notifications = asyncio.Queue(maxsize=64)
        self.lifecycle = asyncio.Lock()

    async def start(self):
        async with self.lifecycle:
            if self.process and self.process.returncode is None and not self.reader.done():
                return
            await self._stop()
            self.process = await spawn(
                [*codex_command(self.config.executable), "app-server",
                 "-c", 'forced_login_method="chatgpt"'],
                env=child_env(self.config), manage_tree=True, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                limit=4 * 1024 * 1024,
            )
            self.reader = asyncio.create_task(self._read(self.process))
            try:
                await self._request("initialize", {
                    "clientInfo": {"name": "codex_workflow_manager", "version": "1.0.0"}
                })
                await self._send({"method": "initialized"})
            except BaseException:
                await self._stop()
                raise

    async def _read(self, process):
        try:
            while line := await process.stdout.readline():
                try:
                    message = json.loads(line)
                    if not isinstance(message, dict):
                        continue
                except ValueError:
                    continue
                if "method" in message and "id" in message:
                    await self._send({"id": message["id"], "error": {
                        "code": -32601, "message": "Client request unsupported",
                    }})
                elif "id" in message and message["id"] in self.pending:
                    future = self.pending[message["id"]]
                    if not future.done():
                        if "error" in message:
                            log.debug("App Server RPC returned an error")
                            future.set_exception(AppServerError("Codex App Server rejected the request"))
                        else:
                            future.set_result(message.get("result") or {})
                elif "method" in message:
                    if self.notifications.full():
                        self.notifications.get_nowait()
                    self.notifications.put_nowait(message)
        except (OSError, ValueError):
            log.debug("App Server stream ended")
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(AppServerError("Codex App Server disconnected"))

    async def _send(self, message):
        self.process.stdin.write((json.dumps(message) + "\n").encode())
        await self.process.stdin.drain()

    async def _request(self, method, params=None):
        self.next_id += 1
        identifier = self.next_id
        future = asyncio.get_running_loop().create_future()
        self.pending[identifier] = future
        payload = {"id": identifier, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            async with asyncio.timeout(self.timeout):
                await self._send(payload)
                return await future
        finally:
            self.pending.pop(identifier, None)
            if future.done() and not future.cancelled():
                future.exception()

    async def request(self, method, params=None):
        await self.start()
        return await self._request(method, params)

    async def get_account(self):
        return await self.request("account/read", {"refreshToken": False})

    async def get_rate_limits(self):
        return await self.request("account/rateLimits/read")

    async def get_models(self):
        models = []
        cursor = None
        seen = set()
        while True:
            result = await self.request("model/list", {"limit": 100, "cursor": cursor})
            models.extend(result.get("data", []))
            cursor = result.get("nextCursor")
            if not cursor or cursor in seen:
                return models
            seen.add(cursor)

    async def is_authenticated(self):
        account = (await self.get_account()).get("account") or {}
        return account.get("type") == "chatgpt"

    async def reconnect(self):
        await self.stop()
        await self.start()

    async def _stop(self):
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
            self.reader = None
        if self.process:
            await stop_tree(self.process)
            self.process = None

    async def stop(self):
        async with self.lifecycle:
            await self._stop()

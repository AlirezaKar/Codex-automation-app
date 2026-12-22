from pathlib import Path
import os
import re
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from dotenv import dotenv_values
from pydantic import BaseModel, Field
import yaml

ROOT = Path(__file__).resolve().parents[1]


def https_origin(value: str) -> str:
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in ("", "/") or url.query or url.fragment
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", url.hostname)):
        raise ValueError("Expected an HTTPS origin without credentials or a path")
    port = url.port
    return f"https://{url.hostname.lower()}" + (f":{port}" if port and port != 443 else "")


class Settings(BaseModel):
    automation_enabled: bool = True
    ntfy_enabled: bool = False
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    telegram_enabled: bool = False
    telegram_chat_id: str = ""
    timezone: str = "UTC"
    grace_seconds: int = Field(default=300, ge=1, le=3600)
    timeout_minutes: int = Field(default=120, ge=1, le=1440)
    auto_commit: bool = True


class Config:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.raw = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
        self.env = {**dotenv_values(root / ".env"), **os.environ}
        self.version = self.env.get("APP_VERSION") or "1.1.0"
        self.password = self.env.get("DASHBOARD_PASSWORD") or ""
        self.session_secret = self.env.get("SESSION_SECRET") or ""
        remote = self.env.get("DASHBOARD_URL") or self.raw["remote_access"]["dashboard_url"]
        self.remote = https_origin(remote) if remote else None
        self.approved_ntfy = {https_origin(url) for url in self.raw["approved_ntfy_origins"]}
        self.port = int(self.raw["server"]["port"])
        self.executable = self.env.get("CODEX_EXECUTABLE") or self.raw["codex"]["executable"]
        self.db_path = root / self.raw["database"]["path"]
        self.worktrees = (root / self.raw["git"]["worktree_directory"]).resolve()
        self.logs = root / self.raw["logging"]["directory"]
        ntfy = self.raw["notifications"]["ntfy"]
        telegram = self.raw["notifications"]["telegram"]
        timezone = self.raw["application"]["timezone"]
        if timezone == "local":
            # Use explicit IANA zones for persisted clock schedules.
            from tzlocal import get_localzone_name
            timezone = get_localzone_name()
        self.defaults = Settings(
            automation_enabled=self.raw["scheduler"]["enabled"],
            ntfy_enabled=ntfy["enabled"], ntfy_server=ntfy["server_url"],
            ntfy_topic=ntfy["topic"] or "", telegram_enabled=telegram["enabled"],
            telegram_chat_id=str(telegram["chat_id"] or ""), timezone=timezone,
            grace_seconds=self.raw["scheduler"]["scheduled_misfire_grace_seconds"],
            timeout_minutes=self.raw["execution"]["timeout_minutes"],
            auto_commit=self.raw["git"]["auto_commit"],
        )

    @property
    def telegram_proxy(self) -> str | None:
        enabled = (self.env.get("TELEGRAM_USE_SYSTEM_PROXY") or "").strip().lower()
        if enabled not in {"1", "true", "yes"} or proxy_bypass("api.telegram.org"):
            return None
        proxies = getproxies()
        address = proxies.get("https") or proxies.get("all")
        if address and "://" not in address:
            address = "http://" + address
        return address

    def redact(self, value: str) -> str:
        for secret in (self.password, self.session_secret, self.env.get("NTFY_TOKEN"),
                       self.env.get("TELEGRAM_BOT_TOKEN")):
            if secret:
                value = value.replace(secret, "[redacted]")
        value = re.sub(r"(?i)(bearer\s+)[a-z0-9_.=:-]+", r"\1[redacted]", value)
        return re.sub(r"\b(?:sk-[A-Za-z0-9_-]{12,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b",
                      "[redacted]", value)

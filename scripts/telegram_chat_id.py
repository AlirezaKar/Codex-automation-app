"""Display direct-chat IDs from a dedicated Telegram bot's recent messages."""

import re
from pathlib import Path
import sys

import httpx
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config_manager import Config

config = Config()
token = config.env.get("TELEGRAM_BOT_TOKEN", "")
if not token or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
    sys.exit("Set TELEGRAM_BOT_TOKEN in .env first.")
try:
    with httpx.Client(timeout=12, trust_env=False, follow_redirects=False, proxy=config.telegram_proxy) as client:
        response = client.post(f"https://api.telegram.org/bot{token}/getUpdates",
                               json={"allowed_updates": ["message"], "limit": 50})
    if not response.is_success:
        sys.exit(f"Telegram returned HTTP {response.status_code}. Check token, webhook and polling clients.")
    chats = {}
    for update in response.json().get("result", []):
        chat = update.get("message", {}).get("chat", {})
        if chat.get("type") == "private":
            chats[chat["id"]] = chat.get("username") or chat.get("first_name") or "private chat"
    if not chats:
        sys.exit("Send /start or another direct message to the bot, then try again.")
    for identifier, name in chats.items():
        print(f"{identifier}  {name}")
except (httpx.HTTPError, ValueError):
    sys.exit("Could not retrieve Telegram updates.")

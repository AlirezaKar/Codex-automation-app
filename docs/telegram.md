# Set up the Telegram bot

1. Open a chat with the official [BotFather](https://t.me/BotFather), send `/newbot`, then choose a name and a username. Copy the bot token directly into the local `.env` as `TELEGRAM_BOT_TOKEN=...`. [BotFather guide](https://core.telegram.org/bots/tutorial#obtain-your-bot-token)
2. Open the bot's direct chat on your Telegram account and select **Start** or send `/start`.
3. From the project directory, ask Telegram for the chat ID. This command loads the token locally and prints only direct-chat IDs. Run it shortly after sending the message.

   ```powershell
   .\.venv\Scripts\python.exe scripts\telegram_chat_id.py
   ```

4. Restart the dashboard. In **Notifications**, enter your numeric chat ID, enable Telegram, save, then select **Test Telegram**. Confirm that your intended account receives the test and the delivery row reads **Sent**.

If Telegram is unreachable directly and this Windows account already uses a working system proxy, set `TELEGRAM_USE_SYSTEM_PROXY=true` in `.env` and restart the dashboard. The chat ID helper and Telegram delivery use that proxy with TLS certificate verification enabled.

Use a dedicated bot for these alerts. The dashboard sends to the configured chat only. After enabling Telegram, try `/quota`, `/reset`, `/queue`, `/workflows`, or `/workflow ID`. `/help` lists the commands. Replies contain titles and step names. Prompt bodies and execution controls stay in the dashboard. Use a bot without a webhook or another polling process. The setup helper uses `getUpdates` on demand, so a bot with an existing webhook or an active polling client may fail to show messages. Send another message and retry after resolving that integration. Rotate a leaked token through BotFather, replace the local value, and restart. [Telegram Bot API](https://core.telegram.org/bots/api#getupdates)

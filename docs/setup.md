# Set up Codex Workflow Manager on Windows

Work through these sections in order. **Overview** should show two live allowance bars before you set up notifications or remote access.

| Where | What goes there |
| --- | --- |
| Local `.env` file | Dashboard password and signing secret, notification tokens, Tailscale HTTPS URL |
| **Projects** | Local clone path, Git branch, validation commands |
| **Notifications** | ntfy server and topic, Telegram chat ID, provider switches and tests |
| Tailscale | Device login, DNS and HTTPS, network access rules |
| Windows Task Scheduler | Start the app after reboot under your Codex Windows account |

## 1. Open the dashboard and check Codex

Open PowerShell in the folder containing `main.py`:

```powershell
cd 'C:\path\to\Codex-automation-app'
codex login status
.\scripts\start.bat --check-codex
```

If Codex asks you to sign in, run `codex login` and choose **Sign in with ChatGPT**, then repeat the check. If the Python environment is missing, run `.\scripts\setup.bat` first. The Codex check reads allowance and prints the window lengths without running a job.

Open [the dashboard](http://127.0.0.1:8765). If it is offline, run `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dashboard.ps1 Start` to start it in the background. Get the dashboard password locally with `notepad .env`. Copy the value after `DASHBOARD_PASSWORD=` into the login form. Leave `SESSION_SECRET` as generated. You should see your ChatGPT allowance under **Overview → Subscription allowance**.

## 2. Register a repository and run a job

GitHub URLs belong in `git clone`. The app takes the resulting folder. Register the local clone in the dashboard.

For another repository:

1. Clone it and check its base branch with `git -C 'D:\Projects\my-project' branch --show-current`. Check the commit identity with `git -C 'D:\Projects\my-project' var GIT_AUTHOR_IDENT`. If Git reports a missing identity, set it for that clone:

   ```powershell
   git -C 'D:\Projects\my-project' config --local user.name 'Your Name'
   git -C 'D:\Projects\my-project' config --local user.email 'your-GitHub-email@example.com'
   ```
2. In **Projects → Register project**, set **Name** to a friendly label, **Project ID** to something like `my-project`, **Repository root** to `D:\Projects\my-project`, and **Base branch** to the branch you checked. Leave **Enabled** checked.
3. Enter commands that already work from that repository root in **Approved validation commands**. For a Python project with pytest, enter `[["python","-m","pytest","-q"]]`. Each inner list is one command, with the executable followed by its arguments. Use the full path to the project's `python.exe` if its dependencies live in a virtual environment. For a documentation-only repository, choose a check that reads the file you expect the task to change.
4. In **Tasks → Compose task**, select the project, write the prompt and choose **Run now**. Open **History**, click the task, and confirm the log contains validation output and the details show a commit. Successful commits go to a local `codex/task-…` branch. Review and integrate that branch through your normal Git workflow.
5. For a failed or interrupted job, **Resume session** keeps the saved Codex thread and worktree when available. **Retry in a new worktree** starts a fresh attempt. The **Schedules** page handles clock schedules. The **Reset rules** page handles allowance-triggered jobs.

## 3. Enable Telegram alerts

1. On your phone, open [BotFather](https://t.me/BotFather), send `/newbot`, choose a name and a username ending in `bot`, then copy the token it returns. Open the link to your new bot and tap **Start**. [Telegram bot tutorial](https://core.telegram.org/bots/tutorial)
2. On the Windows host, run `notepad .env` and paste the token after `TELEGRAM_BOT_TOKEN=`. Save. Run the helper below. It should print one numeric chat ID next to your Telegram name.

   ```powershell
   .\.venv\Scripts\python.exe .\scripts\telegram_chat_id.py
   ```

3. Restart the app to load the token. Open [Notifications](http://127.0.0.1:8765/notifications), paste the number into **Chat ID**, check **Enable Telegram**, and click **Save providers**, then **Test Telegram**. Look for the message in the chat and **Sent** in **Provider deliveries**.

If the helper prints no ID, send the bot a new direct message and rerun it. HTTP 401 means Telegram rejected the token. HTTP 409 can indicate a webhook or another client already receiving this bot's updates. [Telegram Bot API](https://core.telegram.org/bots/api#getupdates)

## 4. Enable ntfy alerts

1. Sign in at [ntfy.sh](https://ntfy.sh/) and use an account that can reserve a private topic. Reserve a unique topic, for example `codex-workflow-yourname`, and set access for others to **Deny all**. If your account has no topic reservations, use a hosted plan that includes them or a self-hosted ntfy server with private topic ACLs. [ntfy pricing](https://ntfy.sh/#pricing) · [ntfy access control](https://docs.ntfy.sh/config/#access-control)
2. In the ntfy web app's **Account** page, create an access token. Paste it after `NTFY_TOKEN=` in `.env`. On your phone, add the same topic in the ntfy app under that authenticated account. [ntfy phone subscription](https://docs.ntfy.sh/subscribe/phone/)
3. Restart the app. In [Notifications](http://127.0.0.1:8765/notifications), set **Approved HTTPS server** to `https://ntfy.sh` and **Private topic** to the topic name alone. Check **Enable ntfy**, save, then click **Test ntfy** and look for **Sent** and the phone notification.
4. If you use your own ntfy server, add its HTTPS origin to the `approved_ntfy_origins` list in `config.yaml` before restarting. Use exactly that origin in **Notifications**. An origin is the server address without the topic.

## 5. Open the dashboard from your phone with Tailscale

Install Tailscale on the Windows host first.

1. Open Tailscale from the Windows Start menu and sign in. Install Tailscale on your phone, sign in to the same tailnet and connect it. Run `tailscale status` on Windows and check that both devices appear. If the phone is using cellular data, leave its Tailscale VPN connected.
2. Open the [Tailscale DNS settings](https://login.tailscale.com/admin/dns). Enable **MagicDNS** and **HTTPS Certificates** if they are off. In a shared tailnet, open **Access controls** and allow only the intended users or devices to reach the Windows host on TCP 443. Existing broad rules can also grant access, so review them before testing from an unauthorized device. [Tailnet grants](https://tailscale.com/docs/features/access-control/grants/grants-explained)
3. With the dashboard running, run these on Windows:

   ```powershell
   tailscale serve --bg http://127.0.0.1:8765
   tailscale serve status
   ```

4. Copy the full HTTPS origin that **Serve** prints. In `.env`, set `DASHBOARD_URL=` to that value and restart the app. Open the HTTPS address on the phone and sign in with the same dashboard password. Use the address printed by Serve. After this works, send another Telegram or ntfy test and tap its dashboard link. Keep **Funnel** disabled. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)

A dashboard message about an unrecognized host usually means the address used in the phone browser differs from `DASHBOARD_URL`, or that the app still needs a restart.

## 6. Start the dashboard after reboot

Once the dashboard and phone login work, enable **Tailscale → Preferences → Run unattended** from the Windows system tray. Stop the foreground dashboard with **Ctrl+C** before registering the scheduled instance. Run the install script under the same Windows account that runs `codex login`, and enter that account's Windows password at the credential prompt. A Windows Hello PIN does not work for this prompt. [Tailscale unattended mode](https://tailscale.com/docs/how-to/run-unattended)

```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_scheduler.ps1 -Start
Get-ScheduledTaskInfo -TaskName CodexWorkflowManager
```

Run the installer from an administrator PowerShell window under that same user identity. For a self-hosted ntfy instance, add `-IncludeNtfy` to register both startup tasks. Use `-AllowBattery` at registration if appropriate. Leave the host awake whenever it should accept jobs. Follow the [startup guide](windows.md) to verify both tasks without rebooting and then verify access before Windows sign-in at the next reboot.

For configuration changes, wait for active jobs to finish. Restart a dashboard started by `dashboard.ps1` with `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dashboard.ps1 Restart`. For a foreground dashboard, press **Ctrl+C** and run `.\scripts\start.bat` again. For the installed scheduled task, run `Stop-ScheduledTask -TaskName CodexWorkflowManager` followed by `Start-ScheduledTask -TaskName CodexWorkflowManager`. Check [the Windows troubleshooting guide](windows.md) if startup fails.

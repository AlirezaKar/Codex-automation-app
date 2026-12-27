# Codex Workflow Manager

Run Codex prompts against local Git repositories from a private Windows dashboard. Start a task on demand, schedule it, or run it when the short-term allowance replenishes. The app uses your existing ChatGPT login in Codex.

## Preview

[Watch the walkthrough (MP4)](docs/preview/walkthrough.mp4?raw=true) to see the dashboard, task queue, schedules, and run history. The recording uses a sample repository and seeded run records.

https://github.com/user-attachments/assets/cb5bec99-7e7c-481c-bce5-cd238ff8e449

| Dashboard | Schedules | Run history |
| --- | --- | --- |
| ![Codex Workflow Manager dashboard](docs/preview/dashboard.png) | ![Scheduled weekday review for a sample project](docs/preview/schedules.png) | ![Seeded execution history for the sample project](docs/preview/history.png) |

## Run on Windows

Install **Python 3.11+**, **Git**, and the **Codex CLI**. In the Windows account that will run the dashboard, sign in with `codex login` and choose ChatGPT.

```powershell
git clone https://github.com/AlirezaKar/Codex-automation-app.git
cd Codex-automation-app
.\run.bat
```

Open [the dashboard](http://127.0.0.1:8765). On first run, the launcher creates a virtual environment, installs dependencies, and generates a dashboard password in `.env`. Open that file locally and use the value of `DASHBOARD_PASSWORD` to sign in. Keep the console open while you use the dashboard. Press **Ctrl+C** to stop it.

1. In **Projects**, register a local repository folder and its base branch. Git needs a commit identity. If the project has tests, enter their command as an argument list, such as `[["python","-m","pytest","-q"]]`.
2. In **Tasks**, select the project, write a prompt, select **Run now**, and submit.
3. In **History**, open the run to see its live log, validation output, diff, and commit. Successful changes are committed on a local worktree branch when auto-commit is enabled. Review the branch before integrating it.

Run `.\run.bat --check-codex` to check ChatGPT sign-in and live limit data. See the [complete Windows setup checklist](docs/setup.md) for private phone access, background startup, and troubleshooting.

## Telegram

[Connect a Telegram bot and private chat](docs/telegram.md), then send a command to the bot.

| Command | Result |
| --- | --- |
| `/quota` | Remaining and used percentages for each current quota window |
| `/reset` | Reported reset times in your dashboard timezone |
| `/queue` | Active and queued tasks, upcoming schedules, and enabled reset rules |
| `/workflows` | Saved workflows and their IDs |
| `/workflow 3` | Project and ordered step names for workflow 3 |
| `/help` | Command list |

Commands work in the configured private chat. Replies contain task and step titles. Use the dashboard to view prompt bodies, edit workflows, or control jobs.

## Configuration and development

- [ntfy alerts](docs/ntfy.md), [Tailscale private HTTPS](docs/tailscale.md), and [Windows Task Scheduler](docs/windows.md)
- [Scheduling and recovery](docs/scheduling.md) and [local API reference](http://127.0.0.1:8765/docs)
- `APP_VERSION` in `.env` tracks the installed release and appears in the API documentation. `.env.sample` lists public configuration keys. Keep the live `.env` file private.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

Built frontend assets are included. To rebuild them, run `npm.cmd ci` and `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build-assets.ps1`.

## License

[MIT](LICENSE). Bundled frontend dependencies retain their license notices in `web/static/`.

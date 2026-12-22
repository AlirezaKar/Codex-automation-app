# Run unattended with Windows Task Scheduler

1. Run setup and the application interactively once under the Windows account that owns the Codex ChatGPT login. Confirm `.\scripts\start.bat --check-codex` succeeds and that the local dashboard loads. Stop the foreground instance with **Ctrl+C** before starting the scheduled task.
2. Keep the application, its database and worktrees on storage accessible before interactive login. If a repository uses a mapped drive, switch to a persistent local drive or register it only after confirming the same path is available to the scheduled Windows user. Ensure the Windows user can read `.env`, start Git and Codex, and write to each project and the configured worktree directory. You can set absolute paths in `.env` and `config.yaml` if PATH differs under Task Scheduler.
3. Register the task from a PowerShell console under your Codex Windows account. Enter the Windows account password when prompted. Windows may require administrator authorization to register a startup task. The registered app itself runs at limited privilege.

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install_scheduler.ps1 -Start
   Get-ScheduledTaskInfo -TaskName CodexWorkflowManager
   ```

4. If you want the task to start or continue on battery, pass `-AllowBattery` when installing it. Update Windows power settings to keep the machine awake when it should accept jobs.
5. Reboot and check the dashboard before interactive login from an authorized tailnet device. Inspect `logs/application.log` if startup fails. Verify the app can read your ChatGPT rate limits, then run a small test task on a disposable repository to confirm the installed CLI's Windows sandbox is available under this Windows account.

Set `execution.windows_sandbox: mxc` in `config.yaml` on an MXC-compatible host. If MXC cannot launch and the host already has Codex’s elevated Windows sandbox provisioned, select `elevated`. The app account still runs with limited privileges. [Codex Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox)

Use `scripts\stop.bat` for the scheduled instance and `scripts\uninstall_scheduler.ps1` to remove its registration. An interrupted attempt is recorded on startup and remains available for explicit recovery.

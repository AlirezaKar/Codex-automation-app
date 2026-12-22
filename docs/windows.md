# Run the dashboard and private ntfy after a Windows reboot

## Register the tasks

1. Run setup under the Windows account that owns the Codex ChatGPT login. Confirm `.\scripts\start.bat --check-codex` succeeds and the dashboard opens. For ntfy startup, verify the existing [private server installation](ntfy.md#private-windows-server-with-tailscale) first.
2. Keep the workspace, Python environment, and repository paths on storage available before interactive sign-in. Use the same Windows account for both tasks so database, worktree and secret permissions stay intact.
3. Open an **administrator PowerShell window using that same account** and run the installer. At the local credential prompt, enter the Windows account password. A Windows Hello PIN does not work here. The installer uses the credential once for Windows Task Scheduler registration. The tasks run with limited privileges. [Windows scheduled task registration](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/register-scheduledtask)

   ```powershell
   .\scripts\install_scheduler.ps1 -IncludeNtfy
   Get-ScheduledTask -TaskName CodexWorkflowManager,CodexWorkflowManagerNtfy |
       Select-Object TaskName,State,@{n='LogonType';e={$_.Principal.LogonType}}
   ```

   Omit `-IncludeNtfy` for a dashboard-only machine. Both tasks use a boot trigger and password logon so they can run before sign-in. ntfy starts after a short delay, followed by the dashboard. Task Scheduler restarts a failed task up to five times. Pass `-AllowBattery` at registration if the tasks should start and continue on battery.

4. For private access from another device before sign-in, enable Windows unattended mode for your existing Tailscale connection. [Tailscale unattended mode](https://tailscale.com/docs/how-to/run-unattended)

   ```powershell
   tailscale set --unattended=true
   tailscale serve status
   ```

## Verify without rebooting

Wait for active Codex jobs to finish. Stop any foreground dashboard or ntfy server with **Ctrl+C** in its original console. If you have background instances, stop only those verified processes before moving to the scheduled tasks. The installer also accepts `-Start` if both ports are already free.

```powershell
Start-ScheduledTask -TaskName CodexWorkflowManagerNtfy
Start-ScheduledTask -TaskName CodexWorkflowManager
Get-ScheduledTask -TaskName CodexWorkflowManager,CodexWorkflowManagerNtfy |
    Select-Object TaskName,State
Get-ScheduledTaskInfo -TaskName CodexWorkflowManager,CodexWorkflowManagerNtfy
```

- Open [the dashboard](http://127.0.0.1:8765), sign in, and confirm **Overview** reports live Codex quota.
- Check **Notifications → Test ntfy** and confirm the outbox shows **Sent** and your subscribed phone receives it over Tailscale.
- If a task exits, review its last result and `logs/application.log` for the dashboard or `data/self-hosted-ntfy/scheduled.log` for ntfy. If Codex quota fails only from the scheduled task, verify that Git and Codex are available to the task account. Set `CODEX_EXECUTABLE` to an absolute path in `.env` if needed.

## Verify at the next reboot

Restart when no job is active. Before signing in to Windows, use an authorized tailnet device to open the existing private ntfy HTTPS address and, if configured, the dashboard's private HTTPS address. After signing in, run the task queries above. Check that their **LastRunTime** values are after the reboot time and both tasks are **Running**.

The dashboard uses the Windows sandbox configured in `config.yaml`. Choose `mxc` on a compatible host or `elevated` where that Codex sandbox has already been provisioned. [Codex Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox)

To remove both registrations, run `.\scripts\uninstall_scheduler.ps1 -IncludeNtfy` from administrator PowerShell. Without the switch, it removes only the dashboard task.

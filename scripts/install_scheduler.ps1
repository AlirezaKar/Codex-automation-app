param(
    [switch]$AllowBattery,
    [switch]$Start
)
$ErrorActionPreference = 'Stop'
$taskName = 'CodexWorkflowManager'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
$entry = Join-Path $root 'main.py'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.bat first.' }
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    throw 'The task already exists. Update it in Task Scheduler or run uninstall_scheduler.ps1 first.'
}
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$credential = Get-Credential -UserName $user -Message 'Enter the Windows account password for unattended Codex execution.'
if (-not $credential -or $credential.UserName -ne $user) { throw "Use the same Windows account as Codex ($user)." }

$action = New-ScheduledTaskAction -Execute $python -Argument ('"{0}"' -f $entry) -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtStartup
$trigger.Delay = 'PT30S'
$params = @{
    MultipleInstances = 'IgnoreNew'
    ExecutionTimeLimit = [TimeSpan]::Zero
    RestartCount = 5
    RestartInterval = (New-TimeSpan -Minutes 1)
    StartWhenAvailable = $true
}
if ($AllowBattery) {
    $params.AllowStartIfOnBatteries = $true
    $params.DontStopIfGoingOnBatteries = $true
}
$settings = New-ScheduledTaskSettingsSet @params
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
    -User $user -Password $credential.GetNetworkCredential().Password -RunLevel Limited | Out-Null
if ($Start) { Start-ScheduledTask -TaskName $taskName }
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State

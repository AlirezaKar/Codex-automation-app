param(
    [switch]$IncludeNtfy,
    [switch]$AllowBattery,
    [switch]$Start
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
$entry = Join-Path $root 'main.py'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.bat first.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Open PowerShell as administrator under the Windows account that runs Codex.'
}

$definitions = @()
if ($IncludeNtfy) {
    $private = Join-Path $root 'data/self-hosted-ntfy'
    $config = Join-Path $private 'server.yml'
    $program = Get-ChildItem (Join-Path $root 'data/ntfy-bin') -Filter ntfy.exe -Recurse |
        Select-Object -First 1
    if (-not $program -or -not (Test-Path -LiteralPath $config)) {
        throw 'Install and verify the local ntfy instance before using -IncludeNtfy.'
    }
    $definitions += @{
        Name = 'CodexWorkflowManagerNtfy'
        Delay = 'PT15S'
        Action = New-ScheduledTaskAction -Execute $program.FullName -WorkingDirectory $private -Argument (
            'serve --config "{0}" --log-file "{1}"' -f $config, (Join-Path $private 'scheduled.log')
        )
    }
}
$definitions += @{
    Name = 'CodexWorkflowManager'
    Delay = 'PT30S'
    Action = New-ScheduledTaskAction -Execute $python -Argument ('"{0}"' -f $entry) -WorkingDirectory $root
}
foreach ($definition in $definitions) {
    if (Get-ScheduledTask -TaskName $definition.Name -ErrorAction SilentlyContinue) {
        throw "Task $($definition.Name) already exists. Review or remove its registration before installing again."
    }
}

$user = $identity.Name
$password = Read-Host "Windows password for $user (typing is hidden, use the account password)" -AsSecureString
if (-not $password -or $password.Length -eq 0) { throw 'No Windows account password was entered.' }
$credential = [PSCredential]::new($user, $password)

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
$registered = @()
try {
    foreach ($definition in $definitions) {
        $trigger = New-ScheduledTaskTrigger -AtStartup
        $trigger.Delay = $definition.Delay
        Register-ScheduledTask -TaskName $definition.Name -Action $definition.Action -Trigger $trigger -Settings $settings `
            -User $user -Password $credential.GetNetworkCredential().Password -RunLevel Limited | Out-Null
        $registered += $definition.Name
    }
}
catch {
    foreach ($name in $registered) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
    }
    throw
}
finally {
    Remove-Variable credential,password -ErrorAction SilentlyContinue
}
if ($Start) {
    foreach ($name in $registered) {
        Start-ScheduledTask -TaskName $name
    }
}
Get-ScheduledTask -TaskName $registered | Select-Object TaskName, State

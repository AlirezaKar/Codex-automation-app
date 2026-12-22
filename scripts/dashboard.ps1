param(
    [ValidateSet('Start', 'Stop', 'Restart', 'Status')]
    [string]$Action = 'Status'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$entry = Join-Path $root 'main.py'
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.bat first.' }

Push-Location $root
try {
    $port = & $python -c 'from core.config_manager import Config; print(Config().port)'
    if ($LASTEXITCODE -ne 0) { throw 'Could not load config.yaml and .env.' }
    $origin = "http://127.0.0.1:$port"
    $listener = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($listener) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        $expectedArgument = '"' + $entry + '"'
        $managed = $process.Name -eq 'python.exe' -and
            ([string]$process.CommandLine).TrimEnd().EndsWith($expectedArgument, [StringComparison]::OrdinalIgnoreCase)
        if ($Action -in @('Start', 'Status')) {
            Write-Output "Port $port is listening (PID $($listener.OwningProcess)). Dashboard: $origin"
            return
        }
        if (-not $managed) {
            throw "Port $port belongs to a process this script did not identify as its dashboard. Stop it through its original console or Task Scheduler."
        }
        Stop-Process -Id $listener.OwningProcess
        for ($check = 0; $check -lt 20; $check++) {
            if (-not (Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Milliseconds 250
        }
    }
    if ($Action -in @('Start', 'Restart')) {
        $logDir = Join-Path $root 'logs'
        New-Item -ItemType Directory -Path $logDir -Force | Out-Null
        $launch = Start-Process -FilePath $python -ArgumentList ('"{0}"' -f $entry) -WorkingDirectory $root `
            -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logDir 'dashboard.stdout.log') `
            -RedirectStandardError (Join-Path $logDir 'dashboard.stderr.log') -PassThru
        for ($check = 0; $check -lt 40; $check++) {
            if (Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
                Write-Output "Dashboard listening at $origin"
                return
            }
            if ($launch.HasExited) { break }
            Start-Sleep -Milliseconds 250
        }
        throw "The dashboard did not start. Check logs/dashboard.stderr.log."
    }
    Write-Output 'Dashboard is stopped.'
}
finally { Pop-Location }

param([ValidateSet('Start', 'Status')][string]$Action = 'Status')

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$private = Join-Path $root 'data/self-hosted-ntfy'
$config = Join-Path $private 'server.yml'
$listener = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort 8776 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    $process = Get-Process -Id ($listener | Select-Object -First 1).OwningProcess
    if ($process.Name -ne 'ntfy') { throw 'Another program is using local port 8776.' }
    Write-Output "ntfy is listening on 127.0.0.1:8776 (PID $($process.Id))."
    return
}
if ($Action -eq 'Status') {
    Write-Output 'ntfy is stopped.'
    return
}
if (-not (Test-Path -LiteralPath $config)) { throw 'The local ntfy configuration is missing.' }
$program = Get-ChildItem (Join-Path $root 'data/ntfy-bin') -Filter ntfy.exe -Recurse | Select-Object -First 1
if (-not $program) { throw 'The ntfy executable is missing.' }
$launch = Start-Process -FilePath $program.FullName -ArgumentList ('serve --config "{0}"' -f $config) `
    -WorkingDirectory $private -WindowStyle Hidden -RedirectStandardOutput (Join-Path $private 'server.stdout.log') `
    -RedirectStandardError (Join-Path $private 'server.stderr.log') -PassThru
for ($check = 0; $check -lt 20; $check++) {
    if ($launch.HasExited) { break }
    if (Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort 8776 -State Listen -ErrorAction SilentlyContinue) {
        Write-Output "ntfy is listening on 127.0.0.1:8776 (PID $($launch.Id))."
        return
    }
    Start-Sleep -Milliseconds 250
}
throw 'ntfy did not start. Check data/self-hosted-ntfy/server.stderr.log.'

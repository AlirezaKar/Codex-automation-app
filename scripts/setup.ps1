param([switch]$SkipInstall)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    if (-not (Test-Path -LiteralPath '.env')) {
        Copy-Item -LiteralPath '.env.sample' -Destination '.env'
    }
    $principal = [Security.Principal.WindowsIdentity]::GetCurrent()
    # Apply the DACL without requiring Windows security-audit privileges.
    $accountSid = $principal.User.Value
    $systemSid = 'S-1-5-18'
    & icacls.exe '.env' /grant:r ('*{0}:(F)' -f $accountSid) ('*{0}:(F)' -f $systemSid)
    if ($LASTEXITCODE -ne 0) { throw 'Could not grant access to the .env file.' }
    & icacls.exe '.env' /inheritance:r
    if ($LASTEXITCODE -ne 0) { throw 'Could not turn off inherited permissions on .env.' }
    $acl = Get-Acl -LiteralPath '.env'
    $explicitSids = $acl.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier])
    $others = @($explicitSids | ForEach-Object { $_.IdentityReference.Value } |
        Where-Object { $_ -notin @($accountSid, $systemSid) } | Sort-Object -Unique)
    foreach ($sid in $others) {
        & icacls.exe '.env' /remove ('*{0}' -f $sid)
        if ($LASTEXITCODE -ne 0) { throw 'Could not remove a previous entry from the .env permissions.' }
    }

    if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
        & python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
    }
    $python = Join-Path $root '.venv/Scripts/python.exe'
    if (-not $SkipInstall) {
        & $python -m pip install -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    }
    @'
from pathlib import Path
import re
import secrets

path = Path(".env")
value = path.read_text(encoding="utf-8-sig")
for key, size in (("DASHBOARD_PASSWORD", 24), ("SESSION_SECRET", 48)):
    item = re.search(rf"^{key}=(.*)$", value, re.MULTILINE)
    if not item:
        value += f"\n{key}={secrets.token_urlsafe(size)}\n"
    elif not item[1].strip():
        value = value[:item.start(1)] + secrets.token_urlsafe(size) + value[item.end(1):]
path.write_text(value, encoding="utf-8")
'@ | & $python -
    if ($LASTEXITCODE -ne 0) { throw 'Secret generation failed.' }
    Write-Host 'Setup complete. Open .env locally to retrieve DASHBOARD_PASSWORD.'
}
finally { Pop-Location }

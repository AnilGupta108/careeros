. "$PSScriptRoot\common.ps1"
Set-Location $Root
Write-Host "== CareerOS installer ==" -ForegroundColor Cyan

function Fail($msg) { Write-Host "`nFAILED: $msg" -ForegroundColor Red; exit 1 }

$py = Find-Python
if (-not $py) {
    Write-Host "Python 3.11+ not found."
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "Installing Python 3.12 for the current user with winget (a prompt may appear)..."
        winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
        $env:Path = [Environment]::GetEnvironmentVariable("Path","User") + ";" + [Environment]::GetEnvironmentVariable("Path","Machine")
        $py = Find-Python
    }
    if (-not $py) { Fail "Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this installer again." }
}
Write-Host "Using Python: $($py -join ' ')"

if (-not (Test-Path $VenvPy)) {
    Write-Host "Creating virtual environment..."
    $extra = @($py | Select-Object -Skip 1)
    & $py[0] @extra -m venv (Join-Path $Root ".venv")
    if (-not (Test-Path $VenvPy)) { Fail "Could not create .venv." }
}

Write-Host "Installing dependencies (first run takes a minute)..."
& $VenvPy -m pip install --upgrade pip --quiet
& $VenvPy -m pip install -e $Root --quiet
if ($LASTEXITCODE -ne 0) { Fail "pip install failed. Check your internet connection and retry." }

New-Item -ItemType Directory -Force (Join-Path $Root "data") | Out-Null

Write-Host "Starting CareerOS for a health check..."
& "$PSScriptRoot\start.ps1" -NoBrowser
if (-not (Test-Health)) { Fail "App did not become healthy. See data\logs\server.log." }

Write-Host "`nInstalled and healthy at $Url" -ForegroundColor Green
Write-Host "Next time, double-click START-CAREEROS.bat. Create your admin account in the browser."
if (-not $env:CAREEROS_NO_BROWSER) { Start-Process $Url }

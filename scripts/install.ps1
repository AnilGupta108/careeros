# One-click setup: finds or installs Python, (re)builds the virtual environment, installs CareerOS,
# starts it, checks health and opens the browser. Safe to run again at any time; it only redoes what is needed.
param([switch]$NoBrowser, [switch]$NoShortcut)
. "$PSScriptRoot\common.ps1"
$ErrorActionPreference = "Continue"
Set-Location $Root

$logs = Join-Path $Root "data\logs"
New-Item -ItemType Directory -Force $logs | Out-Null
try { Start-Transcript -Path (Join-Path $logs "setup.log") -Force | Out-Null } catch {}

function Step($n, $msg) { Write-Host "`n[$n/6] $msg" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "      $msg" -ForegroundColor Green }
function Fail($msg) {
    Write-Host "`nSETUP FAILED: $msg" -ForegroundColor Red
    Write-Host "Full log: data\logs\setup.log"
    try { Stop-Transcript | Out-Null } catch {}
    exit 1
}

Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  CareerOS setup  ($Root)" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan

# Files extracted from a downloaded zip are marked as "from the internet"; unblock our own scripts.
Get-ChildItem -Path $Root -Include *.ps1, *.bat -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notlike "*\.venv\*" } | Unblock-File -ErrorAction SilentlyContinue

# ---------------------------------------------------------------- 1. Python
Step 1 "Checking Python 3.11+"
$py = Find-Python
if (-not $py -and (Get-Command winget -ErrorAction SilentlyContinue)) {
    Write-Host "      Python not found. Installing Python 3.12 for this user with winget..."
    winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
    $py = Find-Python
}
if (-not $py) {
    $version = "3.12.8"
    $name = if ([Environment]::Is64BitOperatingSystem) { "python-$version-amd64.exe" } else { "python-$version.exe" }
    $installer = Join-Path $env:TEMP $name
    Write-Host "      Downloading Python $version from python.org..."
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri "https://www.python.org/ftp/python/$version/$name" -OutFile $installer -UseBasicParsing
        Write-Host "      Installing Python $version for this user (no admin rights needed)..."
        $p = Start-Process -FilePath $installer -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_launcher=1", "Include_test=0" -Wait -PassThru
        if ($p.ExitCode -ne 0) { Write-Host "      Python installer exited with code $($p.ExitCode)" -ForegroundColor Yellow }
    } catch {
        Write-Host "      Download failed: $($_.Exception.Message)" -ForegroundColor Yellow
    } finally {
        Remove-Item $installer -Force -ErrorAction SilentlyContinue
    }
    $py = Find-Python
}
if (-not $py) { Fail "Could not install Python automatically. Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run RunSetup.bat again." }
$pyExtra = @($py | Select-Object -Skip 1)
Ok ("Using Python " + (& $py[0] @pyExtra -c "import sys;print(sys.version.split()[0], '-', sys.executable)"))

# ---------------------------------------------------------------- 2. Virtual environment
Step 2 "Preparing the virtual environment (.venv)"
$venv = Join-Path $Root ".venv"
$venvOk = $false
if (Test-Path $VenvPy) {
    # A .venv copied from another PC (e.g. inside the zip) points at a Python that does not exist here.
    $probe = & $VenvPy -c "import sys,sysconfig;print(sys.version_info[0]*100+sys.version_info[1] if not sysconfig.get_config_var('Py_GIL_DISABLED') else 0)" 2>$null
    $venvOk = ($LASTEXITCODE -eq 0) -and ([int]("0" + $probe) -ge 311)
    if (-not $venvOk) { Write-Host "      Existing .venv does not work on this PC; rebuilding it." -ForegroundColor Yellow }
}
if (-not $venvOk) {
    & "$PSScriptRoot\stop.ps1" *> $null
    if (Test-Path $venv) { Remove-Item -Recurse -Force $venv -ErrorAction SilentlyContinue }
    if (Test-Path $venv) { Fail "Could not remove the old .venv folder. Close any program using it and run setup again." }
    & $py[0] @pyExtra -m venv $venv
    if (-not (Test-Path $VenvPy)) { Fail "Could not create the virtual environment." }
    Ok "Created .venv"
} else {
    Ok ".venv is ready"
}

# ---------------------------------------------------------------- 3. Dependencies
Step 3 "Installing CareerOS and its dependencies"
$stampFile = Join-Path $venv "careeros-setup.txt"
$stamp = (Get-FileHash (Join-Path $Root "pyproject.toml") -Algorithm SHA256).Hash + "|" + $Root
$current = if (Test-Path $stampFile) { (Get-Content $stampFile -Raw).Trim() } else { "" }
$imports = "import careeros, fastapi, uvicorn, httpx, cryptography, docx, pypdf, reportlab"
& $VenvPy -c $imports 2>$null
$importsOk = $LASTEXITCODE -eq 0
if ($current -eq $stamp -and $importsOk) {
    Ok "Already installed and up to date"
} else {
    if (Test-OwnServer) { & "$PSScriptRoot\stop.ps1" *> $null }
    Write-Host "      This takes 1-3 minutes on the first run..."
    & $VenvPy -m pip install --upgrade pip --quiet --disable-pip-version-check --retries 5 --timeout 60
    & $VenvPy -m pip install -e $Root --quiet --disable-pip-version-check --retries 5 --timeout 60
    if ($LASTEXITCODE -ne 0) { Fail "Installing dependencies failed. Check your internet connection (or proxy) and run setup again." }
    & $VenvPy -c $imports
    if ($LASTEXITCODE -ne 0) { Fail "Dependencies installed but CareerOS cannot be imported." }
    Set-Content -Path $stampFile -Value $stamp -Encoding ASCII
    Ok "Dependencies installed"
}

# ---------------------------------------------------------------- 4. Data folder and port
Step 4 "Preparing data folder and port"
New-Item -ItemType Directory -Force (Join-Path $Root "data") | Out-Null
if (-not (Test-OwnServer)) {
    $busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($busy) {
        $free = 8766..8799 | Where-Object { -not (Get-NetTCPConnection -LocalPort $_ -State Listen -ErrorAction SilentlyContinue) } | Select-Object -First 1
        if (-not $free) { Fail "Port $Port and 8766-8799 are all in use. Close another program and run setup again." }
        Write-Host "      Port $Port is used by another program; using port $free instead." -ForegroundColor Yellow
        Set-Content -Path $PortFile -Value $free -Encoding ASCII
        $env:CAREEROS_PORT = "$free"
        . "$PSScriptRoot\common.ps1"
        $ErrorActionPreference = "Continue"
    }
}
Ok "Data folder: $(Join-Path $Root 'data')"
Ok "Address:     $Url"

# ---------------------------------------------------------------- 5. Start
Step 5 "Starting CareerOS"
& "$PSScriptRoot\start.ps1" -NoBrowser
if (-not (Test-Health)) { Fail "CareerOS did not start. See data\logs\server.err.log" }
Ok "Healthy at $Url"

# ---------------------------------------------------------------- 6. Shortcut
Step 6 "Creating desktop shortcut"
if ($NoShortcut -or $env:CAREEROS_NO_SHORTCUT) {
    Ok "Skipped"
} else {
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $shell = New-Object -ComObject WScript.Shell
        $lnk = $shell.CreateShortcut((Join-Path $desktop "CareerOS.lnk"))
        $lnk.TargetPath = Join-Path $Root "START-CAREEROS.bat"
        $lnk.WorkingDirectory = $Root
        $lnk.Description = "Start CareerOS and open it in the browser"
        $lnk.Save()
        Ok "Desktop shortcut 'CareerOS' created"
    } catch {
        Write-Host "      Could not create a shortcut (not required): $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

Write-Host "`n==============================================" -ForegroundColor Green
Write-Host "  CareerOS is running at $Url" -ForegroundColor Green
Write-Host "==============================================" -ForegroundColor Green
Write-Host "  First time? Create your admin account in the browser."
Write-Host "  Next time:  double-click the 'CareerOS' desktop shortcut or START-CAREEROS.bat"
Write-Host "  Stop:       STOP-CAREEROS.bat      Check: HEALTH-CHECK.bat"
try { Stop-Transcript | Out-Null } catch {}
if (-not $NoBrowser -and -not $env:CAREEROS_NO_BROWSER) { Start-Process $Url }
exit 0

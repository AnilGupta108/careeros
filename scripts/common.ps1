$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$PortFile = Join-Path $Root "data\port.txt"
$Port = if ($env:CAREEROS_PORT) { [int]$env:CAREEROS_PORT }
        elseif ((Test-Path $PortFile) -and ((Get-Content $PortFile -Raw) -match '^\s*(\d{2,5})\s*$')) { [int]$Matches[1] }
        else { 8765 }
$env:CAREEROS_PORT = "$Port"
$Url = "http://127.0.0.1:$Port"
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$PidFile = Join-Path $Root "data\careeros.pid"

function Test-Health {
    try {
        $r = Invoke-WebRequest -Uri "$Url/api/health" -UseBasicParsing -TimeoutSec 3
        return $r.StatusCode -eq 200
    } catch { return $false }
}

function Test-OwnServer {
    # True only when the server recorded for THIS folder is running (another CareerOS copy may own the port).
    if (-not (Test-Path $PidFile)) { return $false }
    $id = 0
    if (-not [int]::TryParse((Get-Content $PidFile -Raw).Trim(), [ref]$id)) { return $false }
    $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
    return [bool]($proc -and $proc.Path -like "$Root*")
}

function Find-Python {
    # Returns an executable path for Python >= 3.11, or $null.
    # Prefer 3.12/3.13 (best wheel coverage), then 3.11, then anything newer. Free-threaded builds (3.13t/3.14t) are skipped.
    $candidates = @()
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { foreach ($v in "-3.12", "-3.13", "-3.11") { $candidates += ,@($py.Source, $v) } }
    foreach ($base in @("$env:LOCALAPPDATA\Programs\Python", "$env:ProgramFiles", "$env:ProgramFiles\Python")) {
        # Fresh installs are not on this window's PATH yet, so also look in the standard install folders.
        foreach ($v in "312", "313", "311") {
            $exe = Join-Path $base "Python$v\python.exe"
            if (Test-Path $exe) { $candidates += ,@($exe) }
        }
    }
    $p = Get-Command python -ErrorAction SilentlyContinue
    if ($p -and $p.Source -notlike "*WindowsApps*") { $candidates += ,@($p.Source) }
    if ($py) { $candidates += ,@($py.Source, "-3") }
    $check = "import sys,sysconfig;print(sys.version_info[0]*100+sys.version_info[1] if not sysconfig.get_config_var('Py_GIL_DISABLED') else 0)"
    foreach ($c in $candidates) {
        $exe = $c[0]; $extra = @($c | Select-Object -Skip 1)
        try {
            $v = & $exe @extra -c $check 2>$null
            if ($LASTEXITCODE -eq 0 -and [int]("0" + $v) -ge 311) { return ,@($exe) + $extra }
        } catch {}
    }
    return $null
}

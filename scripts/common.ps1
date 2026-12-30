$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Port = if ($env:CAREEROS_PORT) { [int]$env:CAREEROS_PORT } else { 8765 }
$Url = "http://127.0.0.1:$Port"
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$PidFile = Join-Path $Root "data\careeros.pid"

function Test-Health {
    try {
        $r = Invoke-WebRequest -Uri "$Url/api/health" -UseBasicParsing -TimeoutSec 3
        return $r.StatusCode -eq 200
    } catch { return $false }
}

function Find-Python {
    # Returns an executable path for Python >= 3.11, or $null.
    $candidates = @()
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { $candidates += ,@($py.Source, "-3") }
    $p = Get-Command python -ErrorAction SilentlyContinue
    if ($p -and $p.Source -notlike "*WindowsApps*") { $candidates += ,@($p.Source) }
    foreach ($c in $candidates) {
        $exe = $c[0]; $extra = @($c | Select-Object -Skip 1)
        try {
            $v = & $exe @extra -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
            if ([int]$v -ge 311) { return ,@($exe) + $extra }
        } catch {}
    }
    return $null
}

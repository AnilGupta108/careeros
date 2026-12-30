param([switch]$NoBrowser)
. "$PSScriptRoot\common.ps1"
Set-Location $Root

if (-not (Test-Path $VenvPy)) { Write-Host "Not installed. Run INSTALL-CAREEROS.bat first." -ForegroundColor Red; exit 1 }

if (Test-Health) {
    Write-Host "CareerOS is already running at $Url"
} else {
    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($listener) {
        Write-Host "Port $Port is used by another program (PID $($listener.OwningProcess)). Stop it or set CAREEROS_PORT." -ForegroundColor Red
        exit 1
    }
    $logs = Join-Path $Root "data\logs"
    New-Item -ItemType Directory -Force $logs | Out-Null
    $p = Start-Process -FilePath $VenvPy -ArgumentList "-m","careeros","serve" -WorkingDirectory $Root `
        -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logs "server.log") -RedirectStandardError (Join-Path $logs "server.err.log")
    Set-Content -Path $PidFile -Value $p.Id
    Write-Host -NoNewline "Starting"
    for ($i = 0; $i -lt 40 -and -not (Test-Health); $i++) { Start-Sleep -Milliseconds 750; Write-Host -NoNewline "." }
    Write-Host ""
    if (-not (Test-Health)) { Write-Host "Did not start. See data\logs\server.err.log" -ForegroundColor Red; exit 1 }
    Write-Host "CareerOS running at $Url" -ForegroundColor Green
}
if (-not $NoBrowser) { Start-Process $Url }

. "$PSScriptRoot\common.ps1"
if (Test-Path $PidFile) {
    $id = [int](Get-Content $PidFile)
    $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($proc -and $proc.Path -like "*$Root*") {
        # /T also targets the child Python that already exits with its parent; hide that harmless "not found" message.
        cmd /c "taskkill /PID $id /T /F >nul 2>&1"
        Start-Sleep -Milliseconds 500
        if (Test-Health) { Write-Host "CareerOS is still answering at $Url; close it manually." -ForegroundColor Yellow }
        else { Write-Host "Stopped CareerOS (PID $id)." }
    } else { Write-Host "Recorded process is not running." }
    Remove-Item $PidFile -Force
} else {
    Write-Host "No PID file. If CareerOS runs in a terminal window, close it with Ctrl+C."
}

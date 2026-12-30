. "$PSScriptRoot\common.ps1"
if (Test-Path $PidFile) {
    $id = [int](Get-Content $PidFile)
    $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($proc -and $proc.Path -like "*$Root*") {
        taskkill /PID $id /T /F | Out-Null
        Write-Host "Stopped CareerOS (PID $id)."
    } else { Write-Host "Recorded process is not running." }
    Remove-Item $PidFile -Force
} else {
    Write-Host "No PID file. If CareerOS runs in a terminal window, close it with Ctrl+C."
}

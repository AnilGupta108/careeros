. "$PSScriptRoot\common.ps1"
Write-Host "Python venv : $(if (Test-Path $VenvPy) {'ok'} else {'MISSING - run INSTALL-CAREEROS.bat'})"
Write-Host "Data folder : $(if (Test-Path (Join-Path $Root 'data')) {'ok'} else {'not created yet'})"
Write-Host "Server      : $(if (Test-Health) {"healthy at $Url"} else {'not running - use START-CAREEROS.bat'})"

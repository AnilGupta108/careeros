<#
Bulk-downloads public GitHub repositories as ZIP archives for read-only Phase 0 auditing.
Uses anonymous HTTPS (codeload.github.com) so no Git credential or sign-in prompt can appear.
No repository code, hooks, or package installs are executed.
#>
param(
    [string]$ListPath = (Join-Path $PSScriptRoot 'candidate_repos.txt'),
    [string]$Destination = (Join-Path $PSScriptRoot '..\..\.research\repos'),
    [int]$Parallel = 6
)

$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $Destination | Out-Null
$Destination = (Resolve-Path $Destination).Path
$zipDir = Join-Path $Destination '_zips'
New-Item -ItemType Directory -Force -Path $zipDir | Out-Null

$repos = Get-Content $ListPath | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('#') } | Select-Object -Unique

function Test-Present([string]$dir) {
    (Test-Path $dir) -and @(Get-ChildItem $dir -Force -ErrorAction SilentlyContinue | Where-Object Name -ne '.git').Count -gt 0
}

$pending = @($repos | Where-Object { -not (Test-Present (Join-Path $Destination ($_ -replace '/', '__'))) })
Write-Host "Repositories: $($repos.Count); already present: $($repos.Count - $pending.Count); to download: $($pending.Count)"

if ($pending.Count -gt 0) {
    $curlArgs = @('--parallel', '--parallel-max', $Parallel, '--location', '--fail', '--silent', '--show-error', '--retry', '2')
    foreach ($repo in $pending) {
        $curlArgs += @('--output', (Join-Path $zipDir (($repo -replace '/', '__') + '.zip')), "https://codeload.github.com/$repo/zip/HEAD")
    }
    & curl.exe @curlArgs
}

$results = foreach ($repo in $repos) {
    $name = $repo -replace '/', '__'
    $target = Join-Path $Destination $name
    $zip = Join-Path $zipDir "$name.zip"
    $status = 'EXISTS'; $note = ''
    if (-not (Test-Present $target)) {
        if ((Test-Path $zip) -and (Get-Item $zip).Length -gt 0) {
            if (Test-Path $target) { Remove-Item $target -Recurse -Force }
            New-Item -ItemType Directory -Path $target | Out-Null
            # Archive has one top-level folder; strip it. Long or invalid Windows paths are skipped, not fatal.
            $err = & tar.exe -xf $zip -C $target --strip-components 1 2>&1
            $status = if ($LASTEXITCODE -eq 0) { 'DOWNLOADED' } else { 'PARTIAL' }
            if ($LASTEXITCODE -ne 0) { $note = (@($err) | Select-Object -First 1) -replace '[\r\n,]', ' ' }
        } else {
            $status = 'UNAVAILABLE'; $note = 'Download failed or repository not found (HTTP 404)'
            if (Test-Path $zip) { Remove-Item $zip -Force }
        }
    }
    [pscustomobject]@{
        repository    = $repo
        status        = $status
        files         = if (Test-Path $target) { @(Get-ChildItem $target -Recurse -File -Force -ErrorAction SilentlyContinue).Count } else { 0 }
        archive_bytes = if (Test-Path $zip) { (Get-Item $zip).Length } else { '' }
        note          = $note
        retrieved_utc = (Get-Date).ToUniversalTime().ToString('o')
    }
}

$results | Export-Csv -NoTypeInformation -Encoding UTF8 (Join-Path $Destination 'pull_manifest.csv')
$results | Group-Object status | Select-Object Name, Count | Format-Table -AutoSize
$results | Where-Object status -in 'PARTIAL', 'UNAVAILABLE' | Format-Table repository, status, note -AutoSize

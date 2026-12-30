# Repository use ledger

**Updated:** 2026-12-21  
**Scope:** 179 candidates in `.research/repos/pull_manifest.csv`; 177 available folders and 2 unavailable repositories.

## Summary

| Measure | Count | Percentage | Meaning |
|---|---:|---:|---|
| Available repositories extracted | 177 / 179 | 98.9% | 168 were already present and 9 were extracted in the recorded run. |
| Repositories with source files copied into CareerOS | 0 / 177 | 0% | No source files from the downloaded repositories are vendored in `src/careeros`. |
| Repositories with source code adapted into CareerOS | 0 / 177 | 0% | Implementing a similar feature from observed behavior is recorded as a capability reference, not source-code reuse. |
| Repositories used as a runtime dependency | 1 / 177 | 0.56% | `python-openxml/python-docx`; installed package `python-docx` 1.2.0. This is package/API use, not copied source. |
| Repositories whose complete code was reviewed line by line | 0 / 177 | 0% | The source reviews were focused samples; see the audit reports. |

The per-repository archive/extraction status is in [pull_manifest.csv](./.research/repos/pull_manifest.csv). **For every available repository in that manifest, copied-source percentage is currently 0%.** The two manifest entries marked `UNAVAILABLE` are not included in the 177-repository denominator.

## Repository-level usage exceptions

“Source copied %” means the share of a repository's source copied into CareerOS; it does not mean the share of capabilities discussed or files inspected.

| Repository | Source copied % | Source adapted % | Other use | Evidence / status |
|---|---:|---:|---|---|
| `python-openxml/python-docx` | 0% | 0% | Runtime dependency: `python-docx==1.2.0` is installed in `.venv`; `src/careeros/export.py` imports `docx.Document` and `docx.shared.Pt` for DOCX export. Upstream repository source is not vendored. | MIT license inspected in the downloaded snapshot; package version verified with `pip show`. Snapshot commit SHA is not recorded. |
| `Shanidhya01/Resume-Builder` | 0% | 0% | Capability reference for a structured editor; CareerOS's fact-linked builder was independently implemented. | README, LICENSE and four editor/data/ATS source files inspected. No files/assets copied; full project not reviewed. |
| `seb-krols/email_triage` | 0% | 0% | Capability reference for a user-controlled Gmail triage dashboard; no email code is integrated. | README, LICENSE and selected OAuth/API/UI source inspected. The inspected token-file approach is not reused. Full project not reviewed. |
| All other available repositories in the manifest | 0% | 0% | Some are cited as architectural or capability references in the focused reports; that does not count as source-code reuse. | No direct source copy/adaptation recorded. Per-project review status is not complete. |

The percentage of an upstream repository represented by the imported `python-docx` package is **not calculated**: it is installed from the package index, not copied file-by-file from the downloaded ZIP, and package/API usage is not a meaningful source-line percentage.

## Review and reuse are separate

- The focused reviews in [repository_audit](./docs/repository_audit/) informed design decisions, but reading or reimplementing an idea does not mean that repository code was copied.
- The resume builder and email-dashboard references above are not production integrations. The email dashboard for Gmail and Microsoft 365 remains unimplemented.
- Root-license scans cover 113 repositories, not all 177. See [license_scan.csv](./docs/repository_audit/license_scan.csv) and [attribution_and_notices.md](./docs/repository_audit/attribution_and_notices.md).
- The other 64 folders have only a root-license filename inventory and heuristic header hints; neither constitutes a license review or reuse clearance. See [unscanned_root_license_inventory.csv](./docs/repository_audit/unscanned_root_license_inventory.csv) and [unscanned_root_license_hints.csv](./docs/repository_audit/unscanned_root_license_hints.csv).
- No claim is made that 100 or more repositories have been fully audited or integrated.

## Updating this ledger

Before any future code reuse, record the repository URL, exact commit SHA, license and required notice, source file paths, modifications, and an honest percentage based on the measured source files or lines copied. Keep dependency usage, code reuse, and capability references as separate categories. Do not count unreviewed repositories as used.

## Optional root-license filename inventory command

This command only inventories common root-level license filenames for repositories absent from the current `license_scan.csv`. It does not determine legal reuse rights.

```powershell
$root = '.research\repos'
$scanned = @{}
Import-Csv 'docs\repository_audit\license_scan.csv' |
    ForEach-Object { $scanned[$_.repository] = $true }

$remaining = Import-Csv (Join-Path $root 'pull_manifest.csv') |
    Where-Object { $_.status -ne 'UNAVAILABLE' -and -not $scanned.ContainsKey($_.repository) }

$rows = foreach ($repo in $remaining) {
    $folder = Join-Path $root ($repo.repository -replace '/', '__')
    $found = Test-Path -LiteralPath $folder
    $licenseFiles = @()

    if ($found) {
        $licenseFiles = @(Get-ChildItem -LiteralPath $folder -File |
            Where-Object { $_.Name -match '^(LICENSE|LICENCE|COPYING|NOTICE|COPYRIGHT|UNLICENSE)(\..*)?$' } |
            ForEach-Object { $_.Name })
    }

    [pscustomobject]@{
        repository = $repo.repository
        status = $repo.status
        folder_found = $found
        root_license_candidates = $licenseFiles -join '; '
    }
}

$out = Join-Path $root ("unscanned_root_license_inventory_{0}.csv" -f (Get-Date -Format 'yyyyMMdd_HHmmss'))
$rows | Export-Csv -LiteralPath $out -NoTypeInformation -Encoding UTF8
"Inventoried $($rows.Count) repositories. Saved to: $out"
```
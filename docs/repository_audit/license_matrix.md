# License matrix

**Status:** Root license texts reviewed for 113 of the 177 available repositories (2026-12-21); not a legal determination. The remaining 64 have a filename inventory and heuristic header triage only; they are not license-cleared.

**Project context (2026-12-21):** CareerOS is intended for personal, non-commercial use. That intent does not remove copyright or license obligations. Public availability is not permission to copy; do not reuse code until the applicable license, notices, and any path-specific terms are reviewed. Missing or unclear terms are not assumed to permit copying. This supersedes any earlier note suggesting license restrictions only matter if the project is distributed or sold.

**Evidence:** [license_scan.csv](./license_scan.csv) (root license file, detected license, manifest-declared license, file count per repository). Source was downloaded as anonymous HEAD ZIP archives on 2026-12-21 via `scripts/research/pull_candidates.ps1`; commit SHAs are not yet recorded. Detection uses root license evidence only, so per-file headers, sub-directory licenses, dependencies, bundled assets, datasets, model weights, and trademarks still require review.

## Current classification (root license file)

| Class | Count | Repositories | Reuse position |
|---|---|---|---|
| Permissive: MIT | 44 | See `license_scan.csv` | Reusable with copyright/license notice, subject to the open-core exceptions below. |
| Permissive: Apache-2.0 | 23 | See `license_scan.csv` | Reusable with notice, NOTICE-file and change-marking obligations. |
| Permissive: BSD / PostgreSQL-style | 4 | mwilliamson/mammoth.js (BSD-2-Clause), scrapy-plugins/scrapy-playwright (BSD-3-Clause), FiloSottile/age (BSD-style), pgvector/pgvector (PostgreSQL License) | Reusable with notices; exact clause count for age still to confirm. |
| Weak copyleft | 1 | getsops/sops (MPL-2.0) | Use as an unmodified external tool; file-level copyleft applies to modified files. |
| Strong network copyleft (AGPL-3.0) | 5 | Shanupower/career-os, AienTech/dossier, akhil-dara/CVAurum, artbyjazi/simply-apply, inboxjoy/inboxjoy | Reference only. Copying would make CareerOS AGPL-3.0, including source-offer duties for network use. |
| Non-commercial / source-available | 5 | interviewcrew/codebase (PolyForm Noncommercial 1.0.0), shamiquekhan/ApplyJin (CC BY-NC 4.0), n8n-io/n8n (Sustainable Use License), inngest/inngest (SSPL 1.0), workforce-data-initiative/skills-ml (University of Chicago educational/not-for-profit terms) | Do not copy. Ideas/architecture reference only; any runtime use needs separate legal review. |
| No root license file | 9 | artlywin610/job-application-agent (package manifest says MIT, no license text), eugenpro/jobcompass, Forge-Lee/job_agent, nipunsomani/job-forager, ryankamiri/tailor-tom, sbalajir2909/autoapply, sivasankar55/CareerTrack, soyturkardaburak/ai-email-triage, TammineniTanay/JobAgent | All rights reserved by default. Do not copy. |
| Unavailable | 2 | abdulrbasit/job-hunter, romprod/application-tracker | HTTP 404; nothing to assess. |

The table above summarizes the first 91 scans. The 22 repositories in the second tranche below bring the recorded total to 113; those entries are grouped and are not included in the table's category counts.

### Remaining 64: inventory only, not cleared for reuse

On 2026-12-21, all 64 folders missing from `license_scan.csv` were checked for common root-level license filenames. All folders were present; 58 had one or more candidate filenames and 6 had none. The [filename inventory](./unscanned_root_license_inventory.csv) records the candidates. The [header-hint report](./unscanned_root_license_hints.csv) uses simple text matching only and is explicitly **not** a license determination; its matches may be incomplete or false positives. These 64 repositories remain unreviewed and unavailable for code reuse pending full license/notice review.

### Open-core and split-license exceptions (root file is not the whole story)

- **langgenius/dify:** modified Apache-2.0 with additional conditions; enterprise code under `api/enterprise` and related directories.
- **activepieces/activepieces:** MIT for most code; `packages/ee/` and other listed paths are under a separate commercial license.
- **BerriAI/litellm:** MIT except `litellm/enterprise/`, which has a separate license.
- **FlowiseAI/Flowise:** split licensing; certain listed paths are under a separate license.
- **windmill-labs/windmill:** mixed Apache-2.0, AGPLv3, and proprietary portions by path.
- **datalab-to/marker:** Apache-2.0 code, but model weights use a modified OpenRAIL-M license (free for research, personal use, and organizations under $5M funding/revenue; otherwise commercial terms).
- **kalil0321/ats-scrapers:** MIT package; README states CC0 for the hosted data snapshot and source-specific attribution obligations.

### Corrected repository links

The supplied `SkillNer/skillNer` and `TechWolf/skills-ml` URLs returned 404. GitHub search identified `AnasAito/SkillNER` (MIT) and `workforce-data-initiative/skills-ml` (non-commercial terms) as the likely intended projects; these were downloaded instead.

### Second tranche (added 2026-12-21; total scanned: 113 repositories)

| Repository | Root license | Reuse position |
|---|---|---|
| Pickle-Pixel/ApplyPilot (supplied as `Pickel-Pixel`, a typo) | AGPL-3.0 | Reference only. Full source reviewed 2026-12-21; job-URL import and cover-letter ideas re-implemented independently, no code copied (see `integration_decisions.md`). |
| Skyvern-AI/skyvern | AGPL-3.0 (root file; confirm for `ee`-style subdirectories) | Reference only. |
| pymupdf/PyMuPDF | AGPL-3.0 (commercial license offered separately) | Do not bundle; prefer permissive PDF libraries (for example pypdf) or obtain a commercial license. |
| AdrianSeth1/Auto-apply | PolyForm Noncommercial 1.0.0 | Do not copy. |
| Dharma-aaryan/Job-Agent | No license file | Do not copy. |
| feder-cr/Jobs_Applier_AI_Agent (AIHawk), jockeyvv/freefall-win11, walidboulanouar/freefall, joeyspagnoli/agentic-job-applier, python-openxml/python-docx, gotenberg/gotenberg, microsoft/presidio | MIT | Eligible after code review; Infisical is MIT at root with ISC in a manifest, and may contain enterprise-licensed paths to check. |
| apify/crawlee, puppeteer/puppeteer, SeleniumHQ/selenium, aquasecurity/trivy, unstructured-io/unstructured | Apache-2.0 | Eligible with notice obligations. |
| celery/celery, rq/rq, scrapy/scrapy | BSD | Eligible with notices. |
| ocrmypdf/OCRmyPDF | MPL-2.0 | Use unmodified as an external tool. |

Not downloadable or unresolved: `EshanBarua14/Job-Finder-Agent` returned 404 and several same-named repositories exist, so a choice from the user is needed. The following named in the list have no repository URL and were not downloaded: Ronin, Open Apply, AutoApply platform, Job Auto Apply, Job Hunter – ATS pipeline. Large infrastructure services (Redis, Grafana, Prometheus, Sentry, Qdrant, Meilisearch, Typesense, Tika) were not downloaded; they would be used as installed services rather than copied source, and their licenses are to be confirmed from official documentation.

### Combining projects

The downloaded projects cannot all be merged into one codebase. Only permissive code (MIT/Apache/BSD/PostgreSQL), excluding the open-core paths above, is eligible for adaptation into CareerOS, and each adapted file still needs attribution in `attribution_and_notices.md`. AGPL, non-commercial, source-available, and unlicensed projects are design references only.

### Earlier notes
- The `artbyjazi/simply-apply` license file identifies GNU AGPL version 3.0. `kalil0321/ats-scrapers/pyproject.toml` declares MIT for the package; its README states CC0 for the hosted snapshot and source-specific attribution obligations. Verify exact notices and third-party data rights before any reuse.
- README text reviewed for JobNavigator states MIT; JobPilot states MIT. The root license files of both were confirmed MIT by the 2026-12-21 scan.

The candidate-level scorecard is in `repository_scores.csv`; its scoring fields remain blank by design. Complete a separate license-text review for every project before classifying it for reuse.

## Reuse rules

1. Do not copy or adapt code until the exact license and all applicable notices are reviewed.
2. Prefer architectural reference or an independently implemented adapter where code reuse is unnecessary.
3. Track source URL, commit SHA, file paths, modifications, and attribution for any copied/adapted code.
4. Generate an SBOM for selected production dependencies and review transitive licenses.
5. Escalate copyleft, unknown, missing, or conflicting licensing for legal review; do not assume non-commercial use removes obligations.

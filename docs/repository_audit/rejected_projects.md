# Rejected and unavailable projects

No accessible project has been rejected on source-quality or feature grounds because source-level review has not yet occurred.

## Policy-incompatible functionality

| Candidate | Evidence | Disposition |
|---|---|---|
| `speedyapply/JobSpy` proxy-based scraping workflow | Its README explicitly advertises proxy support to bypass blocking and recommends proxy use when job-board requests are blocked/rate-limited. | Reject this workflow for CareerOS because the product specification prohibits bypassing site controls. This does not claim that all code in the repository is unsafe; do not execute or integrate its scraping behavior. |

## Unavailable at supplied URL

| Candidate | Observation | Disposition |
|---|---|---|
| `abdulrbasit/job-hunter` | GitHub public repository endpoint returned 404 on 2026-12-20 | Mark URL unavailable; do not infer private/deleted/renamed; seek an authoritative replacement only if user approves continued research. |
| `romprod/application-tracker` | GitHub public repository endpoint returned 404 on 2026-12-20 | Mark URL unavailable; do not infer private/deleted/renamed; seek an authoritative replacement only if user approves continued research. |

These 404 results are not permanent product exclusions. Do not use a similarly named project as a substitute without verifying ownership and identity. The JobSpy workflow rejection is based on policy conflict, not a security exploit finding.

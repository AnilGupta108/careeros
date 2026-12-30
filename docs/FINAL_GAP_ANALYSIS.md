# Phase 0 gap analysis

**Status:** Preliminary; evidence collection is incomplete.  
**Basis:** Supplied three-part CareerOS specification and the empty workspace inspected on 2026-12-20.

## Workspace and scope gaps

1. There was no existing CareerOS repository to audit; the user authorized using this empty workspace as the new project root.
2. The prompt references an accompanying 245-resource catalogue, but only the 2,858-line prompt attachment was available. The user authorized independent research instead.
3. Repository checks establish public URL/metadata and root-tree availability for the accessible candidates. Six README bodies, two focused source/config reviews, one focused test-file review, and a 12-repository commit/issue spot-check are recorded, but the complete README/license/dependency/test/release/security/Windows/resource audit is still incomplete.
4. An initial tranche of 13 resources has partial official-source evidence recorded in `integrations/resource_catalogue.csv`; none yet meets all required fields, and the 200-resource threshold is not met.
5. No system functionality exists yet, so all runtime, security, scale, accessibility, and deployment acceptance criteria remain unverified.

## Conflicts and resolutions

- **Phase 0 approval gate:** Prompt 1 says wait for approval before large-scale main-application changes; Prompt 3 says begin implementation after the gap analysis. Resolve conservatively: finish and present Phase 0 evidence first, then wait for approval before broad implementation.
- **Scale versus local constraints:** 100K+ records and 1M messages are targets, not demonstrated capacity. Keep the initial product a modular monolith with SQLite and one worker; introduce PostgreSQL/queues only behind tested interfaces and benchmarks.
- **Automation versus consent:** Default to approval-controlled mode. Never automate CAPTCHA, OTP/MFA, attestations, sensitive questions, or uncertain submissions.
- **200 integrations versus maintainability:** Catalogue resources separately from installed adapters; activate only tested, authorized providers. Never equate catalogue entries with working integrations.

## Priority gaps and order

| Priority | Gap / deliverable | Depends on | Acceptance evidence | Estimated complexity | Risk |
|---|---|---|---|---|---|
| P0 | Finish candidate repository source/license/security audit | None | Evidence-backed records for every accessible project; unavailable URLs documented; scores assigned only with evidence | XL (many independent repos) | High |
| P0 | Build independently verified resource catalogue | None; source audit can proceed in parallel | At least 200 distinct dated records, official references, required fields verified or explicitly UNKNOWN | XL (200+ research entries) | High |
| P0 | Finalize and approve architecture, risk register, and scope | Both P0 research tracks | User-approved ADR, integration matrix, bounded Phase 1 requirements | M | Medium |
| P1 | Foundation and Windows installation | Approved architecture; repository initialized | Clean setup/start/health/stop and authentication tests on supported Windows | L | Medium |
| P1 | Candidate facts and resume truth controls | Foundation, evidence model, security review | Synthetic-profile tests prove every generated claim maps to verified evidence | L | High |
| P1 | Company/job registry and discovery adapters | Foundation, approved provider/source terms, workspace persistence | Normalization, provenance, expiry, dedupe, source-policy and import tests | L | High |
| P1 | Explainable matching and exclusions | Candidate facts plus normalized job requirements | Deterministic hard exclusions and explainable component scores verified by tests | M-L | Medium |
| P2 | Admin/integration marketplace | Integration catalogue/schema, auth, encrypted credential design | Search/filter persisted catalogue; masked secrets; test-connection and audit tests | L | High |
| P2 | Application/browser and communications workflows | Candidate/job/document modules, capability registry, policy approval | Mock-portal E2E, idempotency, human gates, reply/opt-out suppression, truthful outcome evidence | XL | High |
| P3 | Scale, recovery, analytics, optional cloud profile | Stable critical workflows and production-like data model | Benchmarks, failure injection, tested backup/restore/migration; publish measured limits | XL | High |

## Initial risk register

| Risk | Mitigation |
|---|---|
| Third-party site terms or anti-bot controls prohibit access | Prefer official public endpoints; adapter-specific policy and rate limits; do not bypass controls. |
| Prompt injection in webpages, documents, emails, or repositories | Keep content as data, constrain tools, separate policy from model context, require approvals, test adversarial fixtures. |
| Fabricated candidate facts or application claims | Evidence graph, provenance, post-generation validation, explicit uncertain/submitted states. |
| Secret leakage through UI/logs/prompts/backups | Encrypted storage, masked outputs, redaction tests, least-privilege scopes, protected backups. |
| Scope and integration count exceed one-person local capacity | Modular monolith, evidence-based priorities, staged approvals, low-memory default. |
| Incorrect reuse or license obligations | Verify exact license and notices before copying; prefer adapters/inspiration over copying. |
| Stale or inaccurate job data | Employer source verification, retrieval timestamps, hashes, expiry checks, source reliability. |

## Recommendation

Complete the source and resource audit, then approve a narrow Phase 1 foundation. Do not adopt or copy any candidate repository yet. The architecture in `ARCHITECTURE.md` is provisional, not a final implementation commitment.

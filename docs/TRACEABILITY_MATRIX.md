# Requirement traceability matrix

Statuses: `NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED`, `TESTED`, `VERIFIED`, `BLOCKED`, `DEFERRED`. `VERIFIED` requires recorded evidence.

| ID | Requirement | Spec source | Implementation / test | Status | Evidence or gap |
|---|---|---|---|---|---|
| GOV-001 | Phase-gated development and user approval before large changes | Prompt 1 §§14,19; Prompt 3 §13 | `AGENTS.md`, Phase 0 decision | IN_PROGRESS | Approval gate recorded; no application code started. |
| RES-001 | Audit all 50 product repositories and six infrastructure candidates | Prompt 1 §3 | `repository_audit/` | IN_PROGRESS | Public metadata/root tree checked; source-level audit pending. |
| RES-002 | Research 200+ resources from official sources | Prompt 2 §§1-3 | `docs/integrations/resource_catalogue.csv` | IN_PROGRESS | 13 partial records; zero fully verified against all required fields. Separate catalogue was absent; independent research authorized. |
| LIC-001 | Verify license and preserve notices before reuse | Prompts 1 §§3-4; 3 §9 | `repository_audit/license_matrix.md` | IN_PROGRESS | No code copied; full license review pending. |
| ARCH-001 | Modular monolith, local-first Windows deployment | Prompts 1 §§7,12; 3 §3 | `ARCHITECTURE.md` | IN_PROGRESS | Provisional decision only; no install test. |
| CAND-001 | Candidate profile and verified fact graph | Prompt 1 Module 1; Prompt 3 §5 | Resume import, proposed facts, evidence links, and focused tests | IN_PROGRESS | Contact, month/year date ranges, education, and projects are extracted as proposed facts; a user must verify claims before resume use. Workspace isolation and broader fact validation remain incomplete. |
| DISC-001 | Job discovery, source provenance, normalization, deduplication | Prompt 1 Modules 2-4 | Discovery adapters/tests (not implemented) | NOT_STARTED | Source policy and provider rights require audit. |
| DOC-001 | Truthful resume generation and validation | Prompt 1 Module 5; Prompt 3 §5 | Evidence-backed resume builder, validator, export-time re-validation, DOCX export, and parser tests | TESTED | Phase 2 gate test covers synthetic import → verify → truthful export, fabricated-metric rejection, and stale-fact export blocking. PDF export and parser round-trip remain incomplete. |
| APP-001 | Approval-controlled, idempotent application workflow | Prompt 1 Modules 6-7; Prompt 3 §§4-5 | Application module/E2E tests (not implemented) | NOT_STARTED | Must distinguish unverified from verified submission. |
| COM-001 | Consent-respecting email and outreach | Prompt 1 Modules 8-9; Prompt 3 §6 | Read-only mailbox metadata integration and focused tests | IN_PROGRESS | Gmail/Microsoft 365 OAuth/PKCE and metadata-only inbox pass mocked tests; no bodies, drafts, or sending. Live provider consent is unverified. |
| ADM-001 | Admin control plane for supported capabilities | Prompt 1 §6; Prompt 3 §8 | Admin API/UI tests (not implemented) | NOT_STARTED | Avoid decorative or fake controls. |
| SEC-001 | Security, privacy, workspace isolation, prompt-injection defenses | Prompt 1 §11; Prompt 3 §9 | `SECURITY_MODEL.md` and tests | IN_PROGRESS | Policy drafted; controls/tests not implemented. |
| REL-001 | Recoverable jobs, observability, backup/restore | Prompts 1 §§10,13; 3 §10 | `OPERATIONS_RUNBOOK.md` and tests | NOT_STARTED | Design only; no workers or measured SLOs. |
| SCALE-001 | Validate 100K+ capacity targets | Prompt 3 §3 | Load-test suite (not implemented) | NOT_STARTED | Targets are not performance claims. |
| UX-001 | Accessible responsive design system and real states | Prompt 1 §15; Prompt 3 §7 | `DESIGN_SYSTEM.md` | IN_PROGRESS | Principles documented; no UI exists. |
| WIN-001 | One-command Windows setup within 8 GB design budget | Prompt 1 §12; Prompt 3 §3 | Setup scripts and clean-machine tests | NOT_STARTED | Current host has 32 GB; target-machine proof pending. |

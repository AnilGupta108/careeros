# Provisional architecture

**Status:** Proposed for Phase 1 review after Phase 0 repository/resource research. The current CareerOS vertical slice is a proof of concept; this architecture has not been approved as a production baseline.

## Principles

- Local-first modular monolith; no mandatory Docker, Redis, cloud account, or local LLM.
- SQLite and one worker for the 8 GB Windows profile; isolate persistence and task interfaces to allow later PostgreSQL/distributed execution.
- Official, authorized APIs and deterministic provider adapters before browser/LLM behavior.
- Durable task state, idempotency, provenance, auditability, bounded retries, and explicit human approval for external actions.
- Integrations are optional capabilities, not a list of mandatory services.

## Candidate topology

```mermaid
flowchart LR
  UI[Web dashboard] --> API[FastAPI modular monolith]
  API --> DB[(SQLite initially)]
  API --> Q[Durable local task queue]
  Q --> W[Single background worker]
  W --> AD[Provider adapters]
  AD --> ATS[Official ATS/job endpoints]
  AD --> LLM[Configured model providers]
  AD --> MAIL[OAuth mail/calendar providers]
  W --> DOC[Document parsing and validation]
  API --> FS[Local managed document storage]
  API --> AUD[Append-only audit events]
```

The task-queue implementation is undecided. It must persist work and support recovery/idempotency without requiring Redis in the default install.

## Module dependency direction

```mermaid
flowchart TD
  UI --> API
  API --> Core[Domain and policy layer]
  Core --> Candidate[Candidate and evidence]
  Core --> Jobs[Companies, discovery, job intelligence]
  Core --> Documents[Resume/document pipeline]
  Core --> Applications[Application workflow]
  Core --> Communications[Email/outreach/interviews]
  Core --> Admin[Admin, integrations, audit]
  Jobs --> Adapters[Provider adapter interfaces]
  Documents --> Adapters
  Applications --> Adapters
  Communications --> Adapters
  Admin --> Adapters
  Core --> Persistence[Repository interfaces]
  Persistence --> SQLite[SQLite implementation]
  Persistence -. later .-> Postgres[PostgreSQL implementation]
```

Domain modules must depend on internal interfaces, not provider SDKs directly. Cross-module operations should use explicit application services/events rather than circular imports.

## Initial data model (conceptual ER)

```mermaid
erDiagram
  USER ||--o{ WORKSPACE_MEMBER : belongs
  WORKSPACE ||--o{ WORKSPACE_MEMBER : contains
  WORKSPACE ||--o{ CANDIDATE_PROFILE : owns
  CANDIDATE_PROFILE ||--o{ CANDIDATE_FACT : records
  CANDIDATE_FACT ||--o{ FACT_EVIDENCE : supported_by
  WORKSPACE ||--o{ COMPANY : tracks
  COMPANY ||--o{ JOB : publishes
  JOB ||--o{ JOB_REQUIREMENT : has
  JOB ||--o{ JOB_SCORE : evaluated_as
  CANDIDATE_PROFILE ||--o{ RESUME_VERSION : owns
  RESUME_VERSION ||--o{ RESUME_EVIDENCE : cites
  JOB ||--o{ APPLICATION : receives
  RESUME_VERSION ||--o{ APPLICATION : submitted_as
  APPLICATION ||--o{ APPLICATION_EVENT : records
  APPLICATION ||--o{ BROWSER_SESSION : may_use
  WORKSPACE ||--o{ INTEGRATION : configures
  WORKSPACE ||--o{ AUDIT_EVENT : records
```

All workspace-owned records must be scoped in backend queries and protected by database constraints. PostgreSQL row-level security is a future option, not a substitute for application-level authorization.

## Provisional technology choices

| Concern | Initial direction | Validation needed |
|---|---|---|
| API | FastAPI + Pydantic | Windows support, typing, tests, maintainability |
| UI | Next.js/React/TypeScript | Accessibility, bundle weight, responsive performance |
| Persistence | SQLite + migrations | Concurrency, backups, migration to PostgreSQL |
| Background work | Single durable local worker | Crash recovery, deduplication, graceful shutdown |
| Browser | Playwright, opt-in adapter | Site policy, browser visibility, human takeover |
| Documents | Python parsers/renderers | Formats, safe uploads, layout/text validation |
| Secrets | OS-backed or encrypted local storage | Key lifecycle, backup implications, no plaintext fallback |

No provider, queue library, or document library is selected until compatibility, license, security, and resource research is complete.

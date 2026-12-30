# Initial data dictionary

Conceptual entities only; schema and migrations are not implemented. Every workspace-owned entity must carry `workspace_id` or be reachable through a workspace-scoped parent. Secrets belong in a separate encrypted credential store.

| Entity | Purpose | Key relationships / constraints |
|---|---|---|
| User | Local identity | Unique normalized login identifier |
| Workspace | Isolation and policy boundary | Owner and membership relations |
| WorkspaceMember | User/workspace role | Unique `(workspace_id, user_id)` |
| CandidateProfile | Candidate facts and preferences | One or more per workspace; explicit active profile |
| CandidateFact | Verifiable claim | Category, claim, status, source, timestamps |
| FactEvidence | Evidence reference | FK to fact; storage object/hash; access controlled |
| Company | Employer registry | Workspace-scoped normalized domain uniqueness |
| CompanySource | Company provenance | Source URL, provider, retrieval time, content hash |
| Job | Normalized vacancy | Provider/external ID uniqueness where available; source snapshot |
| JobRequirement | Extracted requirement | Requirement type, text, mandatory flag, provenance |
| JobScore | Explainable evaluation | Versioned scoring policy and component reasons |
| ResumeVersion | Immutable document version | Content hash, profile, generation metadata |
| ResumeEvidence | Claim-to-fact mapping | FK to version and verified fact |
| Application | Job pursuit and state | Unique dedupe key; exact document versions |
| ApplicationEvent | Append-only state history | Actor, prior/next state, timestamp, evidence |
| BrowserSession | Recoverable browser work | Application FK, state, checkpoints, action audit |
| Integration | Provider definition/configuration | No plaintext credentials in ordinary config |
| Credential | Encrypted provider secret | Key version, provider, scope, rotation metadata |
| WorkerJob | Durable asynchronous operation | Idempotency key, attempts, deadline, status |
| AuditEvent | Security/admin action history | Append-only, actor, workspace, correlation ID |

Required integrity controls include foreign keys, unique constraints, indexes for workspace/status/time queries, optimistic concurrency for mutable records, soft deletion where appropriate, and immutable snapshots for submitted evidence.

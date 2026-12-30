# ADR 0001: Phase 0 scope and initial system shape

- **Status:** Proposed
- **Date:** 2026-12-20

## Context

The supplied specification requires a repository/resource audit before large-scale product implementation. The selected workspace was empty and the referenced 245-resource attachment was not present. The user authorized using this workspace as a new project and independently researching resources.

## Decision

1. Treat the current directory as a new CareerOS project, but do not build product code until Phase 0 evidence is presented and the user approves.
2. Keep the audit and specifications outside any eventual runtime source package.
3. Provisionally favor a modular monolith: Python/FastAPI backend, TypeScript web UI, SQLite for the lightweight local profile, and provider interfaces that can later support PostgreSQL and external workers.
4. Do not adopt or copy any repository based on metadata or README claims alone.
5. Default external actions to approval-controlled and require explicit evidence for successful submissions.

## Consequences

- Repository code, licenses, dependencies, and security must be audited before final selection.
- Scale targets require benchmarks and must not drive premature distributed infrastructure.
- Phase 0 can report gaps without inventing inspection results.
- This decision does not authorize credential collection or bypassing third-party controls.

## Alternatives considered

- Start coding the full platform immediately: rejected because it conflicts with the explicit Phase 0 gate and lacks scope/architecture evidence.
- Clone all 56 candidates: deferred; source inspection and relevance screening should precede cloning.
- Require Docker for local use: rejected for the initial 8 GB Windows profile.

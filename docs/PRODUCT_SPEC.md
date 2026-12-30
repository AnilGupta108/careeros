# CareerOS product specification (Phase 0 baseline)

## Product intent

CareerOS is a local-first, single-user career intelligence and application operations platform, designed so workspace isolation and later multi-user/cloud deployment can be added without coupling domain logic to providers.

## Users and constraints

- Initial user: one candidate operating on Windows 10/11.
- Default deployment: local; target hardware is 8 GB RAM; no mandatory paid service, Docker Desktop, GPU, or local LLM.
- Default language: English; default currency: INR with explicit currency support.
- Candidate data: uploaded resumes, manually verified facts, and permitted public project metadata.
- External credentials must be configured through secure local interfaces, never sent in chat.

## Core outcomes

1. Maintain an evidence-backed candidate profile and truthful resume variants.
2. Maintain a company registry and discover official, supported job postings.
3. Normalize, deduplicate, qualify, and explain job matches.
4. Prepare applications using verified facts and exact document versions.
5. Automate only supported, authorized workflows with approval gates and meaningful submission evidence.
6. Track applications, replies, interviews, offers, and analytics.
7. Operate supported integrations through an audited Admin control plane.

## Product boundaries

- Public job visibility does not imply permission to scrape or submit applications.
- An API catalogue entry does not imply a functioning integration.
- AI output is a proposal, not verified evidence or user consent.
- No CAPTCHA/MFA/legal-consent circumvention, fabricated answers, mass unsolicited outreach, or unsupported success claim.
- LLMs and cloud services are optional; deterministic logic is preferred for deterministic operations.

## Operating modes

- **Manual:** discovery and preparation may be assisted; user performs external actions.
- **Approval-controlled (default):** eligible discovery/preparation can run in background; pause before external submission or communication.
- **Configured automation:** only explicitly pre-authorized, low-risk, supported, compliant workflows; bounded by limits and auditable. Pause whenever a human judgment or protected control appears.

## Phase plan and gates

0. Audit source repositories/resources, document provenance, architecture, risks, and gaps. Gate: evidence-backed recommendations accepted by the user.
1. Foundation: local installation, authentication, persistence, migrations, health, logging, Admin shell. Gate: clean Windows setup and login.
2. Candidate facts and resume. Gate: synthetic-profile end-to-end truthful document validation.
3. Companies and job discovery. Gate: import 500 companies, provenance, source status, deduplication.
4. Explainable matching. Gate: deterministic exclusions and testable score explanations.
5. Approved ATS workflows. Gate: mock Greenhouse/Lever/Ashby scenarios and uncertain-submission states.
6. Email and outreach. Gate: reply/opt-out suppression and permission tests.
7. Interview, offer, analytics. Gate: traceable source data and user-reviewed outputs.
8. Hardening. Gate: security, accessibility, Windows, low-memory, recovery, benchmark, and backup evidence.

Phase completion is evidence-based. Roadmap scope does not promise that any provider/API permits the corresponding operation.

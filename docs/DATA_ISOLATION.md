# Per-user data isolation

CareerOS keeps one shared job catalogue, but every person's career data is private to their account.

## What is private (per user)

Profile facts and evidence, resume versions, cover letters, applications and their events, job match scores, Resume Studio builds and versions, contacts, outreach and sequences, enrichment and research runs, Copilot chat, and personal preferences (`matching.prefs`, `profile.name`, `autopilot.config`, `outreach.*`, stored in `user_settings`). Mail, GitHub and LinkedIn connections are stored in the vault under names that include the user id.

## What is shared (workspace)

Jobs, job sources, AI job analysis, schedules, the worker queue, workspace settings, AI/cloud/API keys (admin-managed), integrations, LLM usage and the audit log.

## How it is enforced

- `src/careeros/tenancy.py` holds the signed-in owner in a context variable. The HTTP middleware binds it for each request; worker jobs carry the owner that enqueued them; scheduled jobs loop over users with `tenancy.as_owner(uid)`.
- Every SQLite connection registers `current_owner()`. It raises when no owner is bound, so a query written without an owner fails instead of leaking.
- Migration 9 adds `owner_id` to personal tables. Triggers fill it from `current_owner()` on insert, refuse inserts without an owner (`job_scores`, `applications`, `user_settings` require it explicitly) and refuse changes to it.
- Queries on personal tables filter `owner_id = current_owner()`; child tables (`fact_evidence`, `application_events`, `studio_versions`) are reached only through an owned parent. Another user's ids return 404.

## Existing data

On upgrade, rows are attributed to the user named in the matching audit event (or `verified_by`, `approved_by`, `created_by`); anything without a trace goes to the first admin. Review Profile & facts after upgrading and delete facts that are not yours.

Match scores are derived data, so migration 9 drops them instead of copying them (a copy doubles the largest table on a small volume). On the first start after the upgrade, a background `rescore` job rebuilds scores for every user who has verified skills.

## Admin "View as"

Users page → **View as** shows that user's workspace read-only (writes return 403) with a banner and **Exit view**. Start and stop are recorded in the audit log (`admin.view_as.start` / `.stop`). Mailbox content stays private even then. The SQL console and Data browser remain admin-only raw tools over the whole database.

## Tests

`tests/test_isolation.py` covers authentication on every route, CSRF on every write, role checks, cross-user 404s, view-as, database guards, worker ownership, security headers and absence of secrets in responses.

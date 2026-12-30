# Operations runbook

CareerOS has a local runtime, but provider authentication and several recovery procedures remain unverified. The procedures below are required before a deployment is called usable.

For OAuth setup and the mailbox token-storage limitation, see [MAIL_SETUP.md](./MAIL_SETUP.md).
For installation and first-run instructions, see [INSTALLATION.md](./INSTALLATION.md).

## First checks

1. Confirm application, database, worker, storage, and browser health independently.
2. Inspect correlated task logs and provider identifiers; redact secrets and candidate content.
3. Check disk/RAM pressure, task age, retries, provider rate limits, and credential expiry.
4. Pause external actions before retrying uncertain application or email tasks.
5. Worker pool size: set `CAREEROS_WORKERS` (1–8, default 3 general workers; one extra worker always handles live sync and scheduling) before `careeros serve`. Queue → Workers shows each worker's state.
6. AI calls failing with "rate limit or quota": open Admin → AI & APIs, check paused models, add a fallback (Models → probe), or press "Resume paused" once the quota resets.

## Required recovery procedures

- Expired credentials: pause affected adapter, rotate through the UI, test connection, resume queued work without replaying side effects.
- Provider outage/rate limit: circuit-break, back off with jitter, preserve task state, do not switch to unconfigured providers.
- Browser failure: preserve checkpoint and screenshots, mark uncertain submissions accurately, require review before resuming.
- Queue backlog: pause low-priority work, measure oldest task and throughput, increase concurrency only within resource/provider limits.
- Database issue: stop writes, preserve files, verify backup integrity, follow tested restore/rollback procedure.
- Data incident: disable integrations, preserve audit evidence, assess scope, rotate credentials, apply retention/deletion obligations.

SLOs and recovery objectives must be measured and approved; none are currently claimed.

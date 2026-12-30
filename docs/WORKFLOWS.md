# Critical workflow contracts

These are workflow contracts; implementation status is stated per section.

## Candidate facts and resume

`uploaded -> parsed -> user_corrected -> verified -> selected_for_document -> rendered -> reparsed -> claim_checked -> saved_version`

Unverified facts may be shown for correction but cannot be represented as established candidate claims. Any unsupported generated statement blocks publication until removed or explicitly approved.

The current text importer extracts contact details, month/year employment and education ranges, and dated projects as proposed facts with source quotes. The candidate must verify facts before using them in a resume.

## Job discovery and ranking

`source_scheduled -> retrieved -> normalized -> deduplicated -> employer_verified -> analyzed -> scored -> shortlisted_or_excluded`

Store provider, source URL, retrieval time, raw-content hash, status and failure reason. Deterministic exclusions precede model-based ranking.

## Application

`prepared -> awaiting_approval -> approved -> applying -> submission_started -> submitted_unverified -> submitted_verified`

Alternative terminal/paused outcomes include `failed`, `cancelled`, `needs_human_action`, and `submission_uncertain`. Only explicit provider confirmation or meaningful evidence may produce `submitted_verified`. Replays must be idempotent.

## Email and outreach

`drafted -> reviewed -> approved -> sent_pending_confirmation -> provider_confirmed`

Track delivery/bounce separately. Stop queued follow-ups after a genuine reply, bounce, or opt-out. Never send bulk unsolicited messages by default.

The implemented mailbox slice is read-only: Gmail and Microsoft 365 OAuth/PKCE, inbox metadata, and disconnect. It does not read bodies, draft, or send messages; the workflow above remains unimplemented.

## Human intervention

Pause for CAPTCHA, OTP/MFA, legal declarations, sensitive screening, essay/video answers, uncertain eligibility, unexpected portal changes, and any action requiring personal judgment.

# Repository security review

**Status:** Preliminary inventory only; no repository has passed security review.

## Evidence gathered

- Public GitHub repository metadata and root directory listings were checked for 56 candidates without credentials.
- A `SECURITY.md`, `.env.example`, tests, or other named file in a root listing indicates only that the path exists. Contents and behavior were not reviewed.
- No candidate was cloned. No source, dependency, secret, browser, or workflow scan was run.
- No third-party code or credentials were copied into this workspace.

## Highest-priority review topics

- Credential persistence, OAuth scopes, cookie/profile handling, logs, and example environment files.
- Browser selectors/actions, submission confirmation, duplicate handling, CAPTCHA/MFA behavior, and untrusted page content.
- Scraping terms, robots policy, rate limiting, authentication boundaries, and source provenance.
- File upload/parsing, path handling, shell/subprocess use, SQL construction, and outbound requests/SSRF.
- Dependency health, lockfile provenance, abandoned packages, install scripts, test coverage, and secret scanning.
- Email send/delete/archive behavior, recipient consent, unsubscribe/suppression, and retry idempotency.

## Immediate caution

`TammineniTanay/JobAgent` has root-level artifacts including local database/workbook names, many repair/run scripts, and a large browser-application script. This is a review-priority signal only, not a conclusion that the repository is malicious or vulnerable. Inspect content before any execution.

An open issue title in `AbhishekMandapmalvi/AutoApply` mentions a Socket.IO CORS configuration concern. This is an unverified report, not a confirmed vulnerability; inspect the affected code, fix status, and exposure model before any use.

README-level review found that JobNavigator documents backups containing API keys and proxy/extension behavior, while JobSpy explicitly promotes proxies to bypass blocking. These require code/policy review; no vulnerability or provider-term violation was independently tested. CareerOS must not copy behavior that bypasses access or anti-bot controls.

Focused read-only review of Simply Apply's `guardrail.py` and tests found that skill validation uses an unbounded substring search, while related title/date/metric facts are not bound to a specific employer/role/evidence item. This is a factuality-control limitation, not a vulnerability exploit. The existing tests do not cover these cases. No tests were run.

Focused read-only review of `ats-scrapers` found an optional dependency on stealth-patched Chromium explicitly described as targeting an anti-bot manager, plus an HTTP client configuration for sites that return 406. Its robots helper treats any 4xx response as allowing all paths. These behaviors must not be used to circumvent access or anti-bot controls; the robots helper must not be adopted unchanged. This is a policy assessment, not an exploit finding.

No candidate should be executed or installed until the source, dependencies, license, and required permissions have been reviewed in an isolated environment.

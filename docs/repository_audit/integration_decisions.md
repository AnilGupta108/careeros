# Repository integration decisions

**Status:** No third-party scraper/browser library has been adopted. Small internal adapters are implemented for reviewed public job-board APIs; remaining repository integration decisions are pending.

## Provisional evaluation queue

Prioritize focused source review of:

1. `kalil0321/ats-scrapers` and `nipunsomani/job-forager` as architecture/source references only. Do not install ats-scrapers' optional `scrapers` extra or use stealth/cloud-browser/proxy paths to bypass blocks; do not adopt its robots helper unchanged. Prefer small adapters for verified official public endpoints.
2. `microsoft/playwright` as the deterministic browser foundation, with target-site policy and human approvals enforced separately.
3. `Shanupower/career-os`, `vesaias/JobNavigator`, and `NevilPatel01/JobPilot` for product architecture patterns, not direct adoption.
4. `srbhr/Resume-Matcher` and `artbyjazi/simply-apply` as resume evidence/validation references; the latter's README reports AGPL-3.0 and its focused guardrail review found substring and fact-association gaps, so do not adopt it as the sole factuality control.
5. `langchain-ai/langgraph` and `BerriAI/litellm` only if a verified workflow/model-routing need justifies their added complexity.

`speedyapply/JobSpy` is rejected for production scraping because its README explicitly promotes proxy use to bypass blocking. Its normalized job schema may be studied as a reference, but no scraper or proxy behavior is approved.

## Decision criteria

For each project, inspect README and source claims, exact license/notices, manifests/lockfiles, architecture, tests, releases/commits/issues, Windows/local behavior, memory/CPU, credential handling, browser actions, data rights, and maintenance. Score all requested criteria only after that evidence is recorded.

## Current state

- Direct dependencies: none.
- Adapted/copied repository source modules: none. CareerOS's manual resume builder is an independent implementation of a reviewed capability, not copied source.
- Architectural references: JobPilot, JobNavigator, Simply Apply, ats-scrapers (pending source verification).
- Direct dependency candidate: Playwright (not installed or enabled).
- Optional third-party adapters/plugins: none selected. Internal adapters now cover Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Remotive, Arbeitnow, Himalayas, Jobicy, Adzuna, Remote OK, and Startup Jobs; each has separate service terms and verification status.
- Rejections: JobSpy proxy-based scraping workflow; two unresolved 404 URLs unavailable at their supplied locations. Other dispositions remain pending.
- JobSpy was rechecked against its current README on 2026-12-21. It documents proxy rotation to bypass blocking; CareerOS will not add that scraper workflow or its Node port. No official Naukri/LinkedIn job-search API or permission was established here. CareerOS instead uses public employer ATS feeds and the opt-in Startup Jobs, Remote OK, Himalayas, and Adzuna APIs, within their attribution and access rules.
- New source adapters are independent implementations based on the providers' published public APIs; no JobSpy or other repository code was copied. JobSpy's MIT license does not authorize bypassing third-party access restrictions or terms.

## User-requested capability priorities (2026-12-21)

The user wants repository capabilities introduced as distinct CareerOS features, prioritizing a resume builder and an email dashboard, and selected **both Gmail and Microsoft 365** for the email feature.

### Resume builder

- Implemented in CareerOS using its verified-fact ledger, validation, versioned SQLite resume storage, and DOCX export.
- Review reference: `Shanidhya01/Resume-Builder` (MIT text inspected); its editor supports structured sections and reorder operations, while its README describes templates, ATS analysis and export options. CareerOS independently implemented a smaller evidence-linked builder; no source code or assets were copied.
- Parser alternative checked: [`wespiper/pyresume`](https://github.com/wespiper/pyresume) declares MIT and advertises local PDF/DOCX/TXT parsing plus contact/date extraction. Its root `requirements.txt` adds `pdfplumber`, `python-dateutil`, `phonenumbers`, and `chardet` alongside `python-docx`. Only the README, root license, and dependency manifest were inspected; source/tests, Windows behavior, and extraction claims were not verified. No code or dependency was adopted: the current plain-text path is covered by deterministic tests, and adding a parser dependency is not yet justified.
- Scope gap: multiple visual templates, PDF export, parser round-trip checks and advanced ATS diagnostics are not implemented.

### Email dashboard

- Candidate reference: `seb-krols/email_triage` (MIT text inspected), which presents a Gmail triage queue and user-reviewed decisions/drafts. The inspected `backend/auth.py` persists OAuth credentials to `token.json`; **do not reuse that plaintext-token pattern**.
- Current CareerOS slice: Gmail and Microsoft 365 OAuth/PKCE connect, inbox metadata listing on request, and local disconnect. Search/detail, message bodies, persistence of inbox data, archive/label/delete/draft/send, and AI classification are not implemented. Any later provider mutation or outgoing communication must require explicit user confirmation.
- OAuth sources: [Google Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes), [Google OAuth for desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app), [Microsoft Graph delegated access](https://learn.microsoft.com/en-us/graph/auth-v2-user), and [Microsoft authorization-code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow). Minimize requested scopes; bind authorization to a single-use state/PKCE flow; keep refresh tokens in the CareerOS vault, not logs or plaintext files.
- Risks/open work: mocked tests cover the integration, but provider app registration/redirect configuration, live sign-in, and consent need local end-to-end verification; the existing Fernet key is protected only by filesystem permissions, not Windows DPAPI. Do not claim provider authentication works until those live tests succeed.

### ApplyPilot (Pickle-Pixel/ApplyPilot, AGPL-3.0) — reviewed 2026-12-21

Full source supplied by the user and reviewed. **No code copied** (AGPL-3.0 would impose its network-copyleft terms on CareerOS); ideas re-implemented independently.

- **Adopted (independent implementation):**
  - *Enrich → add a job by URL*: official Greenhouse/Lever/Ashby single-job APIs (company-hosted `gh_jid` pages accepted only when the API's job URL is on the same site), then schema.org `JobPosting` JSON-LD, else paste the description (`jobimport.py`). Live 2026-12-21: GitLab job link and `careers.airbnb.com/...?gh_jid=` imported via official API; 3M (Radancy/Workday) correctly directed to paste.
  - *Cover letters*: built only from verified facts, quoted verbatim and cited, validated with the resume evidence validator (fabricated numbers/skills fail), re-validated at DOCX export and in packs; generated automatically with each prepared pack (`cover.py`). ApplyPilot instead generates with an LLM and filters afterwards.
  - Projects are now included in tailored resumes (previously ignored).
- **Rejected:** CapSolver CAPTCHA solving (anti-bot bypass); Claude Code with `--permission-mode bypassPermissions` submitting applications unattended; JobSpy scraping of LinkedIn/Indeed/Glassdoor/ZipRecruiter/Google Jobs and proxy rotation (provider terms); Workday CXS scraping (Workday served a 429 CAPTCHA page to a single request); default EEO answers that assert facts about the user (e.g. "I am not a protected veteran").
- **Deferred:** optional LLM scoring/tailoring (would need a user-supplied key and the same evidence validator), PDF export.

### Profile, social, and messaging API evidence (2026-12-21)

- LinkedIn's official policy disallows unauthorized third-party software that scrapes or automates its website. Official API access does not imply account access: most permissions require approval; member-profile reads are restricted; member posting uses the `w_member_social` product; the Invitations API is restricted to approved partners. No personal-profile write endpoint was verified. Do not promise profile-edit or connection automation without documented API support and approval; do not automate its website with Playwright.
- GitHub's official REST API documents `PATCH /user` for a narrow set of authenticated profile fields. Use user-authorized OAuth, a preview, and explicit confirmation for writes. The exact least-privilege app permissions and quotas remain to be checked.
- Gmail's `gmail.send` is a sensitive scope and `gmail.readonly` is restricted. For a desktop client, Google treats the app as a public client and recommends PKCE; OAuth verification and restricted-data security assessment may apply depending on app distribution and data handling.
- Microsoft Graph's `sendMail` documents delegated `Mail.Send`; a 202 response is acceptance, not proof of delivery. Keep send/reply actions behind explicit user approval and truthful delivery states.
- See the full evidence and source links in `../integrations/resource_catalogue.md`. These findings are research only; no provider credentials or live access were used.

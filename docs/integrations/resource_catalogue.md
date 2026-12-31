# Integration resource catalogue

**Status:** Initial research tranche plus four profile/mail API records; not the required 200-resource catalogue.  
**Verification dates:** Initial tranche 2026-12-20; profile/mail additions 2026-12-21.  
**Rule:** `UNKNOWN` means not verified from an official source. This catalogue distinguishes an API/service from an open-source tool. It does not imply the resource has been integrated or enabled.

| Resource | Type / category | Verified facts | Not established yet | CareerOS use |
|---|---|---|---|---|
| Greenhouse Job Board API | Official public API / ATS | Official docs describe public job-board retrieval. Application submission is a separate endpoint and requires the board API key using Basic authentication. | Endpoint-specific rate limits, per-employer authorization, data retention and current terms need review. | Read published jobs; do not enable submission until permission and policy are reviewed. |
| Lever Postings API | Official public API / ATS | Lever's official `postings-api` repository documents listing, filtering, retrieving postings, and a programmatic application path. | Current endpoint quotas, permissions, terms, and application-submit authorization must be verified before use. | Public listing adapter; application endpoint remains disabled pending review. |
| Ashby Job Postings API | Official public API / ATS | Official docs describe retrieval of currently published postings for a job-board name and optional compensation data. | Rate limits, authentication guarantees, data retention and terms were not established in the reviewed page. | Public job discovery. |
| ESCO Web Services API | Official public API / skills taxonomy | European Commission documentation describes an API exposing versioned ESCO classifications and linked-data concepts. | Authentication, rate limits, pricing, exact reuse terms and Windows deployment details were not verified. | Skill/occupation normalization. |
| O*NET Web Services | Authenticated API / skills taxonomy | Official docs require an `X-API-Key`; requests use GET. Docs state there is no currently imposed maximum, but give usage guidance and request clients to back off on 429. | Detailed daily guidance, data licensing/attribution, pricing, and candidate-data permissions need review. | US occupation/skills enrichment, opt-in and cached. |
| Nominatim public service | Public web endpoint / geolocation | Official policy sets a maximum of 1 request/second, requires an identifying User-Agent or Referer, attribution, caching, and tighter limits for long-running/regular scripts. ODbL attribution/share-alike obligations are noted in the policy. | Hosting alternatives, exact data-retention behavior, and suitability for bulk geocoding need review. | Low-volume location normalization only; not bulk company/job geocoding. |
| Frankfurter | Official public API / currency | Official site states no API key, no quotas, and abuse-prevention rate limiting; source is central-bank and other official rates. | Exact abuse thresholds, formal freshness guarantees, and detailed terms/license remain unverified. | Currency conversion with retrieval timestamp; not salary truth. |
| GitHub REST API | Authenticated API / developer profile | Official docs state authentication can unlock more endpoints and a higher rate limit; permissions are endpoint-specific. | Endpoint-specific quotas, scopes, commercial/terms constraints and data-retention policy need endpoint-by-endpoint review. | Authorized public project metadata only; never infer private employment information. |
| Microsoft Graph | Authenticated API / mail and calendar | Official Microsoft documentation publishes service-specific throttling limits; limits vary by service and endpoint. | Exact least-privilege scopes, consent model, mail retention, pricing and endpoint-specific throttles need review. | Optional mailbox/calendar adapter with least-privilege OAuth. |
| Google Calendar API | Authenticated API / calendar | Official Google docs publish quota/usage tiers and per-minute limits; the page records quota changes taking effect in 2026 and future tier changes. | Current project-specific quota, OAuth scopes, pricing applicability, user consent, retention, and Gmail specifics need separate verification. | Optional calendar adapter; no mailbox integration inferred from Calendar API. |
| Playwright | Open-source software / browser automation | Microsoft repository describes browser testing/automation for Chromium, Firefox and WebKit with isolated contexts and auto-wait behavior. | Exact license text, installed browser footprint, Windows runtime/memory needs and ATS-specific permissions need source review. | Deterministic browser foundation, behind explicit user approval and manual takeover. |
| OpenAI API | Authenticated API / LLM | Official developer docs describe model/API rate limits and publish model pricing; the limits depend on organization, project, model and usage tier. | Current model choice, exact budget, data controls, retention, regions and organization limits are user-configured and must be checked live. | Optional model provider; never silently enabled or assumed covered by a consumer subscription. |
| pgvector | Open-source software / vector search | Official repository documents a PostgreSQL extension and Windows build path requiring Visual Studio C++ tools. | Exact license/notice obligations, supported PostgreSQL versions and 8 GB resource profile need review. | Deferred; semantic search is not an MVP requirement. |

This tranche is intentionally partial: rows with `UNKNOWN` or outstanding questions are not treated as fully researched. Full field-level data is in `resource_catalogue.csv`.

## Profile and messaging automation assessment (2026-12-21)

The four new CSV records are still `PARTIAL`; they establish boundaries, not production access:

- **LinkedIn:** LinkedIn's [automation policy](https://www.linkedin.com/help/linkedin/answer/a1341542/) disallows unauthorized third-party software that scrapes or automates its website. Official API access is permission- and approval-dependent: [Getting API access](https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access) lists open member profile/email and `w_member_social` permissions, while the [Profile API](https://learn.microsoft.com/en-us/linkedin/shared/integrations/people/profile-api) is restricted to approved developers and limits storage to the authenticated member's data. The [Posts API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api?view=li-lms-2026-03) documents member posting via `w_member_social`; the [Invitations API](https://learn.microsoft.com/en-us/linkedin/shared/integrations/communications/invitations) says access is restricted to approved partners. No personal-profile write endpoint was verified; CareerOS must not automate LinkedIn's website, and connection requests cannot be promised without partner approval.
- **GitHub:** The [authenticated-user endpoint](https://docs.github.com/en/rest/users/users?apiVersion=2026-03-10) documents `PATCH /user` for fields such as name, company, location, bio, blog, and hireability. This is a user-authorized profile update, not permission to invent credentials or modify an account without review. Exact app permissions and rate limits remain to be verified.
- **Gmail:** Google's [scope guide](https://developers.google.com/workspace/gmail/api/auth/scopes) classifies `gmail.send` as sensitive and `gmail.readonly` as restricted; verification and security-assessment requirements depend on app and data handling. Google's [desktop OAuth guide](https://developers.google.com/identity/protocols/oauth2/native-app) treats installed desktop apps as public clients and says to use PKCE. Use least privilege and protected token storage.
- **Microsoft 365:** Microsoft Graph's [`sendMail`](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0) documents delegated `Mail.Send`; HTTP `202 Accepted` means processing was accepted, not that delivery completed. Keep sending behind explicit approval and represent the outcome truthfully.

**Design consequence:** Suggest profile edits, posts, connection requests, applications, and email as drafts. Do not execute writes until the user reviews and approves the exact action and the provider has authorized the integration. No passwords, cookies, browser-session extraction, CAPTCHA/MFA bypass, or unauthorized LinkedIn browser automation.

## Keyword job-search APIs (verified 2026-12-21)

Implemented as source providers (`provider:keyword[@place]`). The initial four providers were called live and ingested through the real pipeline; Remote OK and Startup Jobs have fixture coverage, but CareerOS has not yet performed a live ingest from them. Results are partial, so missing jobs are never auto-closed, and each provider's poll interval is shared across all its searches.

| API | Key | Coverage / limits from official page | Terms CareerOS follows | Status |
|---|---|---|---|---|
| [Remotive](https://github.com/remotive-com/remote-jobs-api) | None | Remote jobs, 24 h delayed; advises max 4 requests/day, >2/min may be blocked | Link back to the Remotive job URL and name Remotive as source; do not redistribute to other job sites. Polled at most every 6 h. | IMPLEMENTED (live 13 jobs) |
| [Arbeitnow](https://www.arbeitnow.com/blog/job-board-api) | None | Mostly Europe; jobs from employer ATS systems; 100/page | No published rate limit found; polled hourly, first page only. Detailed terms not located. | IMPLEMENTED (live 300 jobs) |
| [Himalayas](https://himalayas.app/docs/remote-jobs-api) | Optional free key | Public remote-jobs API; current docs describe keyless access and a keyed allowance of 60 requests/minute and 10,000/day/account; responses may be cached for up to an hour/two hours | Use `applicationLink` unchanged, visibly credit/link Himalayas, do not pass jobs to other boards or job-search feeds, and remove expired jobs. | IMPLEMENTED (keyless live test previously recorded; optional bearer key now supported; current key-auth path fixture-tested) |
| [Jobicy](https://jobicy.com/jobs-rss-feed) | None (paid key only for direct ATS links) | Remote jobs from the last 7 days; 30 req/s per IP; up to 100 per page | Keep the Jobicy listing URL. | IMPLEMENTED (live 100 jobs) |
| [Remote OK](https://remoteok.com/api) | None | Public JSON feed of remote listings; the response begins with a terms/notice object, then job records. No numeric rate limit was established in the reviewed material. | Link the job title to its Remote OK URL with a followed link, visibly credit Remote OK, and do not use its logo without written permission. CareerOS filters the downloaded feed locally and polls no more often than every 6 hours. | IMPLEMENTED (live keyword check returned 2 Python jobs, North America/EMEA; India-filtered query returned 0; no CareerOS DB ingest verified) |
| [Startup Jobs](https://startup.jobs/api) | Free API key; bearer auth | Public read API, 20 requests/minute/key; base listings cover 14 days, scraped posts can lag 24 hours, and list pages contain at most 50 records. CareerOS bounds each search to 3 pages and polls hourly. | Link each displayed title to the API `url` with a followed link and credit Startup Jobs. CareerOS preserves its job-page URL as the application destination and queries only remote roles. | IMPLEMENTED (official OpenAPI inspected; key stored in Vault; parser, auth, and bounded pagination fixture-tested; live access requires user key) |
| [Adzuna](https://developer.adzuna.com/overview) | Free `app_id` + `app_key`; free tier intended for evaluation | Search across many countries including India (`in`); descriptions are snippets. Terms permit personal job search, while use behind a login, full descriptions, or ongoing organisational use can require a commercial licence. | Follow the current [terms](https://developer.adzuna.com/docs/terms_of_service), credit/link Adzuna where listings are shown, and confirm the account plan covers the actual use. Keys are entered in Admin → AI & APIs and stored in the Vault. | IMPLEMENTED — live call with an invalid key returned 401 (request format verified); not yet run with a real key |
| The Muse | — | Developer docs URL now redirects to the company About page | — | REJECTED — API availability not confirmed |

## Resume templates and rendering (2026-12-31)

Layout ideas only; no template source was copied. Licences are as stated by each repository and should be re-checked before any code is adapted.

| Resource | Type / category | Verified facts | Not established yet | CareerOS use |
|---|---|---|---|---|
| Jake's Resume (jakegut/resume, Overleaf) | LaTeX template / resume layout | MIT license per the repository. | Not vendored; LaTeX source not used. | Layout idea only for the Resume Studio "Jake's Resume" template (centred name, ruled headings, right-aligned dates); reimplemented in reportlab. No code copied. |
| Deedy Resume (deedy/Deedy-Resume) | LaTeX template / resume layout | Apache-2.0 license per the repository. | Not vendored; its two-column layout is intentionally not used (poor ATS parsing). | Visual idea only for the single-column "Mono Engineer" template. No code copied. |
| reportlab | Python library / PDF generation | BSD license; pure-Python core installed from PyPI. | Non-Latin glyphs need an embedded TTF font (not done). | Renders text-based resume and cover-letter PDFs in Resume Studio. Added to `pyproject.toml`. |

## Official sources

- [Greenhouse Job Board API](https://docs.greenhouse.io/job-board)
- [Lever Postings API repository](https://github.com/lever/postings-api)
- [Ashby Job Postings API](https://developers.ashbyhq.com/docs/public-job-posting-api)
- [Startup Jobs API overview](https://startup.jobs/api)
- [Startup Jobs OpenAPI specification](https://api.startup.jobs/v1/openapi.json)
- [Startup Jobs API terms](https://startup.jobs/terms/api)
- [Remote OK public feed and its embedded API terms](https://remoteok.com/api)
- [Himalayas Remote Jobs API reference and terms](https://himalayas.app/docs/remote-jobs-api)
- [Adzuna API terms of service](https://developer.adzuna.com/docs/terms_of_service)
- [ESCO API](https://esco.ec.europa.eu/en/use-esco/use-esco-services-api/esco-web-service-api)
- [O*NET Web Services reference](https://services.onetcenter.org/reference/index)
- [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/)
- [Frankfurter](https://frankfurter.dev/)
- [GitHub REST API authentication](https://docs.github.com/en/rest/authentication/authenticating-to-the-rest-api)
- [Microsoft Graph throttling](https://learn.microsoft.com/en-us/graph/throttling-limits)
- [Google Calendar API quotas](https://developers.google.com/workspace/calendar/api/guides/quotas)
- [Microsoft Playwright repository](https://github.com/microsoft/playwright)
- [OpenAI API rate limits](https://developers.openai.com/api/docs/guides/rate-limits)
- [OpenAI API pricing](https://developers.openai.com/api/docs/pricing)
- [pgvector repository](https://github.com/pgvector/pgvector)
- [LinkedIn automated-activity policy](https://www.linkedin.com/help/linkedin/answer/a1341542/)
- [LinkedIn API access and permissions](https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access)
- [LinkedIn Profile API](https://learn.microsoft.com/en-us/linkedin/shared/integrations/people/profile-api)
- [LinkedIn Posts API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api?view=li-lms-2026-03)
- [LinkedIn Invitations API](https://learn.microsoft.com/en-us/linkedin/shared/integrations/communications/invitations)
- [GitHub REST API: authenticated user](https://docs.github.com/en/rest/users/users?apiVersion=2026-03-10)
- [Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)
- [Google OAuth for desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app)
- [Microsoft Graph sendMail](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0)

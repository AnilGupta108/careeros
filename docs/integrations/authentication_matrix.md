# Authentication matrix (initial)

| Resource | Auth verified | Required controls | Status |
|---|---|---|---|
| Greenhouse Job Board | Public read; separate submit endpoint uses Board API key with Basic auth | Do not store/use submit credential until user authorizes and endpoint policy is verified | Partial |
| Lever Postings API | Public read path described; submit auth needs review | Treat write operation as disabled until explicit permission verified | Partial |
| Ashby Job Postings | Public endpoint documented; auth not specified on page reviewed | Recheck official documentation before implementation | Partial |
| ESCO API | Not verified | Determine access policy and possible key before production calls | Unknown |
| O*NET API | `X-API-Key` header | Store encrypted; respect terms and backoff on 429 | Verified partially |
| Nominatim | No key cited; identifying User-Agent or Referer required | Cache; rate-limit to public policy | Verified |
| Frankfurter | No API key stated | Cache and respect abuse-prevention throttling | Verified partially |
| GitHub REST | Optional token for additional endpoints/rate limits | Endpoint-specific least-privilege permissions | Verified partially |
| Microsoft Graph | OAuth model/scopes not reviewed | Select minimal delegated scopes and user consent | Unknown/partial |
| Google Calendar | OAuth scopes not reviewed | Consent, project configuration and quota validation | Unknown/partial |
| Playwright | No integration credential | Site account credentials remain user-controlled; do not collect in app logs | N/A |
| OpenAI API | Authenticated credentials | Encrypted server-side storage; masked UI; usage budgets | Partial |

Never ask the user to paste credentials into chat or source code. The eventual UI must not return saved secrets.

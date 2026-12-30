# Provider comparison (initial evidence)

The table compares only features verified from official documentation in the first research tranche. Empty or unknown capabilities are not inferred.

| Provider | Resource type | Verified capability | Auth/limits evidence | Candidate tier |
|---|---|---|---|---|
| Greenhouse Job Board | Public API plus separate authenticated application endpoint | Public job-board data; submission endpoint needs Board API key | Official docs identify Basic auth for submit; quotas not verified | Tier 1 read; submission later |
| Lever Postings | Official API | Postings read and programmatic apply paths are documented | Endpoint limits and authorization need verification | Tier 1 read; submission gated |
| Ashby postings | Official API | Current published postings; optional compensation | No auth/quotas stated in reviewed page | Tier 1 read |
| ESCO | Official taxonomy API | Versioned skills/occupation classifications | Auth/limits/terms not yet verified | Tier 1/2 |
| O*NET | Authenticated API | Occupational data | API key required; usage guidance and 429 handling | Tier 1 for US profile |
| Nominatim | Public web service | Geocoding | Strict request-rate, attribution, and caching policy | Optional, low volume |
| Frankfurter | Public currency API | Currency rates | No key/no quotas stated; abuse limits remain | Tier 1 utility |
| Playwright | Open-source automation framework | Browser automation/testing | Local resource and site permissions are separate | Tier 1 foundation, gated |
| OpenAI API | Authenticated commercial API | Model inference | Limits and prices vary by org/model/tier | Optional |

This is not a completeness or uptime ranking. A source may be public and still be unsuitable for automated collection or application submission.

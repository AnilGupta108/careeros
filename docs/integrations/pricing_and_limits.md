# Pricing and limits

Verified only from pages consulted on 2026-12-20:

- **Nominatim public service:** official policy caps use at one request per second and imposes tighter restrictions for regular/long-running scripts; cache and attribution are required.
- **Frankfurter:** official site states no API key and no monthly/daily quotas, but abuse-prevention throttling exists and its threshold was not found.
- **O*NET:** official API docs require an API key, state that no hard maximum is currently imposed, describe request-rate guidance, and require backoff after 429.
- **Google Calendar:** official quota documentation is project/tier-specific and describes changes in 2026/2027; read the current project console before activating.
- **Microsoft Graph:** throttling limits vary by service/endpoint; follow current `Retry-After` guidance and endpoint-specific documentation.
- **OpenAI API:** official pricing and rate-limit pages are dynamic; model, organization, tier, and usage determine costs/limits. Capture at configuration/test time rather than freezing numbers here.
- **Other entries:** exact pricing and limits remain `UNKNOWN` until official provider documentation is reviewed.

Do not treat “free”, public, or no-key as unlimited or suitable for bulk scheduled use.

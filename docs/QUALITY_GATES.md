# Quality gates

No gate is passing until its command/test evidence is recorded.

| Gate | Required evidence |
|---|---|
| Correctness | Focused unit and API tests for changed behavior |
| Persistence | Migration up/down or rollback strategy; integrity and backup/restore tests |
| Security | AuthZ/workspace tests, secret redaction, upload validation, injection/SSRF tests |
| External actions | Idempotency, approval, rate limit, pause/cancel/recovery, truthful result tests |
| Candidate truth | Generated resume/application claims map to verified facts |
| Integration | Contract tests using mocks; real provider test only when authorized credentials exist |
| Accessibility | Keyboard and automated accessibility checks on critical screens |
| Windows | Clean setup/start/health/stop verification on a Windows machine |
| Low memory | Measured idle/peak RAM with the 8 GB target configuration |
| Scale | Benchmarks for stated 100K/1M design targets; publish methodology and results |
| Operations | Queue recovery, log correlation, backup and restore runbooks exercised |
| Documentation | Traceability, limitations, provider/license provenance updated with evidence |

Tests must not be weakened or hidden to make a build green.

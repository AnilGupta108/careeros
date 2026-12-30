# Integration architecture

Keep provider-specific code behind typed capability interfaces. Business modules consume normalized domain models and explicit capability results; raw provider payloads remain separately stored with provenance and retention limits.

```text
Business workflow
  -> capability policy (workspace, permissions, approval, quotas)
  -> provider adapter interface
  -> provider-specific client
  -> normalized result + source reference + redacted execution record
```

Every adapter should expose a health check, capability declaration, timeout, rate limit, retry policy, and typed errors. Read and write capabilities must be separate; a read-only job API must not inherit application submission behavior. Integration definitions are data, not executable plugins. Discovery proposals require human review.

No adapter implementation exists yet.

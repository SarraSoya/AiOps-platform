# AgentOps MVP threat model

| Threat | Control |
| --- | --- |
| Prompt injection in documents, logs, or memory | Treat content as data; structured outputs; typed tools; deterministic policy |
| Agent proposes broader action | Exact action schema, R0-R3 classifier, target allowlist, action hash |
| Duplicate graph node or worker replay | PostgreSQL idempotency keys, leases, workload locks, checkpoint replay-safe nodes |
| Malicious or stale approval | Exact hash binding, ten-minute expiry, approver reference, incident-state check |
| Memory poisoning | Publish only after deterministic verified recovery or required review |
| Credential theft from pods | IMDSv2 hop limit one; host broker; no credential-return endpoint |
| Langfuse data leakage | Opt-in export, redaction, size bounds, opaque IDs, no chain-of-thought or secrets |
| Langfuse outage or quota exhaustion | Asynchronous bounded export, failure isolation, local authoritative audit |
| Checkpoint deserialization attack | Strict MessagePack mode and allowlisted state types |
| Runaway graph or inference | Shared budgets, recursion cap, timeout, zero-price gateway, circuit breakers |
| Ground-truth leakage in evaluation | Protected S3 prefix and blinded investigation view |
| Chaos outlives controller | Lease expiry, platform duration, independent host watchdog |

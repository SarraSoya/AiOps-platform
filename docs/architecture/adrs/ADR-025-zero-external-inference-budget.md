# ADR-025: Zero external inference budget

- Status: Accepted; runtime enforcement revised 2026-12-01
- Date: 2026-11-29
- Amends: ADR-007, ADR-012, ADR-022, ADR-023, and ADR-024 MVP scope

## Context

The project's only monetary budget is the $50 AWS Learner Lab credit. There is
no personal or project budget for OpenRouter, model-provider, or other external
inference charges. AWS credit cannot pay OpenRouter charges.

## Decision

Set the external inference budget to exactly $0 for the entire project.

Use `openrouter/free` as the deployed runtime router. Every request sets provider
maximum prompt, completion, and request prices to zero, requires support for all
requested parameters, checks that the selected model ID is an explicit
`:free` variant, and accepts only a settled reported cost of exactly zero.
`auto_free` remains available only for explicit evaluation with a fresh,
validated zero-price allowlist. Runtime does not fall back between modes.

Never retry, fail over, or silently reconfigure to a model or provider endpoint
with a positive price. Free-quota exhaustion, HTTP 429, no eligible endpoint,
and provider unavailability produce a typed `FREE_CAPACITY_UNAVAILABLE` or
`RATE_LIMITED` error.
Interactive requests return that controlled error with a retry-after value when
available. Asynchronous investigation and evaluation jobs may be postponed with
a bounded next-attempt time and attempt count; after the bound they escalate or
finish inconclusive.

Use deterministic mock inference only for automated tests, offline replay, and
offline benchmarks. Deployed RAG, Investigation Agent, and Remediation Agent
always use real free inference. A fixed model used for quality attribution must
also pass the same free-variant and zero-price validation on every run.

Record the requested route, candidate snapshot/hash, selected model/provider,
tokens, latency, rate-limit outcome, and reported cost. Any positive returned
cost discards the response, opens a policy incident, trips the remote-inference
circuit breaker, and blocks further external calls pending human review.

## Consequences

- External inference cannot consume personal money or the AWS reserve.
- Real-model availability and evaluation throughput are best-effort and may be
  low because free capacity and quotas can change.
- Automated correctness and resilience tests remain stable because they do not
  depend on external inference.
- AI quality reports must identify the actual model and cannot assume a stable
  router population across runs.
- Future paid inference requires a new ADR and explicit budget authorization; it
  cannot be enabled by a configuration-only change.

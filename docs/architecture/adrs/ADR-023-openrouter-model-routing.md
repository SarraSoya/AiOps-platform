# ADR-023: Governed OpenRouter model routing

- Status: Accepted; amended by ADR-025, ADR-027, and ADR-028
- Date: 2026-11-29

## Context

Layer 7 originally proposed a handcrafted prompt-complexity score to choose
between model tiers. That adds an unvalidated routing model to AgentOps and will
drift as hosted models change. OpenRouter provides model routing, but its Auto
Router `low` cost tier is a price band, not a zero-cost guarantee. The model that
serves an Auto Router request determines the charge.

The platform needs intelligent routing for normal operation, a guaranteed
zero-model-price option, strict budget enforcement, complete attribution, and a
fixed-model path for reproducible benchmarks. Model choice must never influence
authorization or remediation policy.

## Options considered

1. **Handcrafted deterministic scoring.** Predictable and locally testable, but
   brittle, difficult to calibrate, and another decision system to maintain.
2. **Unrestricted `openrouter/auto`.** Simple and adaptive, but a low cost tier
   can still choose a paid model and is insufficient as a spending control.
3. **`openrouter/free`.** Zero model price and capability-aware filtering, but
   model choice and availability vary, free rate limits apply, and selection is
   not suitable for controlled model comparisons.
4. **Governed routing modes.** Keep the local gateway and let OpenRouter choose
   only within explicit model, price, privacy, and budget boundaries.

## Decision

Remove application-side complexity scoring. The model gateway exposes four
explicit modes:

| Mode | Routing | Intended use |
| --- | --- | --- |
| `mock` | Deterministic local response | Tests and offline replay |
| `auto_free` | `openrouter/auto` over a validated free-only pool | Adaptive normal operation |
| `free` | `openrouter/free` | Zero-cost fallback and demonstrations |
| `fixed_free` | Exact validated free model ID | Real-model quality evaluation |

The default MVP remote mode is `auto_free`; `mock` remains the no-network default
for automated tests and offline benchmarks. `free` is used when a validated
Auto Router free pool cannot be established. No MVP configuration may permit a
positive price.

### Free-only intelligent routing

OpenRouter Auto Router accepts an `allowed_models` candidate list and respects
account/workspace model policies. It can therefore operate over an exclusively
free pool when the gateway supplies exact, currently free model IDs and sets
provider `max_price.prompt`, `max_price.completion`, and `max_price.request` to
zero. Do not treat `cost_tier: low` or an undocumented suffix wildcard as a
free-only control.

The gateway builds the free candidate snapshot from the OpenRouter models API,
requires a free-variant model plus zero prompt, completion, and request prices
and the required capabilities, and stores a versioned hash. The same exact list
is applied as the Auto Router allowlist. If the catalog cannot be validated, the
allowlist becomes empty, no provider meets the ceiling, or the policy is stale,
the gateway uses `openrouter/free` only when its own published price is still
zero. Otherwise the request fails closed. It never retries against a paid model.

### Zero-budget enforcement

Every real-model request requires all of the following configuration:

- an exact validated free-model allowlist for `auto_free` or the validated
  `openrouter/free` router identity;
- Auto Router `cost_tier`, initially `low`;
- provider hard ceilings of zero for prompt, completion, and per-request prices;
- maximum input and output tokens plus a local expected-cost assertion of zero;
- an atomic external-cost ledger that accepts only zero-cost reservations;
- model/account policies that cannot widen the candidate set;
- privacy/ZDR requirements and provider restrictions.

The external inference budget is exactly $0 per request, incident, query, day,
and project. No paid credit purchase is authorized. A rate limit, exhausted free
quota, unavailable free model, or policy failure returns a typed controlled
error or places asynchronous work into a bounded postponed state. It does not
widen an allowlist, raise a ceiling, switch to a paid model, or retry through a
paid route.

### Gateway responsibilities

The gateway remains the only component with the OpenRouter credential. It
redacts secrets, validates request size and tool schemas, applies timeouts,
rate limits, circuit breakers, retry bounds, egress restrictions, privacy
policy, cost reservations, and response validation. Prompts and completions are
not logged by default.

For every call, persist:

- internal request, trace, incident/query, and session identifiers;
- requested mode/router and configured model or candidate-pool hash;
- Auto Router cost tier, price ceilings, policy/guardrail revision, and token
  limits;
- OpenRouter generation ID, actual response `model` and `provider`;
- start time, total latency, time to first token when streaming, retry count,
  finish reason, and outcome;
- prompt, completion, cached, reasoning, and total tokens when returned;
- reported usage cost, local estimated cost, and budget ledger entries.

If returned cost is positive in `free` mode or the actual model is outside the
effective allowlist, discard the answer, open a policy-violation incident, trip
the routing circuit breaker, and block further remote requests. This detection
is a last line of defense; pre-request allowlists and zero price ceilings provide
the spending protection.

### Reproducibility and policy separation

Automated tests, offline replay, and offline comparative benchmarks use `mock`.
AI quality evaluations use `auto_free`, `free`, or a pinned `fixed_free` model
with the model ID, parameters, prompt version, provider policy, candidate-pool
snapshot, and image/config digests recorded. Routed results are grouped by the
actual selected model and are not presented as deterministic model comparisons.

LLM output may summarize evidence and propose hypotheses. Deterministic code
continues to own authentication, authorization, incident state, tool allowlists,
action risk, approvals, execution bounds, verification, rollback, and budget
enforcement.

## Consequences

- OpenRouter maintains adaptive model choice; AgentOps avoids a bespoke router.
- Zero-cost operation is available but has variable quality, capacity, and rate
  limits, so failures must degrade to rules/manual review rather than paid use.
- Free routing depends on external capacity and can be unavailable or rate
  limited; controlled failure/postponement is part of normal operation.
- `fixed_free` quality runs are attributable to one model but remain subject to
  free endpoint availability and provider changes.
- Catalog snapshots, policy revisions, and observed routing metadata become
  operational records that require retention and monitoring.

## Future enhancements

- Evaluate routing quality against mock and fixed-free baselines before changing
  the default remote mode.
- Add a second external provider only if it has a technically enforceable $0
  price and the extra credential burden is justified.
- Consider account-policy automation after the management API and its failure
  modes have been tested; it is not required for the first MVP deployment.

## References

- [OpenRouter Auto Router](https://openrouter.ai/docs/guides/routing/routers/auto-router)
- [OpenRouter Free Models Router](https://openrouter.ai/openrouter/free)
- [OpenRouter provider routing and `max_price`](https://openrouter.ai/docs/guides/routing/provider-selection)
- [OpenRouter guardrails](https://openrouter.ai/docs/guides/features/guardrails)
- [OpenRouter models API](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties)

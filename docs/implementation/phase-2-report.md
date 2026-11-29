# Phase 2 implementation report

- Date: 2026-11-29
- External inference spend: `$0`
- New AWS resources: none

## Delivered

- Explicit `mock`, `auto_free`, `free`, and `fixed_free` gateway modes.
- Exact catalog filtering for capable `:free` variants with known zero prompt,
  completion, and request prices.
- Versioned candidate-pool hashes, freshness enforcement, exact allowlists, zero
  provider price ceilings, bounded tokens, retries, and circuit breaking.
- A thread-safe ledger that rejects unknown, negative, non-finite, or positive
  external cost.
- Persisted requested and actual model/provider, token, latency, retry, outcome,
  pool, policy, and exact-zero cost metadata.
- Controlled free-capacity failure without paid fallback.

## Verification

Twenty offline policy and unit tests pass. They prove stale or empty catalogs,
nonzero/unknown prices, and out-of-pool provider responses fail closed; transport
failure retries are bounded; the circuit opens; and mock replay is deterministic.

Real OpenRouter execution remains manually opt-in and was not needed for this
gate. No OpenRouter credential was read, and no external request or charge was
made. The deployed integration suite persisted actual mock model/provider and
exact-zero cost metadata in PostgreSQL, and the deployed RAG replay passed.

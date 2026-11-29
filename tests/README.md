# Test strategy

Automated tests and offline benchmarks use deterministic mock inference and must
not require AWS or OpenRouter credentials. Real free-model quality evaluation is
manual, opt-in, separately labelled, and must assert a reported cost of `$0`.

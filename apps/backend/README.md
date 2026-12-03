# AgentOps Phase 1 backend

The backend is one FastAPI codebase with the existing process modes plus
operator-facing read models:

- `agentops.main:app`: document/query API;
- `python -m agentops.worker`: PostgreSQL-leased ingestion worker;
- `agentops.broker:app`: narrow S3 broker running with host networking.

FastAPI exposes sanitized PostgreSQL incident/workflow/memory/benchmark state,
bounded request telemetry, namespace-scoped Kubernetes health, and fixed-contract
CloudWatch/infrastructure status. Browser-prepared chaos manifests are signed on
the server; the signing key and AWS credentials never leave their workloads.

Verified incident memory is published only after recovery verification. It joins
the successful proposal and execution, distinguishes simulated from Kubernetes
actions, derives quality from persisted evidence, and uses pgvector cosine
similarity. Each memory supplied to an investigation is persisted as retrieval
provenance for the Agent Observatory.

Deployed RAG and both agents use governed `openrouter/free` inference with hard
zero-price ceilings, structured tool calls, grounded citations, provider token
streaming, bounded retries, and no mock or paid fallback. Automated tests and
offline benchmarks explicitly select the deterministic mock. Embeddings use the
pinned, dependency-free `agentops-hash-embedding-v1` 384-dimension local CPU
model. The deployed profile stores vectors in PostgreSQL 16/pgvector and source
documents in the private AWS S3 bucket through the broker.

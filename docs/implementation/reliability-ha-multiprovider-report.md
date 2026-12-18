# Reliability, HA, multi-provider inference, and UX report

- Report date: 2026-12-18
- Default deployment: economical single-node k3s in `us-east-1`
- Optional HA deployment: prepared and disabled; not applied
- External inference budget: exactly $0

## Outcome

The platform has been refactored around a provider-neutral inference contract,
durable operational state, strict approval/execution binding, semantic
multilingual embeddings, and operator-facing language. The React application no
longer asks an operator to type hashes or exposes internal risk codes. API and
web workloads run with two replicas, zero-unavailable rolling updates, startup,
readiness and liveness probes, disruption budgets, namespace-scoped RBAC, and
database/broker ingress policies.

The deployed infrastructure remains intentionally economical rather than fully
HA. Terraform now contains an opt-in three-server k3s profile across three AZs,
a TLS ALB, and a required Multi-AZ RDS profile. All HA resources default off and
were validated only with `terraform validate`; no billable HA resource was
created.

## Inference routing

The gateway evaluates task type, context/tool/structured-output requirements,
cost policy, durable quota state, circuit state, latency, and provider health.
It supports Groq, OpenRouter, and an optional local OpenAI-compatible endpoint.
Bedrock is represented as paid and disabled by default; no adapter invocation is
enabled without explicit paid authorization and IAM catalog access.

Retries are bounded, backoff is jittered, circuit transitions are durable, and
daily quota exhaustion persists until reset. Streaming does not commit a final
answer until validation completes; an invalid terminal result emits an
invalidation event. Audit records retain requested mode, actual provider/model,
task, policy revision, latency, token counts, cost status, and fallback reason.
Unknown cost remains unknown rather than being rewritten as zero.

Read-only provider probe on 2026-12-18:

| Provider | Observed state | Runtime policy |
| --- | --- | --- |
| Groq | No `GROQ_API_KEY` present | Disabled/unavailable |
| OpenRouter | Key valid, 50/50 free requests remaining, zero compatible exact-zero tool models | Controlled unavailable |
| Local | No endpoint configured | Disabled |
| Bedrock | `ListFoundationModels` denied by Learner Lab IAM | Paid and disabled |

No inference request was made by that probe. Automated tests use deterministic
mock inference; there is no hidden runtime mock fallback.

## Data reset and embeddings

The reset workflow requires a verified backup ID/checksum, advisory lock, empty
queues, no active/unverified chaos cleanup, and an exact classifier plan. It
removes explicitly marked test incidents, documents, dependent jobs/chunks,
checkpoint state, evaluations, query/model-call telemetry, and test chaos data.
Unclassified documents are preserved. The report includes selected S3 object
keys so only matching versioned objects can be removed.

Embeddings use FastEmbed with
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` at 384 dimensions.
Hash embeddings are available only behind an explicit test fallback flag. The
reindex tool computes vectors before locking updates, saves every previous vector
with a run ID, updates model/version metadata transactionally, and supports a
run-ID rollback.

## Verification

- Terraform syntax validation: passed.
- Repository policy/classification tests: 16 passed.
- Exact-bundle repository/backend run: 59 passed.
- Disposable PostgreSQL run: 52 passed, including nine database integration
  tests; the production database URL was never supplied.
- React production container build: passed with 0 npm vulnerabilities reported.
- Deployed release: `cmd-73965e2e4be2` from bundle SHA-256
  `73965e2e4be252617b3bd9c51370975c5262f817337f2107abfc874affdca1ec`.
- Live health: API ready; API and web each 2/2 available; all other deployments
  1/1; both SQS queues empty; no recent API error signature.
- Live defect found: a legacy acceptance job wrote to production and failed when
  OpenRouter had no compatible capacity. The deployment workflow now deletes
  that job and never recreates it. Database integration tests run against a
  disposable Docker PostgreSQL instance instead of the production database.

The pre-reset backup `20261218T121554Z` has SHA-256
`c50bbfe4308444cbc20985252c6ec4b54991b5707a8cf8ebbf418ec8083b8fd7`.
It restored successfully into a temporary database at schema 10 with 44 source
documents before cleanup.

The applied reset deleted 28 test incidents, 43 test/demo documents, 43
ingestion jobs, three test chunks, 12 chaos experiments, six verified memories,
27 model calls, 12 RAG queries, 165 checkpoints, their blobs/writes, 2,217 probe
or test telemetry rows, three synthetic provider states, and five orphaned
embedding backups. Three present S3 test objects received versioned delete
markers. The final live state is one preserved encrypted/versioned document
(`AgentOps Recovery Policy.txt`), one ingestion job, and one semantic chunk;
incidents, experiments, memories, model calls, RAG queries, telemetry, and
checkpoints are zero. Incidents, chaos, and memory APIs each return `[]`.

Embedding reindex run `0cd97f31-8ae0-4880-8732-0d2dd0907a43` updated the
preserved chunk to
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, version 2, 384
dimensions. Two rollback copies for the preserved chunk remain. The original S3
object is still present, AES-256 encrypted, and versioned.

## Remaining external constraints

- A Groq key is required before Groq free-tier availability can be catalog-
  validated and enabled.
- OpenRouter currently advertises no exact-zero model satisfying the required
  tool capability, despite the key having free quota.
- Learner Lab IAM denies Bedrock catalog and AWS Pricing API access.
- The HA profile requires a certificate, k3s join token, Multi-AZ RDS password,
  a reviewed cost plan, and lab permission checks before any apply.

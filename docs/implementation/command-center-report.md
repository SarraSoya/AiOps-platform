# AgentOps command-center implementation

- Date: 2026-11-30
- Architecture: existing React/FastAPI/PostgreSQL modular monolith
- New paid infrastructure: none
- External inference budget: exactly $0

## Delivered

The former single-page frontend is now a responsive operator command center
with Overview, RAG Playground, Live Monitoring, Incident Management, Agent
Observatory, Chaos Laboratory, Verified Memory, Evaluation, and Infrastructure
pages. It includes reusable status, metric, chart, table, workflow, evidence,
loading, empty, and error components.

FastAPI now exposes bounded read models for dashboard summaries, recorded API
percentiles, Kubernetes readiness/restarts, the fixed CloudWatch contract,
sanitized infrastructure status, full incident provenance, verified memory,
recorded benchmark runs, and the controlled LangGraph topology. Migration 7
stores only method, route template, status, and latency for seven days and adds
experiment-to-incident correlation.

Verified Memory v2 joins each published memory to the successful action proposal
and execution, records root cause, target, risk, execution mode/result, recovery
duration, verification evidence, and an auditable score breakdown. Retrieval is
now cosine similarity over the persisted pgvector embedding rather than a
quality/date sort. Every selected historical memory is recorded with rank,
similarity, and whether it was included in the investigation prompt; the Agent
Observatory exposes that provenance without exposing chain-of-thought.

The RAG stream now returns actual retrieval scores and excerpts. The deployed
runtime uses real `openrouter/free` structured generation and provider token
streaming; it reports actual provider/model, token counts, retries, latency,
validated citations, and exact-zero external cost. Mock inference is selected
only by automated tests and offline benchmarks. Ingestion status includes the
durable job state, attempts, errors, and indexed chunk count.

The Chaos Laboratory prepares allowlisted manifests server-side, keeps the HMAC
secret out of the browser, requires confirmation of the exact approval hash,
and retains the existing signature, TTL, single-active, cleanup, and watchdog
controls. Supported UI scenarios are stateless API pod failure, application
latency, application errors, model unavailability, ingestion worker failure,
and RAG quality degradation. Network delay is not exposed because Chaos Mesh is
not installed. The cancel action ends the overlay and records cleanup. Incident
detection occurs only after a failure is actually observed.

## Local verification

- React 19/Vite production build: passed.
- 50 repository and backend unit/policy tests: passed.
- Terraform formatting and validation: passed.
- Project link, secret, credential, and zero-cost checks: passed.
- FastAPI OpenAPI construction: passed with 20 paths.

Database integration, live browser acceptance, and AWS rollout evidence must be
recorded after the application bundle is deployed to the resumed managed node.

## Known limitations

- The learner-lab profile remains single-node and is not highly available.
- Kubernetes CPU/RAM requires metrics-server; when absent the UI explicitly
  reports the source as unavailable.
- Langfuse remains disabled unless free-tier credentials are configured out of
  band. PostgreSQL still provides the authoritative decision record.
- CloudWatch alarms use their configured evaluation windows, so managed alarm
  delivery may trail the immediate application-observation incident.
- Recorded benchmark charts remain empty until benchmark rows exist in the
  deployed PostgreSQL database; frozen configuration is never presented as a
  measured result.

## Deployment

Follow the existing application-bundle procedure in the operating runbook:
build the deterministic bundle, review a saved Terraform plan with
`--allow-bundle-replacement`, apply only that plan, update the existing node
through SSM, and run rollout, migration, database integration, RAG, chaos, and
browser acceptance. Do not replace the EC2 instance or persistent EBS volume.

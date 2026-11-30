# AgentOps Phased Implementation Plan

This plan implements the frozen MVP. ADR-026 changes only the delivery order:
the user authorized a validated initial Terraform apply and progressive AWS
provisioning. It does not authorize destructive operations, paid-credit
purchases, AWS limit increases, or changes to existing academic lab resources.

## Phase 0 - Repository and governance foundation

**Status:** Complete on 2026-11-29. Evidence is recorded in
[`docs/implementation/phase-0-report.md`](../implementation/phase-0-report.md).

**Deliver:** repository layout, ADR checks, secret scanning, environment examples,
configuration schema, dependency locks, task runner, CI lint/unit-test workflow,
and generated-artifact/state exclusions.

**Exit gate:** no secret or state is tracked; configuration validates; mock-only
tests run without AWS or OpenRouter; architecture links and ADR statuses pass.

## Phase 1 - Target RAG vertical slice

**Status:** Complete on 2026-11-29. Evidence is recorded in
[`docs/implementation/phase-1-report.md`](../implementation/phase-1-report.md).

**Deliver:** the minimum Terraform-managed AWS foundation; React UI; FastAPI
API/worker modes; PostgreSQL schema and migrations; leased ingestion; the real
AWS S3 adapter through the non-agent broker; a pinned local embedding adapter;
hybrid retrieval; citations; and streamed answers using the mock provider. Run
the slice on the accepted single-node k3s/EBS profile and collect deployed test
evidence.

**Exit gate:** the real AWS upload-to-answer acceptance test passes; deployed
job retry/lease recovery and idempotency tests pass; an ungrounded answer fails
the response contract; the prospective Phase 1 ledger remains at or below $5;
and the node is stopped after evidence collection unless an active session is
explicitly required.

## Phase 2 - Model gateway and inference governance

**Status:** Complete on 2026-11-29. Evidence is recorded in
[`docs/implementation/phase-2-report.md`](../implementation/phase-2-report.md).

**Deliver:** gateway adapters for `mock`, `auto_free`, `free`, and `fixed_free`;
OpenRouter catalog snapshot validation; free-variant/capability validation; exact
allowlists; hard zero-price ceilings; a zero-only cost ledger; privacy rules;
telemetry; rate-limit handling; bounded postponement; circuit breakers; and
quality-evaluation manifests.

**Exit gate:** tests prove every external route fails closed on nonzero or unknown
pricing, paid fallback is impossible, 429/unavailability returns a controlled
error or bounded postponement, actual selected-model metadata is persisted, and
mock replay is deterministic. Real-model network tests are manual/opt-in, accept
only validated free models, and assert reported cost equals zero.

## Phase 3 - Observability and incident delivery

**Status:** Complete on 2026-11-29. Evidence is recorded in
[`docs/implementation/phase-3-report.md`](../implementation/phase-3-report.md).

**Deliver:** OpenTelemetry instrumentation, structured logs, ten-metric contract,
CloudWatch adapter, critical alarm definitions, forecasting functions, chaos and
maintenance annotations, baseline eligibility logic, EventBridge/SQS envelope,
and transactional idempotent intake.

**Exit gate:** duplicate/out-of-order delivery tests pass; synthetic critical
signals become durable incidents within two minutes; contaminated windows cannot
update the baseline.

## Phase 4 - Agentic investigation and safe remediation

**Status:** Complete on 2026-11-30. PostgreSQL restart/resume, exact R2 approval,
live R1 remediation, three-window verification, and verified-memory publication
passed on AWS. Evidence is recorded in
[`docs/implementation/phase-4-to-7-report.md`](../implementation/phase-4-to-7-report.md)
and the [final AWS report](../implementation/phase-8-9-report.md).

**Deliver:** the ADR-027 LangGraph workflow with PostgreSQL checkpointing;
specialized Investigation and Remediation agents; a single-agent evaluation
configuration; typed read-only tools; evidence graph/scoring; incident timeline;
verified memory; deterministic risk policy, approval interrupt/resume,
pod-recreate executor, verification, rollback, and audit ledger. Backfill the
ADR-028 Langfuse observation boundary around the completed model, RAG,
correlation, retrieval, tool, guardrail, and graph paths without enabling cloud
export in automated tests.

**Exit gate:** crash/restart resumes every graph node safely; unsupported claims
become `INCONCLUSIVE`; shared reasoning/tool/LLM/time budgets hold across both
agents; R2 interrupts and resumes only with an exact valid approval; R3 rejects;
duplicate execution is harmless; only a verified incident enters memory; and
Langfuse failure or disabled export cannot alter workflow results.

## Phase 5 - Chaos Laboratory

**Status:** Complete on 2026-11-30. Signed-manifest exclusivity and cleanup passed
in integration tests. A live bounded fault expired while the in-cluster
controller was stopped, and the independent host watchdog removed its lease.

**Deliver:** chaos UI/API, signed manifests, app-native injectors, minimal Chaos
Mesh profiles, experiment lease/deadline, independent watchdog, cleanup proof,
ground-truth isolation, and experiment annotations.

**Exit gate:** every fault self-expires within five minutes, cleanup succeeds when
the main controller is killed, concurrency is one, and AgentOps cannot read
ground truth before evaluation closes.

## Phase 6 - Evaluation harness

**Status:** Complete on 2026-11-30 for the frozen deterministic MVP evaluation:
720 valid replay runs across six configurations and twelve scenarios, with
deployed integration and recovery acceptance on AWS. External inference cost
was $0. Optional free-model quality runs were not required and remain manual.

**Deliver:** scenario manifests, deterministic mock replay fixtures, kind runner,
blinded scoring, integrity checks, zero-external-cost assertions, reports, and the
twelve-scenario suite for alert-only, rules-only, single-agent without/with
memory, and multi-agent without/with memory configurations. Add separately
labelled, manually enabled free-model AI-quality
runs that group results by the actual selected model.

**Exit gate:** replay and kind repetitions produce complete manifests and valid
statistics; cleanup/telemetry faults invalidate runs; diagnostic failures remain
visible as valid failed results.

## Phase 7 - Complete AWS Terraform and deployment packaging

**Status:** Complete on 2026-11-30. The reviewed EBS profile was applied and
deployed through immutable, checksummed S3 bundles. Optional ECR, worker, RDS,
and ALB resources remain gated off because the current phase does not require
them.

**Deliver:** extend the incremental Terraform root with the remaining optional
worker, ECR, conditional RDS, observability/eventing, and optional ALB modules;
complete Helm/manifests and backup/restore/start/stop/deploy/cleanup commands;
refresh cost projection and policy checks.

Prepare two database profiles: `rds_gp2` and `ebs_pgvector`. A reviewed plan may
select RDS, but permission remains unproven until an approved apply. The fallback
profile must not require an emergency architecture change.

**Exit gate:** format, validate, static security checks, tests, and reviewed
incremental plans pass; projected spend is below $40 and benchmark-start
projection below $36; public DB/Kubernetes API, NAT, EKS, and unbounded resources
are rejected by policy.

## Phase 8 - Complete AWS deployment validation

**Status:** Complete on 2026-11-30. Deployment, smoke and integration tests,
backup, destructive restore rehearsal with exact confirmation, post-restore
acceptance, shutdown guard, and cost reconciliation all passed.

**Precondition:** refreshed `.env.aws`, repeated read-only inventory/cost check,
reviewed final incremental plan, and approval to proceed beyond Phase 1.

**Deliver after approval:** foundation apply, bootstrap verification, image push,
application deployment, smoke tests, backup, restore test, shutdown timer, cost
alarms, and parked-state runbook. Attempt conditional RDS only as shown in the
approved plan; if AWS denies creation, stop, report, and use the approved EBS
profile only after its plan is reviewed.

**Exit gate:** no public database/API exposure, health and telemetry pass, backup
restore is proven, actual hourly/persistent costs are recorded, and shutdown/
cleanup commands are tested non-destructively before use.

## Phase 9 - Bounded AWS validation and handoff

**Status:** Complete on 2026-11-30. Bounded live R1 and chaos cleanup scenarios
passed, final Terraform drift was zero, a fresh encrypted backup was captured,
and the managed EC2 node was parked after evidence collection.

**Deliver:** manually approved critical scenario runs, optional worker/ALB failover
experiment only when prerequisites and budget permit, results package, cost
reconciliation, operating guide, threat model, known limitations, and final demo.

**Exit gate:** MVP acceptance conditions are met, resources are parked or removed
as explicitly approved, persistent costs are enumerated, and no benchmark starts
at or above the $36 projected threshold.

## Cross-phase engineering rules

- Build one vertical capability at a time; do not split new services without an
  ADR and measured operational need.
- Every external side effect has an idempotency key, bounded retry, timeout, audit
  event, and recovery test.
- Use mocks before kind and kind before AWS. CI never applies infrastructure or
  starts chaos/AWS benchmarks. CI never calls external inference.
- Treat external inference cost greater than $0 or unknown pricing as a release-
  blocking policy violation; availability is allowed to degrade to controlled
  error, postponement, or `INCONCLUSIVE`.
- Security, cost, and cleanup tests are release gates, not final-phase tasks.
- Stop at the end of each phase for evidence review before expanding scope.

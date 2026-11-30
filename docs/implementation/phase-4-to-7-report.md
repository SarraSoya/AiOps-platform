# Phases 4-7 implementation evidence

- Date: 2026-11-30
- External inference cost: $0
- AWS additions applied: none
- Deployment status: local gates complete; AWS redeployment blocked by the
  Learner Lab explicit-deny policy observed on 2026-11-29/30.

## Delivered

- Controlled LangGraph `StateGraph` with Investigation and Remediation agents,
  PostgreSQL checkpoints, shared bounds, deterministic policy, durable approval
  interrupts, pre-action reservations, namespace-scoped pod recreation, real
  three-window verification, and verified-memory publication.
- Failure-isolated, sanitized Langfuse observation boundaries. Export is off in
  automated tests and when credentials are absent.
- Signed Chaos Laboratory manifests, one-active-experiment database constraint,
  five-minute TTL, blinded ground truth, self-expiring application overlays,
  minimal Chaos Mesh templates, and an independent host lease watchdog.
- Twelve-scenario, six-configuration deterministic replay harness. The ten-seed
  run produced 720 valid records with complete cleanup/telemetry integrity and
  $0 external inference cost. These are replay results, not real-model quality
  claims.
- Disabled-by-default Terraform profiles for ECR, a private worker, private RDS,
  and an operator-restricted TLS ALB. Format and validate pass; the default EBS
  profile remains selected.

## Local evidence

- 39 Python policy/unit tests pass.
- Project links, secret checks, credentials checks, and zero-cost policy pass.
- Terraform formatting and validation pass.
- The React production bundle builds successfully.
- The deterministic deployment bundle builds with a stable SHA-256 digest.

## Remaining deployed gates

The current Learner Lab role authenticates but explicitly denies EC2 inventory,
S3 inventory, Cost Explorer, and IAM simulation. No write was attempted after
that result. A refreshed active lab session is required to deploy migrations
004-006 and run the real PostgreSQL checkpoint, approval/resume, R1 pod recovery,
chaos cleanup, backup/restore, and final deployed acceptance gates.

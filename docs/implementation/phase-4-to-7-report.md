# Phases 4-7 implementation evidence

- Date: 2026-11-30
- External inference cost: $0
- AWS additions applied: no optional services; the existing Terraform-managed
  EBS/k3s profile received versioned deployment bundles only.
- Deployment status: deployed gates complete.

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

## Verification evidence

- 41 local Python policy/unit tests pass.
- The deployed database/integration suite passes against PostgreSQL and k3s.
- PostgreSQL checkpoints survived graph reconstruction; the exact R2 approval
  resumed only the bound action. Live R1 pod recovery resolved after three
  healthy verification windows and published verified memory.
- Experiment `7cc24d8e-0ad2-489a-9c68-9b59b0d79412` self-expired with the
  chaos controller deliberately scaled to zero. The independent host watchdog
  removed the lease, after which the restored controller recorded `COMPLETED`
  and `cleanup_verified=true`.
- Project links, secret checks, credentials checks, and zero-cost policy pass.
- Terraform formatting and validation pass.
- The React production bundle builds successfully.
- The final deterministic deployment bundle SHA-256 is
  `dedfe54a18a936692f5d7ffe067ac77673d20e2e84be1a093ee3c352869e7749`.

## Deliberately disabled options

Langfuse export remains off because no free-tier credentials were supplied; its
failure-isolated boundary was tested. Chaos Mesh custom resources are packaged,
but the optional cluster extension was not installed; the MVP's bounded
application fault and independent cleanup path was tested live. RDS, ALB, ECR,
and the private worker remain off.

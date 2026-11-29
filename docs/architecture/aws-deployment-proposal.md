# AWS deployment proposal

- Status: Superseded by accepted ADR-007 through ADR-011
- Date: 2026-11-27
- Governing record: [ADR-007](adrs/ADR-007-aws-single-node-k3s.md)

## Recommended topology

Use one x86 burstable EC2 instance running single-node k3s. Prefer `t3a.large`
when the lab permits it and use `t3.large` as the compatibility fallback. A
`t3.medium` is a reduced-capability test profile because 4 GiB is insufficient
for the complete application, PostgreSQL, observability, chaos, and AgentOps
control plane with safe memory headroom.

Provision a dedicated VPC and one public subnet when permitted. Do not create a
NAT Gateway or load balancer. Assign one ephemeral public IPv4 address only while
the instance runs. Allow inbound SSH only from an operator CIDR; access React,
Grafana, and other interfaces through SSH port forwarding. Do not expose ports
5432 or 6443 publicly. Remote inference uses outbound HTTPS.

Use a small encrypted gp3 root volume and a separate encrypted gp3 data volume
mounted for k3s persistent data. Back up PostgreSQL and experiment artifacts to a
private, encrypted, public-access-blocked S3 bucket when IAM permissions allow.
Apply short retention and lifecycle rules.

## Provisional cost envelope

The figures below are planning values from public US East pricing and must be
recalculated for the discovered lab region. They exclude existing lab resources
and any third-party inference charges.

| Candidate | vCPU | RAM | Public compute rate | 120 running hours | 240 running hours | Assessment |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `t3.medium` | 2 | 4 GiB | about $0.0418/hour | $5.02 | $10.03 | Too little memory for the complete stack |
| `t3a.large` | 2 | 8 GiB | about $0.0752/hour | $9.02 | $18.05 | Preferred if permitted |
| `t3.large` | 2 | 8 GiB | about $0.0835/hour | $10.02 | $20.04 | Compatibility fallback |

Additional planning allowances:

- One in-use public IPv4 address: $0.005/hour, or $0.60 for 120 hours.
- 32 GiB total gp3 storage at a representative $0.08/GiB-month: $2.56 per month.
- S3 backups and request allowance: $0.25 for a small, short-retention dataset.

At 120 running hours, the provisional `t3.large` total is approximately $13.43.
At 240 running hours it is approximately $24.05. Therefore 240 hours is a hard
upper planning bound, not a target. Existing-resource burn must be subtracted
before an actual runtime cap is approved.

## Cost controls

- Configure T-family CPU credits as `standard` to prevent surplus-credit charges.
- Install an instance-local automatic shutdown timer with a bounded session
  duration; stopping compute does not stop EBS or S3 charges.
- Use no Elastic IP so the ephemeral address is released when EC2 stops.
- Keep Prometheus, logs, and traces at short retention with hard disk limits.
- Give every chaos experiment a TTL and cleanup finalizer.
- Default tests, offline replay, and automated benchmarks to deterministic mock
  inference. Deployed remote inference follows ADR-025: validated free-only
  OpenRouter routing with hard zero-price ceilings and no paid fallback. Free
  quota exhaustion produces controlled failure or bounded postponement.
- Export a PostgreSQL backup before planned teardown; remove EBS after verification
  when the environment will be idle for an extended period.

## Failure and recovery boundaries

- A single EC2 or k3s-node failure stops the whole platform. This is accepted for
  the budget and must not be described as highly available.
- Restore consists of Terraform recreation, cloud-init bootstrap, Kubernetes
  deployment, EBS reattachment when safe, and PostgreSQL restore from S3.
- Standard CPU-credit depletion can throttle the node and must be observed as a
  resource constraint, not misclassified as an application regression.
- Memory pressure can evict observability workloads. Resource requests, limits,
  priority classes, and disk retention are mandatory.
- AgentOps receives namespace-scoped Kubernetes actions only; it receives no EC2
  termination or IAM-administration capability.
- Chaos defaults exclude the k3s control plane, SSH access path, and backup data.

## Sources

- AWS T3 instance characteristics and public pricing: https://aws.amazon.com/ec2/instance-types/t3/
- AWS EBS gp3 pricing: https://aws.amazon.com/ebs/pricing/
- AWS public IPv4 pricing: https://aws.amazon.com/vpc/pricing/
- AWS S3 pricing: https://aws.amazon.com/s3/pricing/
- AWS burstable-instance credit modes: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-how-to.html

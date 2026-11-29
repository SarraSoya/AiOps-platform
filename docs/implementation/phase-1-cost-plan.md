# Phase 1 AWS cost plan

- Region: `us-east-1`
- Active-session limit: 8 hours
- Phase ceiling: $5.00
- Project planned cap: $40.00
- Reserved project balance: $10.00
- External inference: $0.00

| Resource | Planning rate | Quantity | Phase 1 projection |
| --- | ---: | ---: | ---: |
| EC2 `t3.large` Linux On-Demand | $0.0835/hour | 8 hours | $0.668 |
| In-use public IPv4 | $0.005/hour | 8 hours | $0.040 |
| Encrypted gp3 | $0.08/GiB-month | 50 GiB for 1 month | $4.000 |
| S3 Standard and requests | bounded allowance | small fixtures/evidence | $0.100 |
| **Conservative Phase 1 total** |  |  | **$4.808** |

The active node is stopped after acceptance evidence is collected. Stopped EC2
has no compute or public IPv4 charge, but the 50 GiB of retained encrypted EBS
continues at approximately $4/month. S3 usage is expected to remain below the
allowance because uploads are capped at 25 MiB and evidence expires after 30
days. Cost Explorer is re-read after apply; delayed metering is reported rather
than treated as zero.

Rates were checked against the AWS T3, EBS gp3, and VPC public IPv4 pricing
pages on 2026-11-29. The plan deliberately excludes RDS, ALB, NAT Gateway, EKS,
ECR, and external inference.

## Phase 1 outcome

- Cost Explorer had not posted a charge at the final read on 2026-11-29; AWS
  billing data is delayed.
- Directly observed active sessions totalled less than one hour. The conservative
  runtime estimate is below `$0.09`, including the in-use public IPv4 address.
- The EC2 instance was confirmed `stopped` after acceptance. It has no retained
  public IPv4 or active compute charge.
- Parked cost is approximately `$4/month` for 50 GiB encrypted gp3 plus cents
  for the small versioned S3 objects. No Elastic IP, snapshot, RDS, ALB, NAT,
  ECR, or paid inference resource exists.
- The conservative Phase 1 total remains below `$5`, leaving at least `$35` of
  the planned `$40` envelope and the separate `$10` reserve.

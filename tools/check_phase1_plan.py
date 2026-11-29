"""Fail closed unless a Terraform plan matches the Phase 1 allowlist."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ALLOWED = {
    "aws_ebs_volume",
    "aws_instance",
    "aws_s3_bucket",
    "aws_s3_bucket_lifecycle_configuration",
    "aws_s3_bucket_policy",
    "aws_s3_bucket_public_access_block",
    "aws_s3_bucket_server_side_encryption_configuration",
    "aws_s3_bucket_versioning",
    "aws_s3_object",
    "aws_security_group",
    "aws_volume_attachment",
}


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: check_phase1_plan.py PLAN", file=sys.stderr)
        return 2
    plan = Path(sys.argv[1]).resolve()
    result = subprocess.run(
        ["terraform", "show", "-json", str(plan)], capture_output=True, check=False
    )
    if result.returncode:
        sys.stderr.buffer.write(result.stderr)
        return result.returncode
    payload = json.loads(result.stdout)
    changes = payload.get("resource_changes", [])
    errors: list[str] = []
    for change in changes:
        actions = change["change"]["actions"]
        resource_type = change["type"]
        if actions != ["create"]:
            errors.append(f"{change['address']} has forbidden actions {actions}")
        if resource_type not in ALLOWED:
            errors.append(f"{change['address']} has forbidden type {resource_type}")
    if len(changes) != 11:
        errors.append(f"expected exactly 11 Phase 1 resources, found {len(changes)}")
    if errors:
        print("Phase 1 plan rejected:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("Phase 1 plan accepted: 11 creates, 0 changes, 0 destroys; all types allowlisted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

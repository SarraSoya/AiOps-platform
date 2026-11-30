"""Fail closed unless a Terraform plan matches the Phase 1 allowlist."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {
    "aws_ebs_volume",
    "aws_instance",
    "awscc_s3_bucket",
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
    parser = argparse.ArgumentParser(description="Enforce the Phase 1 Terraform allowlist")
    parser.add_argument("plan", type=Path)
    parser.add_argument("--expected-create-count", type=int)
    parser.add_argument(
        "--allow-bundle-replacement",
        action="store_true",
        help="Allow only the versioned aws_s3_object.bundle deployment update",
    )
    args = parser.parse_args()
    plan = args.plan.resolve()
    result = subprocess.run(
        ["terraform", "show", "-json", str(plan)],
        cwd=ROOT / "infra" / "terraform",
        capture_output=True,
        check=False,
    )
    if result.returncode:
        sys.stderr.buffer.write(result.stderr)
        return result.returncode
    payload = json.loads(result.stdout)
    changes = [
        change
        for change in payload.get("resource_changes", [])
        if change["change"]["actions"] != ["no-op"]
    ]
    errors: list[str] = []
    for change in changes:
        actions = change["change"]["actions"]
        resource_type = change["type"]
        bundle_replacement = (
            args.allow_bundle_replacement
            and change["address"] == "aws_s3_object.bundle"
            and resource_type == "aws_s3_object"
            and actions == ["delete", "create"]
        )
        if actions != ["create"] and not bundle_replacement:
            errors.append(f"{change['address']} has forbidden actions {actions}")
        if resource_type not in ALLOWED:
            errors.append(f"{change['address']} has forbidden type {resource_type}")
    if args.expected_create_count is not None and len(changes) != args.expected_create_count:
        errors.append(
            f"expected exactly {args.expected_create_count} Phase 1 creates, "
            f"found {len(changes)}"
        )
    if errors:
        print("Phase 1 plan rejected:")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"Phase 1 plan accepted: {len(changes)} allowlisted resource changes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

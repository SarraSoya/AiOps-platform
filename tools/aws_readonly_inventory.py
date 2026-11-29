"""Read-only AWS Academy/Vocareum inventory and permission probe.

The script never prints credential values and never creates, changes, or deletes
AWS resources. Permission checks use AWS DryRun APIs or IAM policy simulation.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from aws_env import load_aws_env_file


CANDIDATE_INSTANCE_TYPES = (
    "t3.medium",
    "t3.large",
    "t3a.large",
    "t4g.large",
)

def json_default(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return str(value)


def error_record(error: Exception) -> dict[str, Any]:
    if isinstance(error, ClientError):
        aws_error = error.response.get("Error", {})
        return {
            "ok": False,
            "code": aws_error.get("Code", type(error).__name__),
            "message": aws_error.get("Message", "AWS request failed"),
        }
    return {"ok": False, "code": type(error).__name__, "message": str(error)}


def capture(call: Callable[[], Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "value": call()}
    except (BotoCoreError, ClientError, NoCredentialsError) as error:
        return error_record(error)


def dry_run_result(call: Callable[[], Any]) -> dict[str, Any]:
    try:
        call()
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        if code == "DryRunOperation":
            return {"allowed": True, "code": code}
        return {
            "allowed": False,
            "code": code or type(error).__name__,
            "message": error.response.get("Error", {}).get("Message", "DryRun failed"),
        }
    except BotoCoreError as error:
        return {"allowed": False, "code": type(error).__name__, "message": str(error)}
    return {"allowed": False, "code": "UnexpectedSuccess"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env-file",
        default=".env.aws",
        help="Ignored local file containing temporary AWS environment variables",
    )
    parser.add_argument(
        "--output",
        default="artifacts/aws-inventory.json",
        help="Ignored local JSON report path",
    )
    return parser.parse_args()


def assumed_role_to_iam_arn(arn: str) -> str | None:
    marker = ":assumed-role/"
    if marker not in arn:
        return arn if ":iam::" in arn else None
    prefix, suffix = arn.split(marker, 1)
    role_name = suffix.rsplit("/", 1)[0]
    account_id = prefix.rsplit(":", 1)[-1]
    return f"arn:aws:iam::{account_id}:role/{role_name}"


def main() -> int:
    args = parse_args()
    try:
        load_aws_env_file(Path(args.env_file))
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    session = boto3.Session()
    region = session.region_name
    if not region:
        print(
            "AWS region is not configured. Set AWS_REGION/AWS_DEFAULT_REGION or "
            "configure a region in the selected profile.",
            file=sys.stderr,
        )
        return 2

    credentials = session.get_credentials()
    if credentials is None:
        print(
            "No AWS credentials are available. Configure refreshed temporary "
            "credentials outside the repository; do not paste them into chat.",
            file=sys.stderr,
        )
        return 2

    sts = session.client("sts")
    try:
        identity = sts.get_caller_identity()
    except (BotoCoreError, ClientError, NoCredentialsError) as error:
        print(json.dumps(error_record(error), indent=2), file=sys.stderr)
        return 3

    ec2 = session.client("ec2")
    s3 = session.client("s3")
    quotas = session.client("service-quotas")
    ce = session.client("ce", region_name="us-east-1")

    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "read-only",
        "identity": {
            "account": identity.get("Account"),
            "arn": identity.get("Arn"),
            "user_id": identity.get("UserId"),
        },
        "region": region,
    }

    instances = capture(
        lambda: [
            {
                "instance_id": instance["InstanceId"],
                "type": instance["InstanceType"],
                "state": instance["State"]["Name"],
                "availability_zone": instance["Placement"]["AvailabilityZone"],
                "public_ip_assigned": bool(instance.get("PublicIpAddress")),
                "launch_time": instance.get("LaunchTime"),
            }
            for reservation in ec2.describe_instances()["Reservations"]
            for instance in reservation["Instances"]
        ]
    )
    volumes = capture(
        lambda: [
            {
                "volume_id": volume["VolumeId"],
                "state": volume["State"],
                "size_gib": volume["Size"],
                "type": volume["VolumeType"],
                "encrypted": volume["Encrypted"],
                "availability_zone": volume["AvailabilityZone"],
                "attachments": len(volume.get("Attachments", [])),
            }
            for volume in ec2.describe_volumes()["Volumes"]
        ]
    )
    addresses = capture(
        lambda: [
            {
                "allocation_id": address.get("AllocationId"),
                "associated": bool(address.get("AssociationId")),
            }
            for address in ec2.describe_addresses()["Addresses"]
        ]
    )
    vpcs = capture(
        lambda: [
            {
                "vpc_id": vpc["VpcId"],
                "default": vpc.get("IsDefault", False),
                "state": vpc.get("State"),
            }
            for vpc in ec2.describe_vpcs()["Vpcs"]
        ]
    )
    subnets = capture(
        lambda: [
            {
                "subnet_id": subnet["SubnetId"],
                "vpc_id": subnet["VpcId"],
                "availability_zone": subnet["AvailabilityZone"],
                "available_ip_count": subnet["AvailableIpAddressCount"],
                "auto_public_ipv4": subnet.get("MapPublicIpOnLaunch", False),
            }
            for subnet in ec2.describe_subnets()["Subnets"]
        ]
    )
    snapshots = capture(
        lambda: [
            {
                "snapshot_id": snapshot["SnapshotId"],
                "state": snapshot["State"],
                "volume_size_gib": snapshot["VolumeSize"],
                "encrypted": snapshot["Encrypted"],
                "start_time": snapshot["StartTime"],
            }
            for snapshot in ec2.describe_snapshots(OwnerIds=["self"])["Snapshots"]
        ]
    )
    buckets = capture(
        lambda: [
            {"name": bucket["Name"], "creation_date": bucket["CreationDate"]}
            for bucket in s3.list_buckets()["Buckets"]
        ]
    )
    report["resources"] = {
        "instances": instances,
        "ebs_volumes": volumes,
        "elastic_ips": addresses,
        "vpcs": vpcs,
        "subnets": subnets,
        "owned_snapshots": snapshots,
        "s3_buckets": buckets,
    }

    report["instance_type_offerings"] = capture(
        lambda: sorted(
            {
                offering["InstanceType"]
                for offering in ec2.describe_instance_type_offerings(
                    LocationType="region",
                    Filters=[
                        {
                            "Name": "instance-type",
                            "Values": list(CANDIDATE_INSTANCE_TYPES),
                        }
                    ],
                )["InstanceTypeOfferings"]
            }
        )
    )

    quota_codes = {
        "standard_instance_vcpus": ("ec2", "L-1216C47A"),
        "gp3_storage_tib": ("ebs", "L-7A658B76"),
        "vpcs_per_region": ("vpc", "L-F678F1CE"),
        "elastic_ips_per_region": ("ec2", "L-0263D0A3"),
    }
    report["quotas"] = {
        name: capture(
            lambda service=service, code=code: {
                key: value
                for key, value in quotas.get_service_quota(
                    ServiceCode=service, QuotaCode=code
                )["Quota"].items()
                if key in {"QuotaName", "Value", "Adjustable", "GlobalQuota"}
            }
        )
        for name, (service, code) in quota_codes.items()
    }

    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1).date().isoformat()
    tomorrow = (now + timedelta(days=1)).date().isoformat()
    report["month_to_date_cost"] = capture(
        lambda: ce.get_cost_and_usage(
            TimePeriod={"Start": month_start, "End": tomorrow},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        ).get("ResultsByTime", [])
    )

    usable_subnets: list[dict[str, Any]] = []
    if subnets.get("ok"):
        usable_subnets = subnets.get("value", [])
    probe_subnet = usable_subnets[0] if usable_subnets else None

    permission_probes: dict[str, Any] = {}
    if probe_subnet:
        subnet_id = probe_subnet["subnet_id"]
        az = probe_subnet["availability_zone"]
        images = ec2.describe_images(
            Owners=["amazon"],
            Filters=[
                {
                    "Name": "name",
                    "Values": ["al2023-ami-2023.*-x86_64"],
                },
                {"Name": "state", "Values": ["available"]},
                {"Name": "architecture", "Values": ["x86_64"]},
            ],
        )["Images"]
        images.sort(key=lambda image: image.get("CreationDate", ""), reverse=True)
        if images:
            image_id = images[0]["ImageId"]
            for instance_type in ("t3.medium", "t3.large", "t3a.large"):
                permission_probes[f"run_instances:{instance_type}"] = dry_run_result(
                    lambda selected=instance_type: ec2.run_instances(
                        DryRun=True,
                        ImageId=image_id,
                        InstanceType=selected,
                        MinCount=1,
                        MaxCount=1,
                        SubnetId=subnet_id,
                        CreditSpecification={"CpuCredits": "standard"},
                    )
                )
        permission_probes["create_encrypted_gp3_volume"] = dry_run_result(
            lambda: ec2.create_volume(
                DryRun=True,
                AvailabilityZone=az,
                Size=1,
                VolumeType="gp3",
                Encrypted=True,
            )
        )
        permission_probes["create_security_group"] = dry_run_result(
            lambda: ec2.create_security_group(
                DryRun=True,
                GroupName="agentops-readonly-permission-probe",
                Description="DryRun only; this group is never created",
                VpcId=probe_subnet["vpc_id"],
            )
        )
    else:
        permission_probes["ec2_create_probes"] = {
            "allowed": False,
            "code": "NoReadableSubnet",
            "message": "No readable existing subnet was available for DryRun probes.",
        }

    principal_arn = assumed_role_to_iam_arn(identity.get("Arn", ""))
    if principal_arn:
        iam = session.client("iam")
        permission_probes["iam_policy_simulation"] = capture(
            lambda: iam.simulate_principal_policy(
                PolicySourceArn=principal_arn,
                ActionNames=[
                    "ec2:RunInstances",
                    "ec2:StartInstances",
                    "ec2:StopInstances",
                    "ec2:TerminateInstances",
                    "ec2:CreateVolume",
                    "ec2:DeleteVolume",
                    "ec2:CreateSecurityGroup",
                    "s3:CreateBucket",
                    "s3:PutObject",
                    "s3:GetObject",
                    "s3:DeleteObject",
                    "iam:PassRole",
                ],
            ).get("EvaluationResults", [])
        )
    report["permission_probes"] = permission_probes

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, indent=2, default=json_default),
        encoding="utf-8",
    )
    print(f"Read-only AWS inventory written to {output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

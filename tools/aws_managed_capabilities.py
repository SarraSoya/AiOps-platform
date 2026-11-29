"""Read-only discovery for managed services considered by AgentOps.

This script performs describe/list/get operations, IAM policy simulation, and an
EC2 DryRun for the ARM candidate. It never creates, modifies, or deletes AWS
resources and never logs credential values.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from aws_env import load_aws_env_file
from aws_readonly_inventory import (
    assumed_role_to_iam_arn,
    dry_run_result,
    json_default,
)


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


def collect_rds_options(rds: Any) -> list[dict[str, Any]]:
    wanted = {
        "db.t3.micro",
        "db.t3.small",
        "db.t3.medium",
        "db.t4g.micro",
        "db.t4g.small",
        "db.t4g.medium",
    }
    versions = rds.describe_db_engine_versions(
        Engine="postgres", IncludeAll=False, MaxRecords=100
    ).get("DBEngineVersions", [])
    latest_by_major: dict[str, str] = {}
    for item in versions:
        version = item["EngineVersion"]
        major = version.split(".", 1)[0]
        if major not in {"15", "16", "17"}:
            continue
        current = latest_by_major.get(major)
        version_key = tuple(int(part) for part in version.split(".") if part.isdigit())
        current_key = (
            tuple(int(part) for part in current.split(".") if part.isdigit())
            if current
            else ()
        )
        if version_key > current_key:
            latest_by_major[major] = version

    options: list[dict[str, Any]] = []
    for instance_class in sorted(wanted):
        for engine_version in latest_by_major.values():
            page = rds.describe_orderable_db_instance_options(
                Engine="postgres",
                EngineVersion=engine_version,
                DBInstanceClass=instance_class,
                MaxRecords=100,
            )
            for item in page["OrderableDBInstanceOptions"]:
                options.append(
                    {
                        "instance_class": item["DBInstanceClass"],
                        "engine_version": item["EngineVersion"],
                        "storage_types": item.get("StorageType", "unknown"),
                        "multi_az_capable": item.get("MultiAZCapable", False),
                        "availability_zones": sorted(
                            zone["Name"]
                            for zone in item.get("AvailabilityZones", [])
                        ),
                    }
                )
    return options


def discover_bedrock(bedrock: Any) -> list[dict[str, Any]]:
    summaries = bedrock.list_foundation_models().get("modelSummaries", [])
    relevant_summaries: list[dict[str, Any]] = []
    for summary in summaries:
        inference_types = summary.get("inferenceTypesSupported", [])
        output_modalities = summary.get("outputModalities", [])
        lifecycle = summary.get("modelLifecycle", {}).get("status")
        if lifecycle != "ACTIVE" or "ON_DEMAND" not in inference_types:
            continue
        if not ({"TEXT", "EMBEDDING"} & set(output_modalities)):
            continue
        relevant_summaries.append(summary)

    relevant_summaries.sort(
        key=lambda item: (
            "EMBEDDING" not in item.get("outputModalities", []),
            item.get("providerName") not in {"Amazon", "Anthropic"},
            item.get("modelId", ""),
        )
    )
    probed_ids = {
        item["modelId"]
        for item in relevant_summaries
        if "EMBEDDING" in item.get("outputModalities", [])
        or item.get("providerName") in {"Amazon", "Anthropic"}
    }
    probed_ids = set(sorted(probed_ids)[:25])

    relevant: list[dict[str, Any]] = []
    for summary in relevant_summaries:
        model_id = summary["modelId"]
        if model_id in probed_ids:
            availability = capture(
                lambda selected=model_id: bedrock.get_foundation_model_availability(
                    modelId=selected
                )
            )
        else:
            availability = {"ok": False, "code": "NotProbed"}
        compact_availability: dict[str, Any]
        if availability.get("ok"):
            value = availability["value"]
            compact_availability = {
                key: value.get(key)
                for key in (
                    "agreementAvailability",
                    "authorizationStatus",
                    "entitlementAvailability",
                    "regionAvailability",
                )
            }
        else:
            compact_availability = availability
        relevant.append(
            {
                "model_id": model_id,
                "model_name": summary.get("modelName"),
                "provider": summary.get("providerName"),
                "input_modalities": summary.get("inputModalities", []),
                "output_modalities": output_modalities,
                "streaming": summary.get("responseStreamingSupported", False),
                "availability": compact_availability,
            }
        )
    return relevant


def main() -> int:
    try:
        load_aws_env_file(Path(".env.aws"))
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2

    session = boto3.Session()
    region = session.region_name
    if not region:
        print("AWS_DEFAULT_REGION is required.", file=sys.stderr)
        return 2

    sts = session.client("sts")
    try:
        identity = sts.get_caller_identity()
    except (BotoCoreError, ClientError, NoCredentialsError) as error:
        print(json.dumps(error_record(error), indent=2), file=sys.stderr)
        return 3

    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "read-only",
        "region": region,
    }

    ec2 = session.client("ec2")
    elbv2 = session.client("elbv2")
    rds = session.client("rds")
    s3 = session.client("s3")
    ecr = session.client("ecr")
    bedrock = session.client("bedrock")
    cloudwatch = session.client("cloudwatch")
    logs = session.client("logs")
    lambda_client = session.client("lambda")
    events = session.client("events")
    sqs = session.client("sqs")

    report["existing_resources"] = {
        "load_balancers": capture(
            lambda: [
                {
                    "type": item["Type"],
                    "scheme": item["Scheme"],
                    "state": item["State"]["Code"],
                }
                for item in elbv2.describe_load_balancers().get("LoadBalancers", [])
            ]
        ),
        "target_groups": capture(
            lambda: len(elbv2.describe_target_groups().get("TargetGroups", []))
        ),
        "rds_instances": capture(
            lambda: [
                {
                    "engine": item["Engine"],
                    "engine_version": item["EngineVersion"],
                    "class": item["DBInstanceClass"],
                    "status": item["DBInstanceStatus"],
                    "multi_az": item["MultiAZ"],
                    "publicly_accessible": item["PubliclyAccessible"],
                }
                for item in rds.describe_db_instances().get("DBInstances", [])
            ]
        ),
        "rds_subnet_groups": capture(
            lambda: len(rds.describe_db_subnet_groups().get("DBSubnetGroups", []))
        ),
        "ecr_repositories": capture(
            lambda: len(ecr.describe_repositories().get("repositories", []))
        ),
        "cloudwatch_alarms": capture(
            lambda: len(cloudwatch.describe_alarms(MaxRecords=100).get("MetricAlarms", []))
        ),
        "cloudwatch_metrics_sample": capture(
            lambda: len(cloudwatch.list_metrics().get("Metrics", []))
        ),
        "log_groups": capture(
            lambda: len(logs.describe_log_groups(limit=50).get("logGroups", []))
        ),
        "lambda_functions": capture(
            lambda: len(lambda_client.list_functions(MaxItems=50).get("Functions", []))
        ),
        "event_buses": capture(
            lambda: len(events.list_event_buses(Limit=100).get("EventBuses", []))
        ),
        "event_rules": capture(
            lambda: len(events.list_rules(Limit=100).get("Rules", []))
        ),
        "sqs_queues": capture(
            lambda: len(sqs.list_queues(MaxResults=1000).get("QueueUrls", []))
        ),
        "s3_buckets": capture(lambda: len(s3.list_buckets().get("Buckets", []))),
    }

    report["service_limits"] = {
        "elbv2": capture(lambda: elbv2.describe_account_limits().get("Limits", [])),
        "rds": capture(lambda: rds.describe_account_attributes().get("AccountQuotas", [])),
        "lambda": capture(lambda: lambda_client.get_account_settings().get("AccountLimit", {})),
    }
    report["rds_postgres_options"] = capture(lambda: collect_rds_options(rds))
    report["bedrock_models"] = capture(lambda: discover_bedrock(bedrock))
    report["bedrock_inference_profiles"] = capture(
        lambda: [
            {
                "id": item.get("inferenceProfileId"),
                "name": item.get("inferenceProfileName"),
                "type": item.get("type"),
                "status": item.get("status"),
            }
            for item in bedrock.list_inference_profiles(maxResults=100).get(
                "inferenceProfileSummaries", []
            )
        ]
    )

    subnets = ec2.describe_subnets().get("Subnets", [])
    arm_images = ec2.describe_images(
        Owners=["amazon"],
        Filters=[
            {"Name": "name", "Values": ["al2023-ami-2023.*-arm64"]},
            {"Name": "state", "Values": ["available"]},
            {"Name": "architecture", "Values": ["arm64"]},
        ],
    ).get("Images", [])
    arm_images.sort(key=lambda item: item.get("CreationDate", ""), reverse=True)
    if subnets and arm_images:
        report["t4g_large_dry_run"] = dry_run_result(
            lambda: ec2.run_instances(
                DryRun=True,
                ImageId=arm_images[0]["ImageId"],
                InstanceType="t4g.large",
                MinCount=1,
                MaxCount=1,
                SubnetId=subnets[0]["SubnetId"],
                CreditSpecification={"CpuCredits": "standard"},
            )
        )
    else:
        report["t4g_large_dry_run"] = {
            "allowed": False,
            "code": "NoSubnetOrArmImage",
        }

    actions = [
        "ec2:RunInstances",
        "ec2:StartInstances",
        "ec2:StopInstances",
        "ec2:TerminateInstances",
        "ec2:CreateVolume",
        "ec2:DeleteVolume",
        "elasticloadbalancing:CreateLoadBalancer",
        "elasticloadbalancing:CreateTargetGroup",
        "elasticloadbalancing:RegisterTargets",
        "elasticloadbalancing:DeleteLoadBalancer",
        "rds:CreateDBInstance",
        "rds:ModifyDBInstance",
        "rds:DeleteDBInstance",
        "rds:CreateDBSubnetGroup",
        "rds:CreateDBParameterGroup",
        "s3:CreateBucket",
        "s3:PutObject",
        "s3:GetObject",
        "s3:DeleteObject",
        "ecr:CreateRepository",
        "ecr:GetAuthorizationToken",
        "ecr:BatchCheckLayerAvailability",
        "ecr:InitiateLayerUpload",
        "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload",
        "ecr:PutImage",
        "bedrock:ListFoundationModels",
        "bedrock:InvokeModel",
        "bedrock:InvokeModelWithResponseStream",
        "cloudwatch:GetMetricData",
        "cloudwatch:PutMetricData",
        "cloudwatch:PutMetricAlarm",
        "logs:CreateLogGroup",
        "logs:PutLogEvents",
        "logs:StartQuery",
        "lambda:CreateFunction",
        "lambda:InvokeFunction",
        "lambda:DeleteFunction",
        "events:PutRule",
        "events:PutTargets",
        "events:DeleteRule",
        "sqs:CreateQueue",
        "sqs:SendMessage",
        "sqs:ReceiveMessage",
        "sqs:DeleteQueue",
        "iam:PassRole",
        "iam:CreateServiceLinkedRole",
    ]
    principal_arn = assumed_role_to_iam_arn(identity.get("Arn", ""))
    if principal_arn:
        iam = session.client("iam")
        report["iam_simulation"] = capture(
            lambda: [
                {
                    "action": item["EvalActionName"],
                    "decision": item["EvalDecision"],
                    "missing_context": item.get("MissingContextValues", []),
                }
                for item in iam.simulate_principal_policy(
                    PolicySourceArn=principal_arn,
                    ActionNames=actions,
                ).get("EvaluationResults", [])
            ]
        )
    else:
        report["iam_simulation"] = {
            "ok": False,
            "code": "UnsupportedPrincipalArn",
        }

    output = Path("artifacts/aws-managed-capabilities.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, indent=2, default=json_default),
        encoding="utf-8",
    )
    print(f"Read-only managed-service report written to {output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

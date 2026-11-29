"""Read the active Learner Lab role policy conditions without exposing secrets."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from aws_env import load_aws_env_file
from aws_readonly_inventory import assumed_role_to_iam_arn


def main() -> int:
    try:
        load_aws_env_file(Path(".env.aws"))
        session = boto3.Session()
        identity = session.client("sts").get_caller_identity()
        role_arn = assumed_role_to_iam_arn(identity["Arn"])
        if not role_arn or ":role/" not in role_arn:
            raise ValueError("The active identity is not an assumed IAM role")
        role_name = role_arn.split(":role/", 1)[1]
        iam = session.client("iam")

        documents: list[dict[str, Any]] = []
        for policy_name in iam.list_role_policies(RoleName=role_name).get(
            "PolicyNames", []
        ):
            response = iam.get_role_policy(
                RoleName=role_name, PolicyName=policy_name
            )
            documents.append(
                {
                    "source": "inline",
                    "name": policy_name,
                    "document": response["PolicyDocument"],
                }
            )

        for attached in iam.list_attached_role_policies(RoleName=role_name).get(
            "AttachedPolicies", []
        ):
            policy = iam.get_policy(PolicyArn=attached["PolicyArn"])["Policy"]
            version = iam.get_policy_version(
                PolicyArn=attached["PolicyArn"],
                VersionId=policy["DefaultVersionId"],
            )["PolicyVersion"]
            document = version["Document"]
            if isinstance(document, str):
                document = json.loads(unquote(document))
            documents.append(
                {
                    "source": "attached",
                    "name": attached["PolicyName"],
                    "document": document,
                }
            )

        output = Path("artifacts/aws-role-policies.json")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(documents, indent=2), encoding="utf-8")
        print(f"Read-only role-policy report written to {output.resolve()}")
        return 0
    except (BotoCoreError, ClientError, ValueError) as error:
        code = (
            error.response.get("Error", {}).get("Code")
            if isinstance(error, ClientError)
            else type(error).__name__
        )
        print(f"Role policy discovery failed: {code}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

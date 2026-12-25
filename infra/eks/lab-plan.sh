#!/usr/bin/env bash
# Run from the checked-out lab profile in a cloud shell using the current lab session.
set -euo pipefail
set +x
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export AWS_DEFAULT_REGION=us-east-1
caller=$(aws sts get-caller-identity --query Arn --output text)
[[ "$caller" == arn:aws:sts::*:assumed-role/voclabs/* ]] || { echo "Wrong session for PassRole"; exit 1; }
export TF_VAR_account_id=$(aws sts get-caller-identity --query Account --output text)
export TF_VAR_admin_role="arn:aws:iam::$TF_VAR_account_id:role/LabRole"
export TF_VAR_kubernetes_version=1.36
export TF_VAR_cluster_role_arn=$(aws iam list-roles --query "Roles[?contains(RoleName,'LabEksClusterRole')].Arn | [0]" --output text)
export TF_VAR_node_role_arn=$(aws iam list-roles --query "Roles[?contains(RoleName,'LabEksNodeRole')].Arn | [0]" --output text)
[[ "$TF_VAR_cluster_role_arn" == arn:aws:iam::*:role/*LabEksClusterRole-* ]]
[[ "$TF_VAR_node_role_arn" == arn:aws:iam::*:role/*LabEksNodeRole-* ]]
mkdir -p ../../artifacts/primary-review
for role in "$TF_VAR_cluster_role_arn" "$TF_VAR_node_role_arn"; do
  aws iam simulate-principal-policy \
    --policy-source-arn "arn:aws:iam::$TF_VAR_account_id:role/voclabs" \
    --action-names iam:PassRole --resource-arns "$role" \
    --context-entries ContextKeyName=iam:PassedToService,ContextKeyValues=eks.amazonaws.com,ContextKeyType=string \
    --output json > "../../artifacts/primary-review/passrole-${role##*/}.json"
  python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert all(x["EvalDecision"]=="allowed" and not x.get("MissingContextValues") for x in r["EvaluationResults"]), "PassRole simulation unresolved or denied"' "../../artifacts/primary-review/passrole-${role##*/}.json"
done
aws iam simulate-principal-policy \
  --policy-source-arn "arn:aws:iam::$TF_VAR_account_id:role/voclabs" \
  --action-names eks:CreateCluster eks:CreateNodegroup eks:CreateAccessEntry eks:AssociateAccessPolicy ec2:AuthorizeSecurityGroupIngress logs:CreateLogGroup \
  --output json > ../../artifacts/primary-review/actions.json
python3 -c 'import json; r=json.load(open("../../artifacts/primary-review/actions.json")); assert all(x["EvalDecision"]=="allowed" and not x.get("MissingContextValues") for x in r["EvaluationResults"]), "IAM simulation unresolved or denied"'
instance=$(aws ec2 describe-instances --filters Name=instance-state-name,Values=running Name=instance-type,Values=t3.large --query 'Reservations[].Instances[].InstanceId' --output text)
[[ "$instance" =~ ^i-[a-f0-9]+$ ]] || { echo "Expected exactly one administration host"; exit 1; }
vpc=$(aws ec2 describe-instances --instance-ids "$instance" --query 'Reservations[0].Instances[0].VpcId' --output text)
export TF_VAR_admin_sg=$(aws ec2 describe-instances --instance-ids "$instance" --query 'Reservations[0].Instances[0].SecurityGroups[0].GroupId' --output text)
export TF_VAR_worker_subnets=$(aws ec2 describe-subnets --filters Name=vpc-id,Values="$vpc" Name=availability-zone,Values=us-east-1a,us-east-1b --query 'Subnets[].SubnetId' --output json)
: "${TF_VAR_ebs_csi_role_arn:?An approved EBS CSI Pod Identity role is required}"
: "${TF_VAR_broker_role_arn:?An approved broker Pod Identity role is required}"
terraform init -backend=false
terraform validate
terraform plan -input=false -out=primary.plan
terraform show -no-color primary.plan > ../../artifacts/primary-review/plan.txt
terraform show -json primary.plan > ../../artifacts/primary-review/plan.json
terraform show -json primary.plan | python3 -c '
import json,sys
plan=json.load(sys.stdin)
for item in plan["resource_changes"]:
    if item["mode"]=="managed" and (item["type"].startswith("aws_iam_") or item["change"]["actions"] != ["create"]):
        sys.exit("Unexpected plan action: "+item["address"])
'
sha256sum primary.plan > ../../artifacts/primary-review/plan.sha256
git rev-parse HEAD > ../../artifacts/primary-review/commit.txt
echo "Review files: artifacts/primary-review. No apply was performed. Keep primary.plan and state private."

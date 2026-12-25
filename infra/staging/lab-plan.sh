#!/usr/bin/env bash
# Run from the checked-out lab profile in a cloud shell using the current lab session.
set -euo pipefail
umask 077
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
instance=$(aws ec2 describe-instances --filters Name=instance-state-name,Values=running Name=instance-type,Values=t3.large --query 'Reservations[].Instances[].InstanceId' --output text)
[[ "$instance" =~ ^i-[a-f0-9]+$ ]] || { echo "Expected exactly one administration host"; exit 1; }
vpc=$(aws ec2 describe-instances --instance-ids "$instance" --query 'Reservations[0].Instances[0].VpcId' --output text)
export TF_VAR_admin_sg=$(aws ec2 describe-instances --instance-ids "$instance" --query 'Reservations[0].Instances[0].SecurityGroups[0].GroupId' --output text)
export TF_VAR_worker_subnets=$(aws ec2 describe-subnets --filters Name=vpc-id,Values="$vpc" Name=availability-zone,Values=us-east-1a,us-east-1b --query 'Subnets[].SubnetId' --output json)
terraform init -backend=false
terraform validate
terraform plan -input=false -out=lab.plan
terraform show -json lab.plan | python3 -c '
import json,sys
plan=json.load(sys.stdin)
for item in plan["resource_changes"]:
    if item["mode"]=="managed" and (item["type"].startswith("aws_iam_") or item["change"]["actions"] != ["create"]):
        sys.exit("Unexpected plan action: "+item["address"])
'

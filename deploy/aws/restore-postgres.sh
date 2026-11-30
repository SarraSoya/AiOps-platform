#!/usr/bin/env bash
set -Eeuo pipefail

: "${S3_BUCKET:?S3_BUCKET is required}"
: "${BACKUP_ID:?BACKUP_ID in YYYYMMDDTHHMMSSZ form is required}"
if [[ ! "$BACKUP_ID" =~ ^[0-9]{8}T[0-9]{6}Z$ ]]; then
  echo "invalid BACKUP_ID" >&2
  exit 2
fi
if [[ "${AGENTOPS_RESTORE_CONFIRM:-}" != "restore-${BACKUP_ID}" ]]; then
  echo "set AGENTOPS_RESTORE_CONFIRM=restore-${BACKUP_ID} to authorize replacement" >&2
  exit 2
fi

work="$(mktemp -d /var/lib/agentops/restore.XXXXXX)"
trap 'rm -rf -- "$work"' EXIT
aws s3 cp "s3://${S3_BUCKET}/backups/postgres/${BACKUP_ID}/database.sql.gz" "$work/database.sql.gz"
aws s3 cp "s3://${S3_BUCKET}/backups/postgres/${BACKUP_ID}/manifest.json" "$work/manifest.json"
expected="$(sed -n 's/.*"sha256":"\([0-9a-f]\{64\}\)".*/\1/p' "$work/manifest.json")"
actual="$(sha256sum "$work/database.sql.gz" | awk '{print $1}')"
[[ -n "$expected" && "$expected" == "$actual" ]] || { echo "backup checksum mismatch" >&2; exit 1; }

for deployment in rag-api ingestion-worker incident-intake agentops-orchestrator chaos-controller; do
  k3s kubectl -n target-app scale "deployment/${deployment}" --replicas=0
done
k3s kubectl -n target-app exec deployment/postgres -- psql --username=agentops --dbname=agentops \
  --set ON_ERROR_STOP=on --command='DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
gunzip -c "$work/database.sql.gz" | k3s kubectl -n target-app exec -i deployment/postgres -- \
  psql --username=agentops --dbname=agentops --set ON_ERROR_STOP=on
k3s kubectl -n target-app exec deployment/postgres -- \
  psql --username=agentops --dbname=agentops --tuples-only --command='SELECT max(version) FROM schema_migrations;'
for deployment in rag-api incident-intake agentops-orchestrator chaos-controller ingestion-worker; do
  k3s kubectl -n target-app scale "deployment/${deployment}" --replicas=1
done
printf 'restored=%s sha256=%s\n' "$BACKUP_ID" "$actual"

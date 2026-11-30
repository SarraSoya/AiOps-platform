#!/usr/bin/env bash
set -Eeuo pipefail

: "${S3_BUCKET:?S3_BUCKET is required}"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup="/var/lib/agentops/evidence/agentops-${stamp}.sql.gz"
manifest="${backup}.json"

mkdir -p /var/lib/agentops/evidence
k3s kubectl -n target-app exec deployment/postgres -- \
  pg_dump --username=agentops --dbname=agentops --clean --if-exists --no-owner \
  | gzip -9 >"$backup"
checksum="$(sha256sum "$backup" | awk '{print $1}')"
printf '{"created_at":"%s","sha256":"%s","database":"agentops","format":"sql.gz"}\n' \
  "$stamp" "$checksum" >"$manifest"
aws s3 cp "$backup" "s3://${S3_BUCKET}/backups/postgres/${stamp}/database.sql.gz" --sse AES256
aws s3 cp "$manifest" "s3://${S3_BUCKET}/backups/postgres/${stamp}/manifest.json" --sse AES256
printf 'backup=%s sha256=%s\n' "$stamp" "$checksum"

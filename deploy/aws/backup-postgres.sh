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
gzip -t "$backup"
checksum="$(sha256sum "$backup" | awk '{print $1}')"
verify_db="agentops_backup_verify_${stamp//[^0-9]/}"
k3s kubectl -n target-app exec deployment/postgres -- \
  createdb --username=agentops "$verify_db"
cleanup_verify() {
  k3s kubectl -n target-app exec deployment/postgres -- \
    dropdb --username=agentops --if-exists --force "$verify_db" >/dev/null 2>&1 || true
}
trap cleanup_verify EXIT
gunzip -c "$backup" | k3s kubectl -n target-app exec -i deployment/postgres -- \
  psql --username=agentops --dbname="$verify_db" --set ON_ERROR_STOP=on >/dev/null
verified_schema="$(k3s kubectl -n target-app exec deployment/postgres -- \
  psql --username=agentops --dbname="$verify_db" --tuples-only --no-align \
  --command='SELECT max(version) FROM schema_migrations;')"
verified_documents="$(k3s kubectl -n target-app exec deployment/postgres -- \
  psql --username=agentops --dbname="$verify_db" --tuples-only --no-align \
  --command='SELECT count(*) FROM documents;')"
[[ "$verified_schema" =~ ^[0-9]+$ && "$verified_documents" =~ ^[0-9]+$ ]]
cleanup_verify
trap - EXIT
printf '{"created_at":"%s","sha256":"%s","database":"agentops","format":"sql.gz"}\n' \
  "$stamp" "$checksum" >"$manifest"
aws s3 cp "$backup" "s3://${S3_BUCKET}/backups/postgres/${stamp}/database.sql.gz" --sse AES256
aws s3 cp "$manifest" "s3://${S3_BUCKET}/backups/postgres/${stamp}/manifest.json" --sse AES256
printf 'backup=%s sha256=%s schema_version=%s documents=%s restore_verified=true\n' \
  "$stamp" "$checksum" "$verified_schema" "$verified_documents"

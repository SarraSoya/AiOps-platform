#!/usr/bin/env bash
set -Eeuo pipefail

lease_dir=/var/lib/agentops/chaos-leases
mkdir -p "$lease_dir"
now="$(date +%s)"
shopt -s nullglob
for lease in "$lease_dir"/*.lease; do
  expires="$(sed -n 's/.*"expires_at": *\([0-9][0-9]*\).*/\1/p' "$lease")"
  if [[ "$expires" =~ ^[0-9]+$ ]] && (( expires <= now )); then
    rm -f -- "$lease"
  fi
done

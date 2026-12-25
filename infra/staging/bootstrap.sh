#!/usr/bin/env bash
# Run on the trusted SSM host using the approved staging kubeconfig.
set -euo pipefail
set +x
umask 077
endpoint=$(aws eks describe-cluster --region us-east-1 --name agentops-staging --query cluster.endpoint --output text)
[[ "$endpoint" == https://* && "$endpoint" != https://None ]]
[[ "$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')" == "$endpoint" ]]
for ns in target-app agentops observability; do
  kubectl create namespace "$ns" --dry-run=client -o yaml | kubectl apply -f -
done
kubectl label namespace target-app agentops.io/monitoring=enabled --overwrite
kubectl label namespace agentops agentops.io/control-plane=true --overwrite
if [[ "${APPLICATIONS:-false}" == false ]]; then
  for name in alertmanager-webhook grafana-admin; do
    [[ -z "$(kubectl -n observability get secret "$name" --ignore-not-found -o name)" ]] || exit 1
  done
  openssl rand -hex 32 | sed 's/^/token=/' | kubectl -n observability create secret generic alertmanager-webhook --from-env-file=/dev/stdin
  { echo username=admin; openssl rand -hex 32 | sed 's/^/password=/'; } | kubectl -n observability create secret generic grafana-admin --from-env-file=/dev/stdin
  exit 0
fi
echo "Application bootstrap requires a verified private database and broker. Refusing to generate disconnected credentials." >&2
exit 1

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
password() { openssl rand -hex 32; }
secret() {
  kubectl -n "$1" create secret generic "$2" --from-env-file=/dev/stdin
}
# Never rotate individual copies during an upgrade.
for pair in target-app/staging-db target-app/rag-runtime agentops/agentops-runtime observability/alertmanager-webhook observability/grafana-admin; do
  existing=$(kubectl -n "${pair%/*}" get secret "${pair#*/}" --ignore-not-found -o name)
  [[ -z "$existing" ]] || { echo "Existing secret $pair. Review before resuming bootstrap." >&2; exit 1; }
done
db=$(password)
hook=$(password)
url="postgresql://agentops:$db@postgres.target-app.svc:5432/agentops"
echo "password=$db" | secret target-app staging-db
echo "DATABASE_URL=$url" | secret target-app rag-runtime
{
  echo "DATABASE_URL=$url"
  echo "ALERTMANAGER_WEBHOOK_TOKEN=$hook"
  echo "TRUSTED_GATEWAY_TOKEN=$(password)"
} | secret agentops agentops-runtime
echo "token=$hook" | secret observability alertmanager-webhook
{
  echo username=admin
  echo "password=$(password)"
} | secret observability grafana-admin

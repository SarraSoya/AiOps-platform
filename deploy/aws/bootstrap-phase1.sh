#!/usr/bin/env bash
set -Eeuo pipefail

exec > >(tee -a /var/log/agentops-bootstrap.log) 2>&1

upload_evidence() {
  local result=$?
  mkdir -p /var/lib/agentops/evidence
  cp /var/log/agentops-bootstrap.log /var/lib/agentops/evidence/bootstrap.log || true
  printf '{"bootstrap_exit_code":%s,"bundle_sha256":"%s","external_inference_cost_usd":0}\n' "$result" "$BUNDLE_SHA256" > /var/lib/agentops/evidence/bootstrap-result.json
  aws s3 cp /var/lib/agentops/evidence/ "s3://${S3_BUCKET}/phase1-evidence/${BUNDLE_SHA256}/" --recursive --sse AES256 || true
  return "$result"
}
trap upload_evidence EXIT

cat >/etc/systemd/system/agentops-autostop.service <<'UNIT'
[Unit]
Description=Stop the Phase 1 EC2 node at its cost deadline
[Service]
Type=oneshot
ExecStart=/usr/sbin/shutdown -h now
UNIT
cat >/etc/systemd/system/agentops-autostop.timer <<UNIT
[Unit]
Description=Eight-hour AgentOps Phase 1 cost guard
[Timer]
OnActiveSec=${MAX_RUNTIME_HOURS}h
Unit=agentops-autostop.service
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now agentops-autostop.timer

dnf install -y docker unzip
systemctl enable --now docker

volume_serial="${DATA_VOLUME_ID//-/}"
data_device="/dev/disk/by-id/nvme-Amazon_Elastic_Block_Store_${volume_serial}"
for _ in $(seq 1 120); do
  [[ -e "$data_device" ]] && break
  sleep 2
done
if [[ ! -e "$data_device" ]]; then
  echo "Dedicated data volume did not attach" >&2
  exit 1
fi
if ! blkid "$data_device" >/dev/null 2>&1; then
  mkfs.ext4 -F "$data_device"
fi
mkdir -p /var/lib/agentops
if ! mountpoint -q /var/lib/agentops; then
  mount "$data_device" /var/lib/agentops
fi
grep -q "$volume_serial" /etc/fstab || echo "$data_device /var/lib/agentops ext4 defaults,nofail 0 2" >> /etc/fstab
mkdir -p /var/lib/agentops/postgres /var/lib/agentops/evidence
chmod 0777 /var/lib/agentops/postgres

curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION="v1.31.4+k3s1" INSTALL_K3S_EXEC="server --write-kubeconfig-mode=600" sh -
systemctl enable --now k3s

mkdir -p /opt/agentops
aws s3 cp "s3://${S3_BUCKET}/${BUNDLE_KEY}" /opt/agentops/phase1.zip
echo "${BUNDLE_SHA256}  /opt/agentops/phase1.zip" | sha256sum --check
rm -rf /opt/agentops/source
mkdir -p /opt/agentops/source
unzip -o /opt/agentops/phase1.zip -d /opt/agentops/source
cd /opt/agentops/source

install -m 0755 deploy/aws/agentops-chaos-watchdog.sh /usr/local/sbin/agentops-chaos-watchdog
cat >/etc/systemd/system/agentops-chaos-watchdog.service <<'UNIT'
[Unit]
Description=Expire AgentOps-owned chaos lease markers
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/agentops-chaos-watchdog
UNIT
cat >/etc/systemd/system/agentops-chaos-watchdog.timer <<'UNIT'
[Unit]
Description=Independent AgentOps chaos cleanup watchdog
[Timer]
OnBootSec=30s
OnUnitActiveSec=15s
Unit=agentops-chaos-watchdog.service
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now agentops-chaos-watchdog.timer

image_tag="mvp-${BUNDLE_SHA256:0:12}"
backend_image="agentops-backend:${image_tag}"
web_image="agentops-web:${image_tag}"
DOCKER_BUILDKIT=0 docker build --no-cache --file apps/backend/Dockerfile --tag "$backend_image" .
DOCKER_BUILDKIT=0 docker build --no-cache --tag "$web_image" apps/web
docker save "$backend_image" "$web_image" | k3s ctr images import -

k3s kubectl create namespace target-app --dry-run=client -o yaml | k3s kubectl apply -f -
if ! k3s kubectl -n target-app get secret phase1-secrets >/dev/null 2>&1; then
  db_password="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  database_url="postgresql://agentops:${db_password}@postgres:5432/agentops"
  k3s kubectl -n target-app create secret generic phase1-secrets \
    --from-literal="POSTGRES_PASSWORD=${db_password}" \
    --from-literal="DATABASE_URL=${database_url}" \
    --from-literal="CHAOS_SIGNING_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
fi
if [[ -z "$(k3s kubectl -n target-app get secret phase1-secrets -o jsonpath='{.data.CHAOS_SIGNING_KEY}' 2>/dev/null)" ]]; then
  chaos_key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
  k3s kubectl -n target-app patch secret phase1-secrets --type merge \
    -p "{\"stringData\":{\"CHAOS_SIGNING_KEY\":\"${chaos_key}\"}}"
fi
openrouter_key="$(aws ssm get-parameter --name '/agentops/openrouter/api-key' --with-decryption --query Parameter.Value --output text)"
test -n "$openrouter_key"
k3s kubectl -n target-app create secret generic openrouter-inference \
  --from-literal="OPENROUTER_API_KEY=${openrouter_key}" \
  --dry-run=client -o yaml | k3s kubectl apply -f - >/dev/null
unset openrouter_key
sed -e "s|__AWS_REGION__|${AWS_REGION}|g" -e "s|__S3_BUCKET__|${S3_BUCKET}|g" \
  -e "s|__INCIDENT_QUEUE_URL__|${INCIDENT_QUEUE_URL}|g" \
  -e "s|__PERSISTENT_MONTHLY_USD__|${PERSISTENT_MONTHLY_USD}|g" \
  -e "s|__BOUNDED_SESSION_USD__|${BOUNDED_SESSION_USD}|g" \
  -e "s|__PLANNED_MAXIMUM_USD__|${PLANNED_MAXIMUM_USD}|g" \
  -e "s|__BACKEND_IMAGE__|${backend_image}|g" -e "s|__WEB_IMAGE__|${web_image}|g" \
  deploy/kubernetes/phase1.yaml > /opt/agentops/phase1.rendered.yaml
k3s kubectl apply -f /opt/agentops/phase1.rendered.yaml
k3s kubectl -n target-app rollout status deployment/postgres --timeout=180s
k3s kubectl -n target-app rollout status deployment/s3-broker --timeout=180s
k3s kubectl -n target-app rollout status deployment/rag-api --timeout=180s
k3s kubectl -n target-app rollout status deployment/rag-web --timeout=180s
k3s kubectl -n target-app rollout status deployment/incident-intake --timeout=180s

k3s kubectl -n target-app delete job phase1-integration --ignore-not-found
cat >/opt/agentops/integration-job.yaml <<'YAML'
apiVersion: batch/v1
kind: Job
metadata: { name: phase1-integration, namespace: target-app }
spec:
  backoffLimit: 0
  template:
    metadata: { labels: { app: phase1-integration } }
    spec:
      restartPolicy: Never
      containers:
        - name: tests
          image: __BACKEND_IMAGE__
          imagePullPolicy: Never
          command: ["python", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"]
          env:
            - { name: AGENTOPS_AUTOMATED_TEST, value: "true" }
            - { name: INFERENCE_MODE, value: "mock" }
          envFrom:
            - { configMapRef: { name: phase1-config } }
            - { secretRef: { name: phase1-secrets } }
YAML
sed -i "s|__BACKEND_IMAGE__|${backend_image}|g" /opt/agentops/integration-job.yaml
k3s kubectl apply -f /opt/agentops/integration-job.yaml
if ! k3s kubectl -n target-app wait --for=condition=complete job/phase1-integration --timeout=180s; then
  k3s kubectl -n target-app logs job/phase1-integration | tee /var/lib/agentops/evidence/integration-tests.log
  exit 1
fi
k3s kubectl -n target-app logs job/phase1-integration | tee /var/lib/agentops/evidence/integration-tests.log

k3s kubectl -n target-app scale deployment/ingestion-worker --replicas=1
k3s kubectl -n target-app rollout status deployment/ingestion-worker --timeout=180s
python3 tools/phase1_acceptance.py http://127.0.0.1 | tee /var/lib/agentops/evidence/acceptance.json
k3s kubectl -n target-app get pods -o wide > /var/lib/agentops/evidence/pods.txt
k3s kubectl -n target-app get all > /var/lib/agentops/evidence/kubernetes-resources.txt

echo "Phase 1 bootstrap and deployed acceptance completed"


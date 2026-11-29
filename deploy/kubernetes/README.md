# Kubernetes deployment

`phase1.yaml` deploys the AWS-first RAG slice to single-node k3s. Generated
database secrets are created on the node and never committed. kind remains the
local portability reference; k3s is the AWS target.

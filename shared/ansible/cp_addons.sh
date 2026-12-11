#!/bin/bash
# roles: control plane only, AFTER workers have joined.
# Installs CNI (flannel) + KubeVirt v1.4.0 (THE FIX) + CDI + Cluster API (CAPK).
# Idempotent-ish (kubectl apply is safe to re-run).
set -uxo pipefail
export KUBECONFIG=/root/.kube/config

# ---- CNI: flannel (so all nodes go Ready) ----
kubectl apply -f https://github.com/flannel-io/flannel/releases/latest/download/kube-flannel.yml
kubectl wait --for=condition=Ready node --all --timeout=300s || true

# ---- KubeVirt v1.4.0 (pinned: 'latest' v1.9.x has a virt-handler cert bug that
#      prevents VMs from booting; v1.4.0 is the proven-good version) ----
KV=v1.4.0
kubectl apply -f https://github.com/kubevirt/kubevirt/releases/download/${KV}/kubevirt-operator.yaml
kubectl apply -f https://github.com/kubevirt/kubevirt/releases/download/${KV}/kubevirt-cr.yaml
kubectl -n kubevirt wait kv kubevirt --for=condition=Available --timeout=600s

# ---- CDI ----
CDI=$(curl -fsSL https://api.github.com/repos/kubevirt/containerized-data-importer/releases/latest \
  | grep '"tag_name"' | head -1 | cut -d'"' -f4)
kubectl apply -f https://github.com/kubevirt/containerized-data-importer/releases/download/${CDI}/cdi-operator.yaml
kubectl apply -f https://github.com/kubevirt/containerized-data-importer/releases/download/${CDI}/cdi-cr.yaml

# ---- clusterctl + Cluster API + KubeVirt provider (CAPK) ----
if ! command -v clusterctl >/dev/null; then
  curl -fsSL -o /usr/local/bin/clusterctl \
    https://github.com/kubernetes-sigs/cluster-api/releases/download/v1.8.5/clusterctl-linux-amd64
  chmod +x /usr/local/bin/clusterctl
fi
# yq (used by workload_cluster.sh to patch VM sizes)
if ! command -v yq >/dev/null; then
  curl -fsSL https://github.com/mikefarah/yq/releases/download/v4.44.3/yq_linux_amd64 -o /usr/local/bin/yq
  chmod +x /usr/local/bin/yq
fi
export EXP_CLUSTER_RESOURCE_SET=true CLUSTER_TOPOLOGY=true
clusterctl init --infrastructure kubevirt || true
kubectl -n capi-system  wait --for=condition=Available deploy --all --timeout=300s || true
kubectl -n capk-system  wait --for=condition=Available deploy --all --timeout=300s || true

echo "=== MANAGEMENT CLUSTER READY ==="
kubectl get nodes
echo "kubevirt: $(kubectl -n kubevirt get kv kubevirt -o jsonpath='{.status.phase} {.status.operatorVersion}')"
echo "CP_ADDONS_DONE"

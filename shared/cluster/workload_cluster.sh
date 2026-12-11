#!/bin/bash
# Create the WORKLOAD cluster for one CA scenario: a Cluster API cluster whose
# worker "nodes" are KubeVirt VMs of the scenario's size. The MachineDeployment
# is annotated with the autoscaler's min/max — these bounds + the autoscaler
# Deployment are what add and remove nodes.
#
# Usage:  SCENARIO_ENV=<scenarios .env> SCENARIO=1 ./workload_cluster.sh   (1=small, 2=medium, 3=large)
#   SCENARIO_ENV defaults to ca/e1/scenarios.env; the E2 and CA-NAP runners pass
#   ca/e2/scenarios_e2.env and ca-nap/scenarios_nap.env. If the .env sets
#   WORKER_INIT, the pool starts at that size instead of WORKER_MIN.
set -uxo pipefail
export KUBECONFIG=/root/.kube/config
cd "$(dirname "$0")"             # shared/cluster (holds the cached kube-flannel.yml)
SCENARIO_ENV="${SCENARIO_ENV:-../../ca/e1/scenarios.env}"
source "$SCENARIO_ENV"            # sets VM_CPU, VM_MEM_GB, WORKER_MIN/MAX, NODE_LABEL [, WORKER_INIT]

CLUSTER_NAME="${WL_CLUSTER_NAME:-e1-ca-s${SCENARIO:-1}}"   # caller may override (unique per rep)
K8S_VERSION="v1.26.0"   # must match an available CAPK node image (quay.io/capk/ubuntu-2004-container-disk)
MD="${CLUSTER_NAME}-md-0"

# CAPK required template variables:
export CRI_PATH="/var/run/containerd/containerd.sock"
export NODE_VM_IMAGE_TEMPLATE="quay.io/capk/ubuntu-2004-container-disk:${K8S_VERSION}"

# ---------- generate base manifest (default VMs are 2c/4Gi) ----------
clusterctl generate cluster "${CLUSTER_NAME}" \
  --infrastructure kubevirt \
  --kubernetes-version "${K8S_VERSION}" \
  --control-plane-machine-count 1 \
  --worker-machine-count "${WORKER_INIT:-$WORKER_MIN}" \
  > /root/${CLUSTER_NAME}.yaml

# ---------- patch the WORKER VM size to the scenario's machine type ----------
# (the control-plane VM stays small; only the autoscaled worker pool must match
#  the paper's node size = VM_CPU vCPU / VM_MEM_GB GB)
export MD VM_CPU
export MEM_STR="${VM_MEM_GB}Gi"
yq -i '(select(.kind=="KubevirtMachineTemplate" and .metadata.name==strenv(MD)) | .spec.template.spec.virtualMachineTemplate.spec.template.spec.domain.cpu.cores) = env(VM_CPU)' /root/${CLUSTER_NAME}.yaml
yq -i '(select(.kind=="KubevirtMachineTemplate" and .metadata.name==strenv(MD)) | .spec.template.spec.virtualMachineTemplate.spec.template.spec.domain.memory.guest) = strenv(MEM_STR)' /root/${CLUSTER_NAME}.yaml

# Bump the nested CONTROL-PLANE VM (default 2c/4Gi is too small for the full E1
# workload's ~2467 objects). This VM is infrastructure overhead, not a paper node.
export CPT="${CLUSTER_NAME}-control-plane" CP_CPU=4 CP_MEM="8Gi"
yq -i '(select(.kind=="KubevirtMachineTemplate" and .metadata.name==strenv(CPT)) | .spec.template.spec.virtualMachineTemplate.spec.template.spec.domain.cpu.cores) = env(CP_CPU)' /root/${CLUSTER_NAME}.yaml
yq -i '(select(.kind=="KubevirtMachineTemplate" and .metadata.name==strenv(CPT)) | .spec.template.spec.virtualMachineTemplate.spec.template.spec.domain.memory.guest) = strenv(CP_MEM)' /root/${CLUSTER_NAME}.yaml

echo "--- worker VM size after patch ---"
yq '(select(.kind=="KubevirtMachineTemplate" and .metadata.name==strenv(MD)) | .spec.template.spec.virtualMachineTemplate.spec.template.spec.domain | {"cpu":.cpu.cores,"mem":.memory.guest})' /root/${CLUSTER_NAME}.yaml

kubectl apply -f /root/${CLUSTER_NAME}.yaml

# ---------- annotate MachineDeployment: the autoscaler min/max bounds ----------
kubectl -n default annotate machinedeployment "${MD}" --overwrite \
  cluster.x-k8s.io/cluster-api-autoscaler-node-group-min-size="${WORKER_MIN}" \
  cluster.x-k8s.io/cluster-api-autoscaler-node-group-max-size="${WORKER_MAX}"

# ---------- wait for the workload control-plane VM to initialise ----------
echo "waiting for workload control-plane (VMs booting, pulling node image)..."
kubectl wait --for=condition=ControlPlaneInitialized "cluster/${CLUSTER_NAME}" --timeout=1200s || true

# ---------- fetch workload kubeconfig + install CNI inside it ----------
clusterctl get kubeconfig "${CLUSTER_NAME}" > /root/${CLUSTER_NAME}.kubeconfig 2>/dev/null
if [ -s /root/${CLUSTER_NAME}.kubeconfig ]; then
  # CNI: flannel. CAPK creates the workload cluster with pod CIDR 10.243.0.0/16,
  # but stock flannel hardcodes 10.244.0.0/16 -> MUST align or flannel CrashLoops
  # (no /run/flannel/subnet.env) and NO pod ever gets networking / runs.
  POD_CIDR=$(yq '(select(.kind=="Cluster").spec.clusterNetwork.pods.cidrBlocks[0])' /root/${CLUSTER_NAME}.yaml)
  [ -z "$POD_CIDR" ] || [ "$POD_CIDR" = "null" ] && POD_CIDR="10.243.0.0/16"
  # Use the CACHED flannel manifest (./kube-flannel.yml) so we don't re-download every
  # run (a flaky CDN gave a 504 once -> no CNI -> nothing runs). Download only if missing.
  # flannel v0.20.2: CNI version 0.3.1 — compatible with the k8s-1.26 node image
  # (latest flannel uses cniVersion 1.0.0 which the 1.26 node's CNI plugins reject).
  FLSRC="./kube-flannel.yml"
  if [ ! -s "$FLSRC" ]; then
    for a in 1 2 3 4 5; do curl -fsSL https://raw.githubusercontent.com/flannel-io/flannel/v0.20.2/Documentation/kube-flannel.yml -o "$FLSRC" && [ -s "$FLSRC" ] && break; sleep 5; done
  fi
  cp "$FLSRC" /root/flannel-${CLUSTER_NAME}.yml
  sed -i "s#10.244.0.0/16#${POD_CIDR}#g" /root/flannel-${CLUSTER_NAME}.yml
  KUBECONFIG=/root/${CLUSTER_NAME}.kubeconfig kubectl apply --validate=false -f /root/flannel-${CLUSTER_NAME}.yml || true
  echo "workload kubeconfig -> /root/${CLUSTER_NAME}.kubeconfig (flannel Network=${POD_CIDR})"
else
  echo "WARNING: workload kubeconfig not ready yet"
fi

echo "WORKLOAD_CLUSTER_DONE name=${CLUSTER_NAME} size=${VM_CPU}vCPU/${VM_MEM_GB}GB min=${WORKER_MIN} max=${WORKER_MAX}"

#!/bin/bash
# roles: control plane only. Initialize the k8s control plane (kubeadm init).
# Idempotent via /etc/kubernetes/admin.conf.
set -uxo pipefail
if [ ! -f /etc/kubernetes/admin.conf ]; then
  kubeadm init --pod-network-cidr=10.244.0.0/16 --ignore-preflight-errors=Swap
fi
mkdir -p /root/.kube
cp -f /etc/kubernetes/admin.conf /root/.kube/config
echo "CP_INIT_DONE on $(hostname)"

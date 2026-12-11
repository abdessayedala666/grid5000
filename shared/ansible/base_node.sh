#!/bin/bash
# roles: runs on EVERY node (control plane + workers).
# Base install: containerd 1.7 (NOT the distro's 2.x, which breaks KubeVirt) + k8s 1.30.
# Idempotent via the /root/.base_done marker.
set -uxo pipefail
[ -f /root/.base_done ] && { echo "base already done on $(hostname)"; exit 0; }

swapoff -a || true
modprobe overlay || true
modprobe br_netfilter || true
cat >/etc/modules-load.d/k8s.conf <<EOF
overlay
br_netfilter
EOF
cat >/etc/sysctl.d/k8s.conf <<EOF
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF
sysctl --system >/dev/null

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q apt-transport-https ca-certificates curl gpg socat conntrack ebtables

# ---- containerd.io 1.7 from Docker's repo (THE FIX: Ubuntu ships containerd 2.x which
#      breaks KubeVirt's container-disk injection) ----
install -m0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu jammy stable" \
  >/etc/apt/sources.list.d/docker.list
apt-get update -q
VER=$(apt-cache madison containerd.io | awk '$3 ~ /1\.7\./ {print $3; exit}')
apt-get install -y -q --allow-downgrades "containerd.io=${VER}"
containerd config default >/etc/containerd/config.toml
sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml
systemctl unmask containerd || true        # installing containerd.io can mask the unit
systemctl daemon-reload
systemctl enable --now containerd
systemctl restart containerd

# ---- kubeadm / kubelet / kubectl v1.30 ----
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.30/deb/Release.key \
  | gpg --dearmor --yes -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
echo "deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.30/deb/ /" \
  >/etc/apt/sources.list.d/kubernetes.list
apt-get update -q
apt-get install -y -q kubelet kubeadm kubectl
apt-mark hold kubelet kubeadm kubectl
systemctl enable kubelet

touch /root/.base_done
echo "BASE_NODE_DONE on $(hostname)  (containerd $(containerd --version | awk '{print $3}'))"

#!/bin/bash
# MASTER SETUP — run on the Nantes frontend once the reservation is Running.
# Builds the whole management cluster and stages the project on the control plane.
#
# Usage:  bash shared/setup.sh <OAR_JOB_ID>     (from the repository root)
set -euo pipefail
JOB="${1:?usage: setup.sh <OAR_JOB_ID>}"
PROJ="$(cd "$(dirname "$0")/.." && pwd)"  # repository root (holds shared/, ca/, ca-nap/)
ANSIBLE_DIR="$PROJ/shared/ansible"

echo "==> [1/6] reserved nodes for job $JOB"
NODES=$(oarstat -fj "$JOB" 2>/dev/null | sed -n 's/.*assigned_hostnames = //p' | tr '+' '\n' | awk 'NF' | sort -u)
echo "$NODES" | sed 's/^/    /'
MFLAGS=""; for n in $NODES; do MFLAGS="$MFLAGS -m $n"; done
CP=$(echo "$NODES" | head -1)

echo "==> [2/6] SSH key the nodes will trust"
KEY="$HOME/.ssh/id_g5kcluster"
[ -f "$KEY" ] || ssh-keygen -t ed25519 -N "" -f "$KEY" -C "grid5000-repro"
touch "$HOME/.ssh/authorized_keys"
grep -qF "$(cat "$KEY.pub")" "$HOME/.ssh/authorized_keys" || cat "$KEY.pub" >> "$HOME/.ssh/authorized_keys"

echo "==> [3/6] deploying ubuntu2204-min to all nodes (kadeploy, ~8-12 min)"
kadeploy3 -e ubuntu2204-min $MFLAGS -k

echo "==> [4/6] Ansible: build the management cluster"
cd "$ANSIBLE_DIR"
bash "$ANSIBLE_DIR/gen_inventory.sh" "$JOB"
export PATH="$HOME/.local/bin:$PATH"
command -v ansible-playbook >/dev/null || pip install --user --break-system-packages --quiet ansible
ansible-playbook -i inventory.ini site.yml

SSHK="ssh -o StrictHostKeyChecking=accept-new -i $KEY root@$CP"
echo "==> [5/6] stage the project + key + python deps on the control plane ($CP)"
$SSHK 'mkdir -p /root/repro /root/.ssh'
tar czf - -C "$PROJ" --exclude=.git --exclude=results --exclude=results-nap shared ca ca-nap \
  | $SSHK "tar xzf - -C /root/repro && find /root/repro -name '*.sh' -exec chmod +x {} +"
scp -o StrictHostKeyChecking=accept-new -i "$KEY" "$KEY" root@"$CP":/root/.ssh/id_g5kcluster
$SSHK 'chmod 600 /root/.ssh/id_g5kcluster; export DEBIAN_FRONTEND=noninteractive; apt-get install -y -q python3 python3-matplotlib >/dev/null 2>&1 || true'

echo "==> [6/6] ready"
cat <<EOF

############################################################
# SETUP COMPLETE.
#   control plane : $CP
#   verify nodes  : ssh -i $KEY root@$CP 'KUBECONFIG=/root/.kube/config kubectl get nodes'
#
# To launch the full E1 campaign (3 scenarios, no scale-down):
#   ssh -i $KEY root@$CP
#   REPS=3 SAVE_DEST=$USER@$(hostname):$PROJ/results \\
#     nohup bash /root/repro/ca/e1/run_e1_campaign.sh > /root/campaign.log 2>&1 &
#   tail -f /root/campaign.log
############################################################
EOF

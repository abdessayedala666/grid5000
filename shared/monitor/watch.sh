#!/bin/bash
# Live dashboard for the running campaign. Run on the control-plane node:
#   bash /root/repro/shared/monitor/watch.sh
# Shows the CA's target, VMs per physical node, nested supply, and demand/supply.
export KUBECONFIG=/root/.kube/config
while true; do
  clear
  echo "========== E1 CAMPAIGN LIVE   $(date '+%Y-%m-%d %H:%M:%S') =========="
  echo "-- campaign phase --"; tail -1 /root/campaign.log 2>/dev/null | sed 's/^/  /'
  WL=$(ls -t /root/e1-ca-s*.kubeconfig 2>/dev/null | head -1)

  echo; echo "-- CA target: MachineDeployment replicas (supply the CA is asking for) --"
  kubectl get machinedeployment --no-headers 2>/dev/null \
    | awk '{print "  "$1"   replicas="$3"   ready="$4}' || echo "  (none)"

  echo; echo "-- worker VMs per physical ecotype node (how they spread) --"
  kubectl get vmi -o json 2>/dev/null | python3 -c "
import sys,json
from collections import Counter
try: d=json.load(sys.stdin)
except: sys.exit()
c=Counter(i['status'].get('nodeName','?') for i in d.get('items',[]) if 'md-0' in i['metadata']['name'])
print('\n'.join(f'  {k}: {v} worker VMs' for k,v in sorted(c.items())) or '  (no worker VMs yet)')" 2>/dev/null

  echo; echo "-- nested cluster supply (Ready worker nodes) --"
  if [ -n "$WL" ]; then
    n=$(kubectl --kubeconfig "$WL" get nodes --no-headers 2>/dev/null | awk '$2=="Ready" && $3=="<none>"' | wc -l)
    echo "  $n Ready worker node(s)"
  fi

  echo; echo "-- demand vs supply (latest poll, updates ~15s) --"
  POLL=$(ls -t /root/poll_*.log 2>/dev/null | head -1)
  [ -n "$POLL" ] && tail -1 "$POLL" | sed 's/^/  /' || echo "  (poller not started this run yet)"

  echo; echo "(Ctrl-C to exit)"
  sleep 5
done

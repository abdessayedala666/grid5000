#!/bin/bash
# Watch cluster worker supply grow as the autoscaler adds VMs. Run under watch:
#   watch -n 5 bash /root/repro/shared/monitor/watch_supply.sh      (Ctrl-C to quit)
# Shows: # worker VMs, # Ready worker nodes, total available (allocatable) RAM,
# and how much that total CHANGED since the previous refresh (+14.6 = one node joined).
export KUBECONFIG=/root/.kube/config
WL=$(ls -t /root/e1-ca-s*-r*.kubeconfig 2>/dev/null | head -1)
STATE=/tmp/supply_prev

VMS=$(kubectl get vmi --no-headers 2>/dev/null | grep -c md-0)

# worker nodes only (names contain md-0); sum their allocatable memory -> GiB
READY=$(KUBECONFIG="$WL" kubectl get nodes --no-headers 2>/dev/null | grep md-0 | grep -cw Ready)
TOTAL=$(KUBECONFIG="$WL" kubectl get nodes \
    -o custom-columns='N:.metadata.name,MEM:.status.allocatable.memory' --no-headers 2>/dev/null \
  | grep md-0 | awk '{gsub(/Ki/,"",$2); s+=$2} END{printf "%.1f", s/1048576}')
[ -z "$TOTAL" ] && TOTAL=0

PREV=$(cat "$STATE" 2>/dev/null); echo "$TOTAL" > "$STATE"
DELTA=$(awk -v a="$TOTAL" -v b="${PREV:-$TOTAL}" 'BEGIN{printf "%+.1f", a-b}')
PERNODE=$(awk -v t="$TOTAL" -v n="$READY" 'BEGIN{if(n>0)printf "%.1f", t/n; else print "-"}')
NOTE=$(awk -v d="$DELTA" 'BEGIN{d+=0; if(d>1)print "<- a node just joined"; else if(d<-1)print "<- a node was removed"}')

echo "======== WORKER SUPPLY   $(date '+%H:%M:%S %Z') ========"
echo
printf '   worker VMs (virt-launcher):  %s\n' "$VMS"
printf '   Ready worker nodes:          %s\n' "$READY"
echo
printf '   available RAM (allocatable): %s GiB\n' "$TOTAL"
printf '   change since last refresh:   %s GiB   %s\n' "$DELTA" "$NOTE"
printf '   per Ready node:              %s GiB\n' "$PERNODE"

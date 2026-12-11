#!/bin/bash
# One snapshot of the autoscaler + worker-VM placement. Designed to run under watch:
#   watch -n 5 bash /root/repro/shared/monitor/watch_ca.sh      (Ctrl-C to quit)
export KUBECONFIG=/root/.kube/config
WL=$(ls -t /root/e1-ca-s*-r*.kubeconfig 2>/dev/null | head -1)

echo "========= AUTOSCALER LIVE   $(date '+%Y-%m-%d %H:%M:%S %Z') ========="
echo "   workload cluster: $(basename "${WL:-none}" .kubeconfig)"
echo
echo "-- NOW --"
kubectl get machinedeployment --no-headers 2>/dev/null \
  | awk '{print "   nodes requested (replicas): "$3"      ready: "$4}'
echo "   worker VMs running:         $(kubectl get vmi --no-headers 2>/dev/null | grep -c md-0)"
POLL=$(ls -t /root/poll_E1* 2>/dev/null | head -1)
[ -n "$POLL" ] && echo "   $(tail -1 "$POLL" 2>/dev/null)"
echo

echo "-- WORKER VMs: bare-metal host  +  RAM each adds to supply (node allocatable) --"
# allocatable = schedulable capacity a joined node contributes (guest size minus
# guest-kernel + kubelet system-reserved + eviction threshold => ~13Gi for a 15Gi VM)
declare -A ALLOC
if [ -n "$WL" ]; then
  while read -r N MEM CPU; do
    G=$(awk -v m="$MEM" 'BEGIN{gsub(/Ki/,"",m); if(m!="")printf "%.1f", m/1048576}')
    [ -n "$G" ] && ALLOC["$N"]="${G}Gi / ${CPU}cpu"
  done < <(KUBECONFIG="$WL" kubectl get nodes \
      -o custom-columns='N:.metadata.name,MEM:.status.allocatable.memory,CPU:.status.allocatable.cpu' \
      --no-headers 2>/dev/null)
fi
kubectl get vmi -o custom-columns='VM:.metadata.name,PHASE:.status.phase,HOST:.status.nodeName' \
    --no-headers 2>/dev/null | grep md-0 | while read -r VM PHASE HOST; do
  printf '   %-32s %-9s host:%-12s adds:%s\n' "$VM" "$PHASE" "${HOST:-<pending>}" "${ALLOC[$VM]:-<joining>}"
done
echo

echo "-- SCALE-UP HISTORY (time UTC = your time - 1h) --"
kubectl -n autoscaler logs deploy/cluster-autoscaler --tail=4000 2>/dev/null \
  | grep "Final scale-up plan" \
  | sed -E 's/^I[0-9]+ ([0-9:]+).* ([0-9]+)->([0-9]+) .max.*/   [\1]   \2 -> \3 nodes/' \
  | tail -8

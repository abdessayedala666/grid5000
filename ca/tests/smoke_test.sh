#!/bin/bash
# SMOKE TEST (~15-20 min): prove the whole chain works at full scale BEFORE the
# 22h campaign. Creates the scenario-1 nested cluster, deploys the autoscaler,
# throws a CPU burst at it, and confirms it ADDS worker VMs (replicas 1 -> N),
# with a demand-vs-supply time series + plot. Then tears down.
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
export KUBECONFIG=/root/.kube/config
SHARED="$REPRO/shared"; CA="$REPRO/ca"
export SCENARIO_ENV="$CA/e1/scenarios.env"
NAME="e1-ca-s1"; WLKUBE="/root/${NAME}.kubeconfig"; NS=e1
BURST="${BURST:-15}"          # pods x 1 CPU -> forces ~4-5 worker VMs
RESULTS="$REPRO/results"; mkdir -p "$RESULTS"
log(){ echo "[$(date '+%H:%M:%S')] $*"; }

log "===== SMOKE TEST start (scenario 1, burst=$BURST) ====="

# 1) nested cluster (control-plane VM + 1 worker VM)
SCENARIO=1 bash "$SHARED/cluster/workload_cluster.sh"

# 2) wait for a Ready worker node
R=0
for i in $(seq 1 100); do
  R=$(KUBECONFIG=$WLKUBE kubectl get nodes --no-headers 2>/dev/null | awk '$2=="Ready" && $3=="<none>"' | wc -l)
  [ "${R:-0}" -ge 1 ] && break; sleep 10
done
log "nested cluster has $R ready worker(s)"

# 3) autoscaler (two kubeconfigs: workload + management)
kubectl create ns autoscaler --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-workload-kubeconfig   --from-file=value=$WLKUBE            --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-management-kubeconfig --from-file=value=/root/.kube/config --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f "$CA/cluster-autoscaler.yaml"
kubectl -n autoscaler rollout status deploy/cluster-autoscaler --timeout=180s || true
sleep 15
log "autoscaler pod: $(kubectl -n autoscaler get pods --no-headers 2>/dev/null)"

# 4) poller (background) on the nested cluster
TS="$RESULTS/SMOKE_timeseries.csv"
KUBECONFIG=$WLKUBE nohup python3 "$SHARED/metrics/poll.py" --namespace $NS --interval 10 --duration 600 --out "$TS" >/root/smoke_poll.log 2>&1 &
POLLPID=$!

# 5) CPU burst -> pending pods -> scale-out
KUBECONFIG=$WLKUBE kubectl create ns $NS --dry-run=client -o yaml | KUBECONFIG=$WLKUBE kubectl apply -f -
cat <<EOF | KUBECONFIG=$WLKUBE kubectl apply -f -
apiVersion: apps/v1
kind: Deployment
metadata: {name: burst, namespace: $NS, labels: {app: e1workload}}
spec:
  replicas: $BURST
  selector: {matchLabels: {app: burst}}
  template:
    metadata: {labels: {app: burst}}
    spec:
      containers:
      - name: c
        image: registry.k8s.io/pause:3.9
        resources: {requests: {cpu: "1", memory: "1Gi"}}
EOF
log "burst applied ($BURST x 1cpu/1Gi); watching the autoscaler add VMs..."

# 6) watch MachineDeployment replicas climb
OK=0
for i in $(seq 1 42); do
  REP=$(kubectl -n default get machinedeployment ${NAME}-md-0 -o jsonpath='{.spec.replicas}' 2>/dev/null)
  RDY=$(KUBECONFIG=$WLKUBE kubectl get nodes --no-headers 2>/dev/null | awk '$2=="Ready" && $3=="<none>"' | wc -l)
  PEND=$(KUBECONFIG=$WLKUBE kubectl -n $NS get pods --field-selector=status.phase=Pending --no-headers 2>/dev/null | wc -l)
  log "t+$((i*10))s  MachineDeployment.replicas=${REP:-?}  ready_workers=$RDY  pending_pods=$PEND"
  if [ "${REP:-1}" -ge 4 ]; then OK=1; log ">>> SCALE-OUT CONFIRMED: autoscaler raised replicas to $REP <<<"; break; fi
  sleep 10
done

# 7) collect a little more, stop poller, plot
sleep 30; kill $POLLPID 2>/dev/null || true
( cd "$RESULTS" && python3 "$SHARED/metrics/plot_paper.py" --csv "$TS" --label "SMOKE-S1" \
    --out-prefix SMOKE --cpu-ymax 40 --mem-ymax 120 --inject-end 100000 )

echo "===== SMOKE RESULT ====="
if [ "$OK" = "1" ]; then echo "PASS: the autoscaler added worker VMs in response to load."; else echo "CHECK: replicas did not reach 4 — see autoscaler logs below."; fi
echo "--- autoscaler decisions ---"
kubectl -n autoscaler logs deploy/cluster-autoscaler --tail=40 2>/dev/null | grep -iE "scale.?up|increasing|node group|final scale|would increase|setting .* size" | tail -6
echo "--- time series (every other row) ---"
awk 'NR==1 || NR%2==0' "$TS" 2>/dev/null | tail -20
echo "plots: $RESULTS/SMOKE_cpu.png  $RESULTS/SMOKE_mem.png"

# 8) teardown
kubectl delete -f "$CA/cluster-autoscaler.yaml" --ignore-not-found >/dev/null 2>&1
kubectl delete cluster $NAME --ignore-not-found --wait=false >/dev/null 2>&1
echo "===== SMOKE TEST done (cluster torn down) ====="

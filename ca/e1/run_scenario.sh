#!/bin/bash
# Run ONE full-scale E1 scenario (no scale-down) on the control-plane node.
#   SCENARIO=1|2|3  REP=<n>  bash run_scenario.sh
# Steps: create workload cluster -> deploy autoscaler -> inject full E1 workload
#        -> poll demand/supply -> compute SPEC metrics + paper-style plots
#        -> save results -> teardown workload cluster.
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
export KUBECONFIG=/root/.kube/config
SHARED="$REPRO/shared"; CA="$REPRO/ca"
SCENARIO="${SCENARIO:?set SCENARIO=1|2|3}"
REP="${REP:-1}"
export SCENARIO_ENV="$CA/e1/scenarios.env"
source "$SCENARIO_ENV"
RESULTS="${RESULTS_DIR:-$REPRO/results}"; mkdir -p "$RESULTS"
NAME="e1-ca-s${SCENARIO}-r${REP}"     # unique per run — avoids cluster-name-reuse deletion race
TAG="E1-CA-S${SCENARIO}-r${REP}"
WLKUBE="/root/${NAME}.kubeconfig"
DUR="${POLL_DURATION:-9000}"     # 2h inject + 30min observe
NS=e1
log(){ echo "[$(date '+%H:%M:%S')] $*"; }

log "===== START $TAG (VM ${VM_CPU}vCPU/${VM_MEM_GB}GB, workers ${WORKER_MIN}..${WORKER_MAX}) ====="

# 1) workload cluster for this scenario (unique name per run)
SCENARIO=$SCENARIO WL_CLUSTER_NAME="$NAME" bash "$SHARED/cluster/workload_cluster.sh"

# 2) wait for a Ready worker node in the workload cluster
for i in $(seq 1 90); do
  R=$(KUBECONFIG=$WLKUBE kubectl get nodes --no-headers 2>/dev/null | awk '$2=="Ready" && $3=="<none>"' | wc -l)
  [ "${R:-0}" -ge 1 ] && { log "workload has $R ready worker(s)"; break; }
  sleep 10
done

# 3) deploy the autoscaler (two kubeconfig secrets: workload + management)
kubectl create ns autoscaler --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-workload-kubeconfig \
  --from-file=value=$WLKUBE --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-management-kubeconfig \
  --from-file=value=/root/.kube/config --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f "$CA/cluster-autoscaler.yaml"
kubectl -n autoscaler rollout status deploy/cluster-autoscaler --timeout=180s || true

# 4) poller on the WORKLOAD cluster (background) — demand vs supply time series
TS="$RESULTS/${TAG}_timeseries.csv"
KUBECONFIG=$WLKUBE nohup python3 "$SHARED/metrics/poll.py" --namespace $NS \
  --interval 15 --duration $DUR --out "$TS" >/root/poll_${TAG}.log 2>&1 &
POLLPID=$!
log "poller started (pid $POLLPID) -> $TS"

# 5) inject the FULL E1 workload (real time, no speedup, no scale-down)
log "injecting full E1 workload (2h)..."
KUBECONFIG=$WLKUBE python3 "$SHARED/workloads/e1/inject.py" \
  --csv "$SHARED/workloads/e1/e1_workload.csv" --namespace $NS >/root/inject_${TAG}.log 2>&1
log "injection submitted; observing scale-in..."

# 6) wait for the poller to finish (covers the 30-min observe tail)
wait $POLLPID 2>/dev/null || true

# 7) SPEC metrics (paper Table VI format) + paper-style plots (Fig.4 scale)
python3 "$SHARED/metrics/compute_spec.py" --csv "$TS" --label "$TAG" | tee "$RESULTS/${TAG}_metrics.txt"
( cd "$RESULTS" && python3 "$SHARED/metrics/plot_paper.py" --csv "$TS" --label "$TAG" --out-prefix "$TAG" )

# 8) best-effort: push results to the frontend home (persists node wipes)
if [ -n "${SAVE_DEST:-}" ]; then
  scp -o StrictHostKeyChecking=accept-new -i /root/.ssh/id_g5kcluster \
    "$RESULTS/${TAG}"* "$SAVE_DEST"/ 2>/dev/null && log "results pushed to $SAVE_DEST" || log "push skipped"
fi

# 9) teardown the workload cluster (free VMs for the next scenario)
kubectl delete -f "$CA/cluster-autoscaler.yaml" --ignore-not-found
kubectl delete cluster $NAME --ignore-not-found --wait=true 2>/dev/null || true
sleep 20
log "===== DONE $TAG -> $RESULTS ====="

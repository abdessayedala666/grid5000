#!/bin/bash
# Quick ~1h SCALED-DOWN scenario-1 validation: uses the existing e1-ca-s1 nested
# cluster, deploys the autoscaler, injects the full E1 workload COMPRESSED by
# SPEEDUP (2.5h -> ~1h), and plots demand vs supply. Not a measurement run —
# just to confirm supply now TRACKS demand (pods run) and looks like the paper.
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
export KUBECONFIG=/root/.kube/config
SHARED="$REPRO/shared"; CA="$REPRO/ca"
export SCENARIO_ENV="$CA/e1/scenarios.env"
WL=/root/e1-ca-s1.kubeconfig
NS=e1
TAG=SCALED-S1
SPEEDUP="${SPEEDUP:-2.5}"
RESULTS="$REPRO/results"; mkdir -p "$RESULTS"
POLL_DUR=3600
INJECT_END=$(python3 -c "print(int(7200/$SPEEDUP))")
log(){ echo "[$(date '+%H:%M:%S')] $*"; }

log "=== SCALED scenario-1 test (speedup=$SPEEDUP, ~1h) ==="
# autoscaler (two kubeconfigs)
kubectl create ns autoscaler --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-workload-kubeconfig   --from-file=value=$WL                 --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-management-kubeconfig --from-file=value=/root/.kube/config  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f "$CA/cluster-autoscaler.yaml"
kubectl -n autoscaler rollout status deploy/cluster-autoscaler --timeout=180s || true

# poller
TS="$RESULTS/${TAG}_timeseries.csv"
KUBECONFIG=$WL nohup python3 "$SHARED/metrics/poll.py" --namespace $NS --interval 15 --duration $POLL_DUR --out "$TS" >/root/poll_${TAG}.log 2>&1 &
POLLPID=$!
log "poller pid $POLLPID"

# compressed injection
log "injecting (compressed, ~$((INJECT_END/60))min)..."
KUBECONFIG=$WL python3 "$SHARED/workloads/e1/inject.py" --csv "$SHARED/workloads/e1/e1_workload.csv" --namespace $NS --speedup $SPEEDUP >/root/inject_${TAG}.log 2>&1
log "injection done; observing..."
wait $POLLPID 2>/dev/null || true

# metrics + plot (x-axis = 1h, inject-end marked)
python3 "$SHARED/metrics/compute_spec.py" --csv "$TS" --label "$TAG" | tee "$RESULTS/${TAG}_metrics.txt"
( cd "$RESULTS" && python3 "$SHARED/metrics/plot_paper.py" --csv "$TS" --label "$TAG" --out-prefix "$TAG" --xmax $POLL_DUR --inject-end $INJECT_END )

# push to frontend home
scp -o StrictHostKeyChecking=accept-new -i /root/.ssh/id_g5kcluster "$RESULTS/${TAG}"* aabdessa@fnantes:/home/aabdessa/grid5000/results/ 2>/dev/null || true
log "=== SCALED TEST DONE -> $RESULTS/${TAG}_{cpu,mem}.png ==="

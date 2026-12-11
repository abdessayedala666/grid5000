#!/bin/bash
# Run ONE CA-NAP experiment on the management control plane.
#   EXP=e1|e2 SCENARIO=1|2|3 [REP=1] bash run_nap.sh
# Flow (same as the CA runners + the NAP controller):
#   nested cluster (base pool) -> CA (NAP flags) -> NAP controller -> poller
#   -> workload (E1 trace injector | E2 TeaStore+HPA+JMeter) -> SPEC metrics,
#   paper-style plots, Table-V node mix -> push results -> teardown.
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
export KUBECONFIG=/root/.kube/config
SHARED="$REPRO/shared"; NAP="$REPRO/ca-nap"; E2="$SHARED/workloads/e2"
EXP="${EXP:?set EXP=e1|e2}"; SCENARIO="${SCENARIO:?set SCENARIO=1|2|3}"; REP="${REP:-1}"
export EXP SCENARIO
export SCENARIO_ENV="$NAP/scenarios_nap.env"
source "$SCENARIO_ENV"
RESULTS="${RESULTS_DIR:-$REPRO/results-nap}"; mkdir -p "$RESULTS"
NAME="${EXP}-nap-s${SCENARIO}-r${REP}"
TAG="$(echo "$EXP" | tr a-z A-Z)-NAP-S${SCENARIO}-r${REP}"
WLKUBE="/root/${NAME}.kubeconfig"
WK(){ KUBECONFIG="$WLKUBE" kubectl "$@"; }
log(){ echo "[$(date '+%H:%M:%S')] $*"; }

if [ "$EXP" = "e1" ]; then
  NS=e1; POLL_DUR="${POLL_DURATION:-9000}"            # 2h inject + 30min observe
else
  NS=teastore
  USERS="${USERS:-1000}"; RAMP="${RAMP:-1800}"
  LOAD_DUR="${LOAD_DUR:-3600}"; OBSERVE_DUR="${OBSERVE_DUR:-1800}"
  POLL_DUR=$(( LOAD_DUR + OBSERVE_DUR ))
fi

log "===== START $TAG (base ${VM_CPU}vCPU/${VM_MEM_GB}GB ${WORKER_MIN}..${WORKER_MAX}, poll ${POLL_DUR}s) ====="

# 1) nested cluster: the shared workload_cluster.sh sources SCENARIO_ENV (the NAP
#    scenario file, exported above) and starts the base pool at WORKER_INIT
SCENARIO=$SCENARIO EXP=$EXP WL_CLUSTER_NAME="$NAME" bash "$SHARED/cluster/workload_cluster.sh"

# 2) wait for >=1 Ready worker
for i in $(seq 1 120); do
  R=$(WK get nodes --no-headers 2>/dev/null | awk '$2=="Ready" && $3=="<none>"' | wc -l)
  [ "${R:-0}" -ge 1 ] && { log "workload has $R ready worker(s)"; break; }
  sleep 10
done

# 3) Cluster Autoscaler with the NAP flags
kubectl create ns autoscaler --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-workload-kubeconfig   --from-file=value=$WLKUBE            --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-management-kubeconfig --from-file=value=/root/.kube/config --dry-run=client -o yaml | kubectl apply -f -
sed -e "s#__CA_EXPANDER__#${CA_EXPANDER}#" -e "s#__NAP_HANDOFF__#${NAP_HANDOFF}#" \
    -e "s#__NAP_MAX_CPU__#${NAP_MAX_CPU}#" -e "s#__NAP_MAX_MEM_GB__#${NAP_MAX_MEM_GB}#" \
    "$NAP/cluster-autoscaler-nap.yaml" > /root/ca-nap-${NAME}.yaml
kubectl apply -f /root/ca-nap-${NAME}.yaml
kubectl -n autoscaler rollout status deploy/cluster-autoscaler --timeout=180s || true
# stream the CA log for the whole run: kubelet rotates it (v=4 is verbose), so a
# one-shot `kubectl logs` at the end only returns the last fragment
CALOG="$RESULTS/${TAG}_ca.log"; : > "$CALOG"
( while :; do kubectl -n autoscaler logs -f deploy/cluster-autoscaler --since=15s 2>/dev/null; sleep 5; done ) >> "$CALOG" &
CALOGPID=$!

# 4) E2 only: metrics-server + TeaStore + HPA (before the controller, so the
#    initial deployment lands on the base pool like in the paper)
if [ "$EXP" = "e2" ]; then
  WK apply -f "$E2/metrics-server.yaml"
  WK -n kube-system patch deploy metrics-server --type=json \
    -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' || true
  WK -n kube-system rollout status deploy/metrics-server --timeout=180s || true
  WK create ns $NS --dry-run=client -o yaml | WK apply -f -
  WK -n $NS apply -f "$E2/teastore.yaml"
  for d in registry persistence auth image recommender webui; do
    WK -n $NS set resources deploy teastore-$d --requests=cpu=500m,memory=1024Mi --limits=cpu=500m,memory=1024Mi
  done
  log "waiting for TeaStore..."
  WK -n $NS rollout status deploy/teastore-registry --timeout=600s || true
  WK -n $NS rollout status deploy/teastore-webui    --timeout=600s || true
  for d in registry persistence auth image recommender webui; do
    WK -n $NS autoscale deploy teastore-$d --cpu-percent=50 --min=1 --max=100 2>/dev/null || true
  done
  python3 "$E2/configure_jmx.py" "$E2/teastore_browse.jmx" "$E2/teastore_configured.jmx"
  WK -n $NS create configmap jmeter-plan --from-file=teastore.jmx="$E2/teastore_configured.jmx" --dry-run=client -o yaml | WK apply -f -
fi

# 5) NAP controller (background, until teardown)
POOLS="$RESULTS/${TAG}_pools.csv"; DEC="$RESULTS/${TAG}_nap_decisions.jsonl"
nohup python3 "$NAP/nap_controller.py" run --cluster "$NAME" --workload-kubeconfig "$WLKUBE" \
  --max-cpu "$NAP_MAX_CPU" --max-mem-gb "$NAP_MAX_MEM_GB" \
  --out-pools "$POOLS" --out-decisions "$DEC" > "$RESULTS/${TAG}_nap_controller.log" 2>&1 &
NAPPID=$!
log "NAP controller pid $NAPPID"

# 6) poller
TS="$RESULTS/${TAG}_timeseries.csv"
KUBECONFIG=$WLKUBE nohup python3 "$SHARED/metrics/poll.py" --namespace $NS \
  --interval 15 --duration $POLL_DUR --out "$TS" > /root/poll_${TAG}.log 2>&1 &
POLLPID=$!
log "poller pid $POLLPID -> $TS"

# 7) workload
if [ "$EXP" = "e1" ]; then
  # SPEEDUP/LIMIT are for smoke tests only (real campaign: SPEEDUP=1, LIMIT=0)
  log "injecting E1 workload (speedup ${SPEEDUP:-1}, limit ${LIMIT:-0})..."
  KUBECONFIG=$WLKUBE python3 "$SHARED/workloads/e1/inject.py" --csv "$SHARED/workloads/e1/e1_workload.csv" \
    --namespace $NS --speedup "${SPEEDUP:-1}" --limit "${LIMIT:-0}" > /root/inject_${TAG}.log 2>&1
  log "injection submitted; observing scale-in..."
else
  cat <<YAML | WK -n $NS apply -f -
apiVersion: batch/v1
kind: Job
metadata:
  name: jmeter-load
spec:
  backoffLimit: 0
  template:
    spec:
      restartPolicy: Never
      containers:
      - name: jmeter
        image: justb4/jmeter:5.5
        args: ["-n","-t","/plan/teastore.jmx","-Jnum_user=$USERS","-Jramp_up=$RAMP","-Jduration=$LOAD_DUR","-l","/tmp/res.jtl"]
        volumeMounts:
        - {name: plan, mountPath: /plan}
      volumes:
      - name: plan
        configMap: {name: jmeter-plan}
YAML
  log "JMeter launched (users=$USERS ramp=${RAMP}s load=${LOAD_DUR}s)"
fi

# 8) wait for the poller (load + observe tail)
wait $POLLPID 2>/dev/null || true
kill $NAPPID 2>/dev/null || true
pkill -P $CALOGPID 2>/dev/null; kill $CALOGPID 2>/dev/null || true

# 9) metrics + plots + node mix
python3 "$SHARED/metrics/compute_spec.py" --csv "$TS" --label "$TAG" | tee "$RESULTS/${TAG}_metrics.txt"
python3 "$NAP/nap_controller.py" report --pools-csv "$POOLS" | tee "$RESULTS/${TAG}_tableV.txt"
if [ "$EXP" = "e1" ]; then
  ( cd "$RESULTS" && python3 "$SHARED/metrics/plot_paper.py" --csv "$TS" --label "$TAG" --out-prefix "$TAG" ) || true
else
  ( cd "$RESULTS" && python3 "$SHARED/metrics/plot_square.py" --csv "$TS" --label "$TAG" --out-prefix "$TAG" \
      --inject-end $LOAD_DUR --xmax $POLL_DUR --cpu-ymax 180 --mem-ymax 700 ) || true
fi

# 10) push results to the frontend home
if [ -n "${SAVE_DEST:-}" ]; then
  scp -o StrictHostKeyChecking=accept-new -i /root/.ssh/id_g5kcluster \
    "$RESULTS/${TAG}"* "$SAVE_DEST"/ 2>/dev/null && log "results pushed to $SAVE_DEST" || log "push skipped"
fi

# 11) teardown: CA, cluster (cascades to all MachineDeployments), NAP VM templates
kubectl delete -f /root/ca-nap-${NAME}.yaml --ignore-not-found
kubectl -n default delete machinedeployment -l "capnap.g5k/auto-provisioned=true,cluster.x-k8s.io/cluster-name=$NAME" --ignore-not-found --wait=true || true
kubectl delete cluster $NAME --ignore-not-found --wait=true 2>/dev/null || true
kubectl -n default delete kubevirtmachinetemplate -l "capnap.g5k/auto-provisioned=true,cluster.x-k8s.io/cluster-name=$NAME" --ignore-not-found
sleep 20
log "===== DONE $TAG -> $RESULTS ====="

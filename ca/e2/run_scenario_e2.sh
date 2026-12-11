#!/bin/bash
# Run ONE E2 (TeaStore + HPA + CA) scenario on the management node.
#   SCENARIO=1|2|3 REP=<n> [USERS RAMP LOAD_DUR OBSERVE_DUR SMOKE] bash run_scenario_e2.sh
# Flow: create E2 nested cluster -> CA -> metrics-server -> TeaStore(6 svc)+HPA
#       -> JMeter load -> poll demand/supply -> SPEC metrics + plot -> teardown.
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
export KUBECONFIG=/root/.kube/config
SHARED="$REPRO/shared"; CA="$REPRO/ca"; E2="$SHARED/workloads/e2"
SCENARIO="${SCENARIO:?set SCENARIO=1|2|3}"; REP="${REP:-1}"
USERS="${USERS:-1000}"; RAMP="${RAMP:-1800}"
LOAD_DUR="${LOAD_DUR:-3600}"; OBSERVE_DUR="${OBSERVE_DUR:-1800}"
SMOKE="${SMOKE:-0}"
NS=teastore
RESULTS="${RESULTS_DIR:-$REPRO/results}"; mkdir -p "$RESULTS"
NAME="e2-ca-s${SCENARIO}-r${REP}"; TAG="E2-CA-S${SCENARIO}-r${REP}"
WLKUBE="/root/${NAME}.kubeconfig"
POLL_DUR=$(( LOAD_DUR + OBSERVE_DUR ))
WK(){ KUBECONFIG="$WLKUBE" kubectl "$@"; }
log(){ echo "[$(date '+%H:%M:%S')] $*"; }

log "===== START $TAG  users=$USERS ramp=${RAMP}s load=${LOAD_DUR}s observe=${OBSERVE_DUR}s smoke=$SMOKE ====="

# 0) the shared workload_cluster.sh reads the E2 scenario sizes from this file
export SCENARIO_ENV="$CA/e2/scenarios_e2.env"

# 1) create E2 nested cluster (initial 4/2/1, max 100)
SCENARIO=$SCENARIO SMOKE=$SMOKE WL_CLUSTER_NAME="$NAME" bash "$SHARED/cluster/workload_cluster.sh"

# 2) wait for >=1 ready worker node
for i in $(seq 1 120); do
  R=$(WK get nodes --no-headers 2>/dev/null | awk '$2=="Ready" && $3=="<none>"' | wc -l)
  [ "${R:-0}" -ge 1 ] && { log "workload has $R ready worker(s)"; break; }
  sleep 10
done

# 3) deploy the Cluster Autoscaler on the management cluster
kubectl create ns autoscaler --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-workload-kubeconfig   --from-file=value=$WLKUBE          --dry-run=client -o yaml | kubectl apply -f -
kubectl -n autoscaler create secret generic ca-management-kubeconfig --from-file=value=/root/.kube/config --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f "$CA/cluster-autoscaler.yaml"
kubectl -n autoscaler rollout status deploy/cluster-autoscaler --timeout=180s || true

# 4) metrics-server in the WORKLOAD cluster (HPA needs it)
WK apply -f "$E2/metrics-server.yaml"
WK -n kube-system patch deploy metrics-server --type=json \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' || true
WK -n kube-system rollout status deploy/metrics-server --timeout=180s || true

# 5) deploy TeaStore (6 services + db)
WK create ns $NS --dry-run=client -o yaml | WK apply -f -
WK -n $NS apply -f "$E2/teastore.yaml"
# paper Table III resources on the 6 scalable services (cpu 0.5 / mem 1024Mi, req=limit)
for d in registry persistence auth image recommender webui; do
  WK -n $NS set resources deploy teastore-$d --requests=cpu=500m,memory=1024Mi --limits=cpu=500m,memory=1024Mi
done
log "waiting for TeaStore to come up..."
WK -n $NS rollout status deploy/teastore-registry --timeout=600s || true
WK -n $NS rollout status deploy/teastore-webui    --timeout=600s || true
WK -n $NS get deploy

# 6) HPA on the 6 services (CPU 50%, min 1, max 100)
for d in registry persistence auth image recommender webui; do
  WK -n $NS autoscale deploy teastore-$d --cpu-percent=50 --min=1 --max=100 2>/dev/null || true
done
WK -n $NS get hpa

# 7) configure + stage the JMeter plan
python3 "$E2/configure_jmx.py" "$E2/teastore_browse.jmx" "$E2/teastore_configured.jmx"
WK -n $NS create configmap jmeter-plan --from-file=teastore.jmx="$E2/teastore_configured.jmx" --dry-run=client -o yaml | WK apply -f -

# 8) start the poller (workload cluster, teastore namespace)
TS="$RESULTS/${TAG}_timeseries.csv"
WK_ENV="$WLKUBE"
KUBECONFIG=$WLKUBE nohup python3 "$SHARED/metrics/poll.py" --namespace $NS --interval 15 --duration $POLL_DUR --out "$TS" >/root/poll_${TAG}.log 2>&1 &
POLLPID=$!
log "poller started pid $POLLPID -> $TS"

# 9) launch the JMeter load Job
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
log "JMeter load launched (users=$USERS ramp=${RAMP}s load=${LOAD_DUR}s)"

# 10) wait for poller (covers load + observe tail)
wait $POLLPID 2>/dev/null || true

# 11) SPEC metrics + square plot
python3 "$SHARED/metrics/compute_spec.py" --csv "$TS" --label "$TAG" | tee "$RESULTS/${TAG}_metrics.txt"
( cd "$RESULTS" && python3 "$SHARED/metrics/plot_square.py" --csv "$TS" --label "$TAG" --out-prefix "$TAG" \
    --inject-end $LOAD_DUR --xmax $POLL_DUR --cpu-ymax 180 --mem-ymax 700 ) || true

# 12) teardown
kubectl delete -f "$CA/cluster-autoscaler.yaml" --ignore-not-found
kubectl delete cluster $NAME --ignore-not-found --wait=true 2>/dev/null || true
sleep 20
log "===== DONE $TAG -> $RESULTS ====="

#!/bin/bash
# CA-NAP campaign: E1 S1..S3 then E2 S1..S3, ONE run each (no repetitions).
# ~ 3 x 2.75 h (E1) + 3 x 1.75 h (E2) ~= 13.5 h.
#   SAVE_DEST=aabdessa@fnantes:/home/aabdessa/capnap-results \
#   nohup bash /root/repro/ca-nap/run_nap_campaign.sh > /root/nap_campaign.log 2>&1 &
# Pick a subset with RUNS="e1:1 e2:3".
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
RUNS="${RUNS:-e1:1 e1:2 e1:3 e2:1 e2:2 e2:3}"
export REPRO SAVE_DEST="${SAVE_DEST:-}"
log(){ echo "[$(date '+%F %H:%M:%S')] $*"; }
log "########## CA-NAP CAMPAIGN START: $RUNS ##########"
# DEADLINE (epoch s): never START a run that cannot finish before it. Grid'5000
# default-queue policy: a job may not cross 09:00/19:00 on weekdays, so the
# campaign is split into day/night jobs and each must end inside its window.
DEADLINE="${DEADLINE:-0}"
REP="${REP:-1}"
est(){ [ "$1" = e1 ] && echo "${EST_E1:-10500}" || echo "${EST_E2:-6600}"; }   # E1 ~2h55, E2 ~1h50 incl. boot+teardown
for run in $RUNS; do
  X="${run%%:*}"; S="${run##*:}"
  if [ "$DEADLINE" -gt 0 ] && [ $(( $(date +%s) + $(est "$X") )) -gt "$DEADLINE" ]; then
    log "SKIP $X S$S: would end after deadline $(date -d @"$DEADLINE" '+%F %T')"; continue
  fi
  log ">>> $X scenario $S"
  if EXP=$X SCENARIO=$S REP=$REP bash "$REPRO/ca-nap/run_nap.sh" 2>&1 | tee "/root/nap_${X}_s${S}.log"; then
    log "ok: $X S$S"
  else
    log "WARN: $X S$S failed - continuing"
  fi
  KUBECONFIG=/root/.kube/config kubectl delete cluster "${X}-nap-s${S}-r${REP}" --ignore-not-found --wait=false 2>/dev/null || true
done
log "########## CA-NAP CAMPAIGN COMPLETE ##########"

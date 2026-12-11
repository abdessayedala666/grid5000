#!/bin/bash
# Full E2 campaign: 3 scenarios x 3 reps, TeaStore+HPA+CA, faithful load
# (up to 1000 users, 1h load + 0.5h observe). Runs sequentially on the mgmt node.
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
log(){ echo "[$(date '+%F %H:%M:%S')] $*"; }
log "########## E2 CAMPAIGN START (9 runs) ##########"
for S in 1 2 3; do
  for R in 1 2 3; do
    log ">>> E2 scenario $S rep $R"
    SCENARIO=$S REP=$R USERS=1000 RAMP=1800 LOAD_DUR=3600 OBSERVE_DUR=1800 \
      bash "$REPRO/ca/e2/run_scenario_e2.sh" 2>&1 | tee "/root/e2_s${S}_r${R}.log"
  done
done
log "########## E2 CAMPAIGN COMPLETE ##########"

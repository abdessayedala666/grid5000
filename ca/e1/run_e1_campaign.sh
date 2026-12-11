#!/bin/bash
# Full E1 campaign — the three scenarios exactly as in the paper, full scale,
# NO scale-down, each repeated REPS times (paper uses 3). Runs on the
# control-plane node. Each run's results are saved + (optionally) pushed to the
# frontend home as it completes, so a node loss costs at most one run.
#
#   REPS=3  SAVE_DEST=aabdessa@fnantes:/home/aabdessa/grid5000/results \
#   nohup bash run_e1_campaign.sh > /root/campaign.log 2>&1 &
set -uo pipefail
REPRO="${REPRO:-/root/repro}"
REPS="${REPS:-3}"            # repetitions per scenario (paper = 3)
export REPRO REPS SAVE_DEST="${SAVE_DEST:-}"
RESULTS="${RESULTS_DIR:-$REPRO/results}"; mkdir -p "$RESULTS"

echo "########## E1 CAMPAIGN START $(date) — scenarios 1,2,3 x ${REPS} reps ##########"
for S in 1 2 3; do
  for R in $(seq 1 "$REPS"); do
    echo "---------- scenario $S rep $R ----------"
    if SCENARIO=$S REP=$R bash "$REPRO/ca/e1/run_scenario.sh"; then
      echo "ok: S$S r$R"
    else
      echo "WARN: S$S r$R failed — continuing"
      # make sure a failed run doesn't leave a workload cluster behind
      KUBECONFIG=/root/.kube/config kubectl delete cluster "e1-ca-s${S}-r${R}" --ignore-not-found --wait=false 2>/dev/null || true
    fi
  done
done
echo "########## E1 CAMPAIGN COMPLETE $(date) ##########"
echo "Results in $RESULTS :"
ls -1 "$RESULTS" 2>/dev/null

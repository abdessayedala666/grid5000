#!/bin/bash
# OAR job command for a NIGHT reservation (19:00 -> 09:00, -t deploy). For deploy
# jobs OAR runs this on the frontend: build the management cluster, run the
# remaining CA-NAP experiments with a deadline 10 min before the job ends, exit.
#   oarsub -t deploy -p "cluster='ecotype'" -r "YYYY-MM-DD 19:00:00" \
#     -l nodes=7,walltime=14:00:00 "bash ~/grid5000/ca-nap/night_job.sh 'e1:3 e2:1 e2:2 e2:3'"
set -uo pipefail
RUNS="${1:?runs, e.g. 'e1:3 e2:1'}"
JOB="${OAR_JOB_ID:?must run inside an OAR job}"
USER="${USER:-$(id -un)}"
EXTRA_ENV="${EXTRA_ENV:-}"     # test only, e.g. "REP=0 USERS=150 LOAD_DUR=600 EST_E2=1800"
PROJ="$HOME/grid5000"                 # this repository, cloned on the frontend
log(){ echo "[$(date '+%F %T')] $*"; }
# job end = start_time + walltime (h:m:s)
START=$(date -d "$(oarstat -fj "$JOB" | sed -n 's/^ *start_time = //p')" +%s)
WT=$(oarstat -fj "$JOB" | sed -n 's/^ *walltime = //p')
END=$(( START + $(echo "$WT" | awk -F: '{print $1*3600 + $2*60 + $3}') ))
DEADLINE=$(( END - 600 ))
log "job $JOB, runs '$RUNS', deadline $(date -d @$DEADLINE '+%F %T')"
# nodes redeployed since we last saw them get new host keys: forget the old ones
for n in $(oarstat -fj "$JOB" | sed -n 's/.*assigned_hostnames = //p' | tr '+' ' '); do
  ssh-keygen -R "$n" >/dev/null 2>&1; ssh-keygen -R "${n%%.*}" >/dev/null 2>&1
done
bash "$PROJ/shared/setup.sh" "$JOB" > "$HOME/capnap-setup-$JOB.log" 2>&1 || log "setup returned $?"
CP=$(oarstat -fj "$JOB" | sed -n 's/.*assigned_hostnames = //p' | tr '+' '\n' | awk NF | sort -u | head -1)
log "control plane $CP, launching campaign"
mkdir -p "$HOME/capnap-results"
ssh -o StrictHostKeyChecking=accept-new -i "$HOME/.ssh/id_g5kcluster" root@"$CP" \
  "$EXTRA_ENV RUNS='$RUNS' DEADLINE=$DEADLINE SAVE_DEST=$USER@fnantes:$HOME/capnap-results bash /root/repro/ca-nap/run_nap_campaign.sh" \
  > "$HOME/capnap-campaign-$JOB.log" 2>&1
log "campaign finished; releasing nodes"

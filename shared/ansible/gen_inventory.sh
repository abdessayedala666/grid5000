#!/bin/bash
# Build ansible inventory.ini from an OAR reservation.
# First node -> [control_plane], the rest -> [workers].
# Usage: ./gen_inventory.sh <OAR_JOB_ID>
set -euo pipefail
JOB="${1:?usage: gen_inventory.sh <OAR_JOB_ID>}"

# node list from the job (assigned_hostnames is "node1+node2+..."), de-duplicated
NODES=$(oarstat -fj "$JOB" 2>/dev/null | sed -n 's/.*assigned_hostnames = //p' | tr '+' '\n' | awk 'NF' | sort -u)
mapfile -t ARR <<< "$NODES"
[ "${#ARR[@]}" -ge 2 ] || { echo "ERROR: need >=2 nodes, got ${#ARR[@]}"; exit 1; }

CP="${ARR[0]}"
{
  echo "[control_plane]"
  echo "$CP"
  echo
  echo "[workers]"
  for ((i=1; i<${#ARR[@]}; i++)); do echo "${ARR[$i]}"; done
} > inventory.ini

echo "inventory.ini written:"
echo "  control plane: $CP"
echo "  workers      : ${#ARR[@]} total nodes, $(( ${#ARR[@]} - 1 )) workers"

# ca-nap — approximating CA-NAP (GKE Node Auto-Provisioning) on Grid'5000

The paper's second strategy (CA-NAP) is GKE-only. Here it is rebuilt from open
pieces on the same nested platform as the CA runs:

```
Grid'5000 Nantes, 7 x ecotype (job 348897)
  ecotype-1st = management control plane   (runs CA, NAP controller, poller)
  6 others    = KubeVirt hosts              (run the worker VMs)
        │
        └─ Cluster API nested WORKLOAD cluster
             base pool  md-0                 scenario size (standard-4/8/16), like CA
             nap pools  <name>-nap-<fam>-<v>  created at run time by nap_controller.py
```

| piece | CA runs | CA-NAP runs (this folder) |
|---|---|---|
| node pools | 1 fixed pool | base pool + pools **created on demand** |
| node shape | fixed per scenario | **chosen by the controller** from pending pods (N1 catalogue: highcpu / standard / highmem, 2–16 vCPU) |
| scale-up | CA | NAP controller first (shape + node count), CA as safety net after `--new-pod-scale-up-delay` |
| scale-down | CA (10 min unneeded) | CA, same timers; NAP pools go to 0, empty NAP pools are deleted |
| limits | per-pool max | + cluster-wide `--cores-total/--memory-total` (GKE NAP resource limits) |
| repetitions | 3 | **1** (time budget) |

## The controller (`nap_controller.py`)

Every 5 s:
1. takes the **Unschedulable** pods of the workload cluster;
2. first-fit-decreasing packs them into what is **already coming**: free room on Ready
   nodes and nodes still booting (`spec.replicas - readyReplicas` of each pool), so it
   never pays twice for the same pods;
3. **node size** follows the burst: the smallest vCPU size (2–16) that hosts the
   *whole* pending set in at most `NAP_TARGET_NODES` (6) nodes; the **family**
   (highcpu / standard / highmem) at that size is the cheapest bin-packing fit
   (GCP prices + per-node overhead), i.e. the one matching the pods' RAM/vCPU ratio.
   **How many nodes** = bin-packing of the pods that nothing is coming for yet.
   (A first version priced only the leftover slice each scan: slices are small,
   so it filled the cluster with 1–2 vCPU VMs; the smoke test showed it.)
4. if an existing pool (base or NAP) is within 10 % of that cost, scales it,
   otherwise creates a new `KubevirtMachineTemplate` + `MachineDeployment`
   (cloned from the base pool, resized) with `replicas = guessed count`,
   CA annotations `min=0 / max=limit` and scale-from-zero capacity annotations;
5. deletes NAP pools that stayed at 0 nodes for 5 min.

Offline sanity check (no cluster needed):
```bash
python3 nap_controller.py selftest
python3 nap_controller.py plan --pods '500m:1024Mi*20'      # E2 burst -> n1-standard-4
```
The guesstimator picks the same families the paper reports in Table V: highcpu for the
CPU-heavy Google-trace pods of E1, standard-4 for TeaStore's 0.5 vCPU / 1 GiB pods.

Knobs (env vars): `NAP_INTERVAL`, `NAP_MAX_CPU` (200), `NAP_MAX_MEM_GB` (700),
`NAP_HANDOFF` (CA delay, 30s), `CA_EXPANDER` (random, paper default),
`NAP_TARGET_NODES` (6), `NAP_NODE_PENALTY_H`, `NAP_REUSE_TOL`, `NAP_MIN_VM_VCPU` (2), `NAP_MAX_VM_VCPU` (16), `NAP_MAX_VM_MEM_GB` (64),
`NAP_FLOOR=paper` (E2 floor 1 instead of 4/2/1).

## Running

Setup is the same as for CA (`bash shared/setup.sh <job>` from the repository root; it
stages `shared/`, `ca/` and `ca-nap/` to `/root/repro/` on the control plane).
This folder reuses `shared/cluster/workload_cluster.sh`, `shared/workloads/` and `shared/metrics/`.
On the management control plane:
```bash
# one run
EXP=e1 SCENARIO=1 bash /root/repro/ca-nap/run_nap.sh
# whole campaign, 1 run each: E1 S1-3 then E2 S1-3 (~13.5 h)
SAVE_DEST=aabdessa@fnantes:/home/aabdessa/capnap-results \
  nohup bash /root/repro/ca-nap/run_nap_campaign.sh > /root/nap_campaign.log 2>&1 &
```

Outputs per run (`/root/repro/results-nap/<EXP>-NAP-S<n>-r1_*`):
`timeseries.csv`, `metrics.txt` (Table VI row), `cpu/mem.png` (Fig. 4/5 scale),
`pools.csv` (pool sizes over time), `tableV.txt` (node types at peak),
`nap_decisions.jsonl`, `nap_controller.log`, `ca.log`.

## Known differences from GKE NAP
- deterministic shape choice (cheapest fit); GKE + `random` expander varies run to run.
- n1-highcpu-2 is given 2 GB (not 1.8): a smaller VM can't run a k8s node comfortably.
- VMs are 2–16 vCPU (the range the paper's Table V shows), ≤ 64 GB.
- NAP and CA are two processes; the hand-off delay plus "already coming" accounting
  stand in for GKE doing both in one loop.
- Verified in the smoke test: CA v1.26 builds template nodes for NAP pools from the
  capacity annotations ("can be moved to template-node-for-...-upcoming"), so it
  counts the controller's booting nodes and does not double-provision.
- Smoke tests replay E1 faster (`SPEEDUP=8`), so bursts are 8x bigger than in the
  real run; node sizes there skew larger than in the campaign.

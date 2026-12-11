# CA reproduction on Grid'5000 (Nantes) — execution guide (E1)

**Reservation:** job `343258` — 6 × ecotype, 96 h (4 days), Nantes, guaranteed queue.
Starts ~2026-11-08 01:01, ends ~2026-11-12 01:01.

Everything is automated. There are exactly **two commands** you run, at two moments.

---

## Topology this builds

```
6 physical ecotype nodes (Nantes)  ──  ONE management k8s cluster
   ecotype-1  = control plane (isolated)
   ecotype-2..6 = workers  → KubeVirt runs the VMs here
        │
        └─ per scenario, Cluster API builds a NESTED cluster of VMs:
              control-plane VM (4c/8G)  +  worker VMs (the paper's "nodes")
              the real cluster-autoscaler adds/removes the worker VMs
```

Fixes baked in: **containerd 1.7** (distro 2.x breaks KubeVirt) and **KubeVirt v1.4.0**
(latest has a virt-handler cert bug). Workload k8s = v1.26 (CAPK node image).

---

## STEP 1 — SETUP (run once, when the reservation is `Running`)

Check it's running:  `ssh nantes.g5k 'oarstat -j 343258'`  → state `R`.

On the **Nantes frontend**:
```bash
ssh nantes.g5k
cd ~/grid5000              # this repository, cloned on the frontend
bash shared/setup.sh 343258
```
This deploys Ubuntu to all 6 nodes, builds the management cluster (Ansible), installs
KubeVirt + Cluster API, and stages the project on the control plane. **~30–45 min.**
It prints the control-plane node name and the launch command at the end.

Verify:
```bash
ssh -i ~/.ssh/id_g5kcluster root@<control-plane> 'KUBECONFIG=/root/.kube/config kubectl get nodes'
# expect 1 control-plane + 5 workers, all Ready
```

---

## STEP 2 — LAUNCH E1 (the 3 scenarios, full scale, no scale-down)

```bash
ssh -i ~/.ssh/id_g5kcluster root@<control-plane>
REPS=3 SAVE_DEST=aabdessa@$(hostname -s):/home/aabdessa/grid5000/results \
  nohup bash /root/repro/ca/e1/run_e1_campaign.sh > /root/campaign.log 2>&1 &
tail -f /root/campaign.log
```

This runs **scenario 1 (small 4/15), 2 (medium 8/30), 3 (large 16/60)**, each **3×**,
exactly as in the paper. Each run = 2 h inject + 30 min observe. **Total ≈ 22–23 h**
(well within the 4-day window). Results are written after every run (and pushed to
your home), so a node loss costs at most one run.

---

## Results (per run `E1-CA-S<scenario>-r<rep>`)

In `~/grid5000/results/` on the frontend:
- `*_timeseries.csv` — demand vs supply over time
- `*_metrics.txt`    — SPEC metrics in the paper's Table VI format (θU θO τU τO υ σ Cost)
- `*_cpu.png`, `*_mem.png` — demand-vs-supply plots in the **paper's Fig. 4 scale**
  (CPU 0–180 cores, Memory 0–700 GB, time 0–9000 s) → drop in side-by-side.

---

## If a node is lost / reservation ends

Nothing important is lost. Re-reserve, re-run `shared/setup.sh <new job id>` (~45 min), then
`run_e1_campaign.sh` — completed runs are already in `~/grid5000/results/`.
Re-running skips nothing automatically, so set e.g. only the missing scenarios if needed.

---

## File map

```
shared/                         used by both CA and CA-NAP
  setup.sh                      master setup (kadeploy + ansible + stage repo to /root/repro)
  ansible/                      bare-metal MANAGEMENT cluster (k8s + KubeVirt + Cluster API)
  cluster/                      workload_cluster.sh (NESTED k8s via Cluster API), kube-flannel.yml
  workloads/e1/                 generate_e1.py, e1_workload.csv (2467 tasks, Table I), inject.py, preview/
  workloads/e2/                 TeaStore, metrics-server, JMeter plan
  metrics/                      poll.py, compute_spec.py, plot_paper.py, plot_square.py, ...
  monitor/                      watch.sh, watch_ca.sh, watch_supply.sh (live dashboards)

ca/                             this guide
  cluster-autoscaler.yaml       the autoscaler Deployment (paper flags)
  e1/                           scenarios.env, run_scenario.sh, run_e1_campaign.sh
  e2/                           scenarios_e2.env, run_scenario_e2.sh, run_e2_campaign.sh
  tests/                        smoke_test.sh, scaled_test.sh
```

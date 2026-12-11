# Reproducing CA vs CA-NAP on Grid'5000

Reproducibility study of the Kubernetes **Cluster Autoscaler**, carried out for the
*UE Recherche* at **IMT Atlantique** by Ala Abdessayed.

> **Reproduced paper:** L. A. Tamiru, J. Tordsson, E. Elmroth, G. Pierre,
> *"An Experimental Evaluation of the Kubernetes Cluster Autoscaler in the Cloud"*,
> IEEE CloudCom 2020.

The paper compares two autoscaling strategies on Google Kubernetes Engine (GKE):

| Strategy | What it does |
|---|---|
| **CA** (Cluster Autoscaler) | Adds/removes **identical** nodes from one fixed node pool. |
| **CA-NAP** (CA + Node Auto-Provisioning) | Can also **create new node pools** whose machine shape fits the pending pods. |

This repository contains everything needed to re-run both of the paper's experiments on
bare-metal **Grid'5000** (Nantes site, `ecotype` cluster) instead of GKE, for both strategies.

---

## Table of contents

1. [Results to expect](#1-results-to-expect)
2. [Platform architecture](#2-platform-architecture)
3. [Experiments and scenarios](#3-experiments-and-scenarios)
4. [How CA-NAP is recreated](#4-how-ca-nap-is-recreated)
5. [Reserving the machines](#5-reserving-the-machines)
6. [Building the platform](#6-building-the-platform)
7. [Running the experiments](#7-running-the-experiments)
8. [Outputs and metrics](#8-outputs-and-metrics)
9. [Repository layout](#9-repository-layout)
10. [Differences from the paper](#10-differences-from-the-paper)
11. [Acknowledgements](#11-acknowledgements)

---

## 1. Results to expect

Our results, to compare your runs against. Paper values come from its **Table VIII**; ours are
the mean of the 6 scenarios. Lower is better for every metric (defined in [§8](#8-outputs-and-metrics)).

| Metric | Paper CA | Paper CA-NAP | Ours CA | Ours CA-NAP |
|---|---:|---:|---:|---:|
| θU | 2.11 | 2.46 | 0.36 | 0.25 |
| θO | 168.56 | 134.09 | 465.37 | 132.00 |
| τU | 12.93 | 12.22 | 2.81 | 2.50 |
| τO | 87.14 | 87.63 | 97.09 | 97.27 |
| υ | 77.06 | 74.59 | 65.92 | 63.91 |
| **σ** | 108.09 | **97.48** | 242.76 | **97.17** |

σ per scenario, CA → CA-NAP (ours): E1-S1 138.5 → 95.1, E1-S2 138.7 → 97.2,
E1-S3 141.3 → 107.3, E2-S1 205.5 → 142.1, E2-S2 318.0 → 76.6, E2-S3 514.5 → 64.8.

As in the paper, CA-NAP matches or beats CA in every scenario, thanks to less over-provisioning.

---

## 2. Platform architecture

The paper's worker nodes are GCE virtual machines. Here they are **KubeVirt VMs** managed by
**Cluster API**, inside a nested Kubernetes cluster:

```
Grid'5000 Nantes, ecotype nodes (bare metal, 40 vCPU / ~125 GiB each)
│
└── MANAGEMENT Kubernetes cluster   (kubeadm v1.30, containerd 1.7, flannel)
    │   1st reserved node = control plane: Cluster Autoscaler, NAP controller, metrics poller
    │   other nodes       = KubeVirt hosts (run the worker VMs as pods, QEMU/KVM)
    │   KubeVirt v1.4.0 + CDI + Cluster API v1.8.5 + KubeVirt provider (CAPK)
    │
    └── nested WORKLOAD cluster      (Kubernetes v1.26, CAPK ubuntu-2004 image)
          control-plane VM (4 vCPU / 8 GB)
          worker VMs = the "cloud nodes" the autoscaler adds and removes
             base pool  md-0            scenario size (4 / 8 / 16 vCPU)
             NAP pools  <name>-nap-*    created at run time by the NAP controller (CA-NAP only)
```

The CA watches the **workload** cluster for pending pods and scales `MachineDeployments` in the
**management** cluster. Cluster API + KubeVirt then boot a VM that joins as a node.

Two pinned versions matter: **containerd 1.7** (the distribution's 2.x breaks KubeVirt) and
**KubeVirt v1.4.0** (newer releases had a virt-handler certificate bug that stopped VMs booting).

---

## 3. Experiments and scenarios

| | **E1: batch jobs** | **E2: web application** |
|---|---|---|
| Workload | Google cluster trace, regenerated from the paper's Table I ([`shared/workloads/e1/generate_e1.py`](shared/workloads/e1/generate_e1.py) → [`e1_workload.csv`](shared/workloads/e1/e1_workload.csv)): **2,467 tasks**, 92 long → Deployments, 2,375 short → Jobs | **TeaStore** microservice shop (6 scalable services + DB), pods request 0.5 vCPU / 1 GiB, one **HPA** per service (target CPU 50 %, 1–100 replicas) |
| Load | 2 h injection + 30 min observation | JMeter "browse" plan: ramp to **1,000 users** over 30 min, hold 60 min, observe 30 min |
| Duration of one run | ~2.75 h (incl. cluster build/teardown) | ~1.75 h |

Each experiment has 3 scenarios that differ only by node size:

| Scenario | Node (paper machine type) | E1 workers min..max | E2 initial floor |
|---|---|---|---|
| S1 small | 4 vCPU / 15 GB (`n1-standard-4`) | 1..33 | 4 nodes |
| S2 medium | 8 vCPU / 30 GB (`n1-standard-8`) | 1..17 | 2 nodes |
| S3 large | 16 vCPU / 60 GB (`n1-standard-16`) | 1..9 | 1 node |

E2 has no artificial max (CA bound 100 nodes). Configs:
[`ca/e1/scenarios.env`](ca/e1/scenarios.env),
[`ca/e2/scenarios_e2.env`](ca/e2/scenarios_e2.env),
[`ca-nap/scenarios_nap.env`](ca-nap/scenarios_nap.env).

**CA flags** (paper settings, [`ca/cluster-autoscaler.yaml`](ca/cluster-autoscaler.yaml),
image `cluster-autoscaler:v1.26.4`): `--scan-interval=10s`, `--scale-down-unneeded-time=10m`,
`--scale-down-delay-after-add=10m`, `--scale-down-utilization-threshold=0.5`, `--expander=random`,
`--max-node-provision-time=15m`.

---

## 4. How CA-NAP is recreated

GKE's Node Auto-Provisioning is proprietary, so it is rebuilt as a controller,
[`ca-nap/nap_controller.py`](ca-nap/nap_controller.py), that runs next to the CA on
the management control plane. **Every 5 seconds** it:

1. lists the **Unschedulable** pods of the workload cluster;
2. packs them (first-fit decreasing) into the room that is **already coming** (free space on
   Ready nodes and on nodes still booting), so the same pods are never paid for twice;
3. picks a **node shape** for the rest:
   - **size** (2–16 vCPU): the smallest that hosts the whole pending set in at most
     `NAP_TARGET_NODES` (6) nodes;
   - **family** (`highcpu` / `standard` / `highmem`): the cheapest bin-packing fit at that size
     (GCP prices + per-node overhead), i.e. the one matching the pods' RAM/vCPU ratio;
   - **count**: bin-packing of the pods nothing is coming for yet;
4. **scales an existing pool** if one is within 10 % of that cost, otherwise **creates a pool**
   (`KubevirtMachineTemplate` + `MachineDeployment` cloned from the base pool, resized) with CA
   annotations `min=0 / max=limit`;
5. **deletes NAP pools** that stayed at 0 nodes for 5 minutes.

The CA keeps scale-down and acts as a safety net for scale-up, with the same flags as the CA runs
plus cluster-wide `--cores-total` / `--memory-total` limits
([`ca-nap/cluster-autoscaler-nap.yaml`](ca-nap/cluster-autoscaler-nap.yaml)).
The base pool is the same as in the CA runs, so **CA and CA-NAP differ only by NAP**.

Check the controller offline, without any cluster:

```bash
python3 ca-nap/nap_controller.py selftest
python3 ca-nap/nap_controller.py plan --pods '500m:1024Mi*20'   # E2 burst -> n1-standard-4
```

Tuning knobs (environment variables) are listed in [`ca-nap/README.md`](ca-nap/README.md).

---

## 5. Reserving the machines

Everything runs on Grid'5000 through its batch scheduler, **OAR**. You need a Grid'5000 account
and an SSH key registered on it.

### 5.1 Reach the Nantes frontend

```
# ~/.ssh/config
Host g5k
    HostName access.grid5000.fr
    User <login>
    IdentityFile ~/.ssh/<your-g5k-key>
Host nantes.g5k
    HostName nantes
    User <login>
    ProxyJump g5k
```

```bash
ssh nantes.g5k                                   # you are now on the Nantes frontend
git clone https://github.com/abdessayedala666/grid5000.git ~/grid5000   # setup.sh stages it onto the nodes
```

### 5.2 How many nodes, and for how long

| Campaign | Nodes (`ecotype`) | Machine time |
|---|---|---|
| E1 with CA, 3 scenarios × 3 runs | 6 | ~23 h + ~45 min setup |
| E2 with CA, 3 scenarios × 3 runs | 7 (S3's peak needs a 6th VM host) | ~16 h + setup |
| CA-NAP, E1 + E2, one run per scenario | 7 | ~13.5 h + setup |

All jobs must be of type **`deploy`** (`-t deploy`): `setup.sh` reinstalls the OS on every node
with `kadeploy3` and needs root.

### 5.3 Respect the usage policy (default queue)

- On **weekdays**, a job must **not cross 09:00 or 19:00** and cannot last more than **14 h**.
  So use **day jobs** (ending before 19:00), **night jobs** (19:00 → 09:00) or the **weekend**
  window (Friday 19:00 → Monday 09:00).
- During the day (09:00–19:00) there is a daily quota on the share of a cluster you can hold.
- Longer jobs need an exception requested in advance from the Grid'5000 team.
- Check your jobs **before and after** each submission:

```bash
usagepolicycheck -t
```

This is why the campaigns are split into runs that each build and tear down their own workload
cluster, and why [`ca-nap/run_nap_campaign.sh`](ca-nap/run_nap_campaign.sh)
accepts a `DEADLINE` and never starts a run that cannot finish before the job ends.

### 5.4 See what is free

```bash
oarnodes -s | grep ecotype          # health of each node (Alive ≠ free)
# Free/busy over time (Gantt chart):
#   https://intranet.grid5000.fr/oar/Nantes/drawgantt-svg/
```

### 5.5 Submit the reservation

```bash
# Now, for a day job: 7 ecotype nodes until before 19:00 (here 8 h)
oarsub -t deploy -p "cluster='ecotype'" -l nodes=7,walltime=08:00:00 'sleep 28800'

# Advance reservation of a night: 19:00 -> 09:00 (14 h)
oarsub -t deploy -p "cluster='ecotype'" -r "YYYY-MM-DD 19:00:00" \
       -l nodes=7,walltime=14:00:00 'sleep 50400'

# Weekend: Friday 19:00 -> Monday 09:00 at most (62 h)
oarsub -t deploy -p "cluster='ecotype'" -r "<friday> 19:00:00" \
       -l nodes=6,walltime=62:00:00 'sleep 223200'

# One extra node later (e.g. the 7th host for E2-S3)
oarsub -t deploy -p "cluster='ecotype'" -l nodes=1,walltime=08:00:00 'sleep 28800'
```

- `-t deploy`: lets you reinstall the nodes with kadeploy (you get root).
- `-p "cluster='ecotype'"`: only `ecotype` nodes.
- `-l nodes=N,walltime=HH:MM:SS`: how many nodes, for how long.
- `-r "YYYY-MM-DD HH:MM:SS"`: start in the future (advance reservation).
- `'sleep <seconds>'`: a batch command that keeps the nodes held for the whole walltime.

`oarsub` prints `OAR_JOB_ID=<id>`: you need it for the setup.

The night job can also do everything by itself: [`ca-nap/night_job.sh`](ca-nap/night_job.sh)
builds the platform, runs the chosen CA-NAP experiments with a deadline 10 min before the job
ends, and exits. It expects the repository in `~/grid5000` (as cloned in 5.1):

```bash
oarsub -t deploy -p "cluster='ecotype'" -r "YYYY-MM-DD 19:00:00" -l nodes=7,walltime=14:00:00 \
       "bash ~/grid5000/ca-nap/night_job.sh 'e1:3 e2:1 e2:2 e2:3'"
```

### 5.6 Follow and release the job

```bash
oarstat -u <login>                  # my jobs (R = running, W = waiting)
oarstat -j <id> -s                  # state only -> Running
oarstat -fj <id> | sed -n 's/.*assigned_hostnames = //p' | tr '+' '\n' | sort -u   # node names
oarwalltime <id> +02:00:00          # extend (only if the policy allows; cannot shorten)
oardel <id>                         # release the nodes as soon as you are done
```

More commands: [`shared/commands.txt`](shared/commands.txt).

---

## 6. Building the platform

On the frontend, once `oarstat -j <id> -s` says `Running` (~30–45 min):

```bash
cd ~/grid5000
bash shared/setup.sh <OAR_JOB_ID>
```

[`shared/setup.sh`](shared/setup.sh):

1. reads the reserved nodes from OAR (the first one becomes the control plane);
2. creates an SSH key `~/.ssh/id_g5kcluster` that the nodes will trust;
3. deploys **Ubuntu 22.04** on every node with `kadeploy3` (~8–12 min);
4. builds the management cluster with **Ansible** ([`shared/ansible/site.yml`](shared/ansible/site.yml)):
   containerd 1.7 + kubeadm v1.30 on all nodes, then flannel, KubeVirt v1.4.0, CDI and
   Cluster API + CAPK on the control plane;
5. copies `shared/`, `ca/` and `ca-nap/` to `/root/repro/` on the control plane, with Python and matplotlib.

Check it:

```bash
ssh -i ~/.ssh/id_g5kcluster root@<control-plane> 'kubectl get nodes'   # every node Ready
```

Optional, before a long campaign (~15–20 min, builds a S1 cluster, sends a CPU burst, checks the
CA adds VMs, tears down):

```bash
ssh -i ~/.ssh/id_g5kcluster root@<control-plane> 'bash /root/repro/ca/tests/smoke_test.sh'
```

---

## 7. Running the experiments

All commands run **on the control plane** (`ssh -i ~/.ssh/id_g5kcluster root@<control-plane>`).
Each run creates its own workload cluster, deploys the autoscaler, injects the load, polls
demand/supply every 15 s, computes the metrics and plots, saves everything, then deletes the
cluster. Losing a node costs at most one run. `SAVE_DEST` copies each run's results back to the
frontend as soon as it ends.

```bash
# E1 with CA: 3 scenarios x 3 runs
REPS=3 SAVE_DEST=<login>@fnantes:/home/<login>/results \
  nohup bash /root/repro/ca/e1/run_e1_campaign.sh > /root/campaign.log 2>&1 &

# E2 with CA: 3 scenarios x 3 runs
nohup bash /root/repro/ca/e2/run_e2_campaign.sh > /root/e2_campaign.log 2>&1 &

# CA-NAP: E1 S1-S3 then E2 S1-S3
#   RUNS picks a subset; DEADLINE (epoch seconds) = job end, so no run starts if it can't finish
RUNS="e1:1 e1:2 e1:3 e2:1 e2:2 e2:3" DEADLINE=$(date -d '18:50' +%s) \
SAVE_DEST=<login>@fnantes:/home/<login>/capnap-results \
  nohup bash /root/repro/ca-nap/run_nap_campaign.sh > /root/nap_campaign.log 2>&1 &

# Single runs
SCENARIO=2 REP=1 bash /root/repro/ca/e1/run_scenario.sh
SCENARIO=3 REP=1 bash /root/repro/ca/e2/run_scenario_e2.sh
EXP=e2 SCENARIO=3 bash /root/repro/ca-nap/run_nap.sh

# Follow
tail -f /root/campaign.log
bash /root/repro/shared/monitor/watch.sh          # live dashboard: CA target, VMs per host, demand vs supply
```

When everything is done, copy the results to the frontend if `SAVE_DEST` was not set, then
**release the job** with `oardel <id>`.

---

## 8. Outputs and metrics

Every run is named `<EXP>-<AUTOSCALER>-S<scenario>-r<run>` (e.g. `E1-CA-S2-r3`, `E2-NAP-S1-r1`) and
produces:

| File | Content |
|---|---|
| `*_timeseries.csv` | demand and supply every 15 s: `t_s, demand_cpu_m, demand_mem_mi, supply_cpu_m, supply_mem_mi, n_nodes, n_pods` (CPU in millicores, memory in MiB) |
| `*_metrics.txt` | one row in the paper's Table VI format: θU θO τU τO υ σ Cost |
| `*_cpu.png`, `*_mem.png` | demand vs supply on the paper's Fig. 4 axes (CPU 0–180 cores, memory 0–700 GB) |
| `*_pools.csv` (CA-NAP) | size of every node pool over time |
| `*_tableV.txt` (CA-NAP) | node types and counts at peak supply, like the paper's Table V |
| `*_nap_decisions.jsonl`, `*_nap_controller.log`, `*_ca.log` (CA-NAP) | controller decisions and logs |

**Metrics** (SPEC Research Group elasticity metrics, the paper's Table IV). Demand d = sum of pod
CPU/memory **requests** (pending pods included); supply s = **allocatable** CPU/memory of Ready
worker nodes. Each metric is computed for CPU and memory, then averaged. Lower is better.

| Symbol | Name | Meaning |
|---|---|---|
| θU | under-provisioning accuracy | missing resources, in % of demand |
| θO | over-provisioning accuracy | extra resources, in % of demand |
| τU | under-provisioning timeshare | % of time with supply < demand |
| τO | over-provisioning timeshare | % of time with supply > demand |
| υ | instability | % of time supply moves opposite to demand |
| **σ** | deviation from an ideal autoscaler | σ = ∛(θ³ + τ³ + υ³), θ = (θU+θO)/2, τ = (τU+τO)/2 |

**Cost** ($/h) is modelled as in the paper: time-weighted average supply × GCP prices
($0.0347721 per vCPU-hour, $0.0046607 per GB-hour).

Recompute or compare anywhere with Python 3 (+ matplotlib for plots):

```bash
python3 shared/metrics/compute_spec.py --csv <run>_timeseries.csv --label <run>

# CA vs CA-NAP overlays; expects <ca-root>/e1_results, <ca-root>/e2_results and <nap-root>/E{1,2}/S{n}
python3 shared/metrics/plot_compare.py --ca-root <dir> --nap-root <dir> --out <dir>
```

---

## 9. Repository layout

The code is split by strategy: `ca/` holds what only the plain Cluster Autoscaler runs need,
`ca-nap/` what only the CA-NAP runs need, and `shared/` everything both use (platform build,
nested cluster, workloads, measurement). `setup.sh` copies the three folders to `/root/repro/`
on the control plane, so the paths below are the same on the node.

```
shared/
├── setup.sh                     builds the whole platform from an OAR job id (run on the frontend)
├── commands.txt                 Grid'5000 / OAR / kadeploy command reference
├── ansible/                     management cluster: site.yml, gen_inventory.sh,
│                                base_node.sh (containerd + kubeadm), cp_init.sh, cp_addons.sh
├── cluster/                     workload_cluster.sh (nested cluster via Cluster API; reads the
│                                scenario sizes from SCENARIO_ENV), kube-flannel.yml (cached CNI)
├── workloads/
│   ├── e1/                      generate_e1.py, e1_workload.csv, inject.py, preview/ (demand profile)
│   └── e2/                      teastore.yaml, metrics-server.yaml, teastore_browse.jmx, configure_jmx.py
├── metrics/                     poll.py (sampler), compute_spec.py (SPEC metrics),
│                                plot_paper.py, plot_square.py, plot_compare.py, plot_poster.py
└── monitor/                     watch.sh, watch_ca.sh, watch_supply.sh (live dashboards)

ca/
├── cluster-autoscaler.yaml      the CA Deployment with the paper's flags
├── EXECUTION.md                 step-by-step guide for the first E1 campaign
├── e1/                          scenarios.env, run_scenario.sh, run_e1_campaign.sh
├── e2/                          scenarios_e2.env, run_scenario_e2.sh, run_e2_campaign.sh
└── tests/                       smoke_test.sh (~15-20 min), scaled_test.sh (~1 h compressed E1-S1)

ca-nap/
├── nap_controller.py            the node auto-provisioning controller
├── cluster-autoscaler-nap.yaml  the CA Deployment used next to it
├── scenarios_nap.env            E1/E2 scenario sizes for CA-NAP
├── run_nap.sh, run_nap_campaign.sh, night_job.sh
└── README.md                    controller details and tuning knobs
```

Results are written on the control plane to `/root/repro/results/` (CA) and
`/root/repro/results-nap/` (CA-NAP), and copied to the frontend when `SAVE_DEST` is set.

---

## 10. Differences from the paper

- **Nested VMs instead of GCE.** Worker nodes are KubeVirt VMs on bare metal, removed slowly at
  the end of a run, which keeps supply high during the tail and raises θO and σ for both autoscalers.
- **Higher CA over-provisioning in E2.** Demand is measured as pod *requests*: TeaStore's small
  baseline (~3 cores) makes (s−d)/d large, and the initial node floor (4/2/1 nodes)
  over-provisions from t = 0.
- **CA-NAP is an approximation.** GKE NAP is closed source. The controller picks shapes
  deterministically (cheapest fit), limits VMs to 2–16 vCPU and ≤ 64 GB (the range of the paper's
  Table V), and runs as a separate process from the CA.
- **Regenerated E1 trace.** The workload is drawn from the distributions of the paper's Table I,
  not from the raw Google traces.
- **Cost is modelled** from GCP prices, as in the paper; Grid'5000 is not billed.

---

## 11. Acknowledgements

Experiments presented in this work were carried out using the Grid'5000 testbed, supported by a
scientific interest group hosted by Inria and including CNRS, RENATER and several Universities as
well as other organizations (see https://www.grid5000.fr).

**Author:** Ala Abdessayed, IMT Atlantique, UE Recherche.

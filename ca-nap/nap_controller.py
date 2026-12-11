#!/usr/bin/env python3
"""
NAP controller — an open-source approximation of GKE Node Auto-Provisioning
for the Cluster API / KubeVirt nested cluster used in this reproduction.

GKE's CA-NAP is CA plus a component that *creates new node pools* whose machine
type is chosen from the resource requests of the pods that cannot be scheduled.
We cannot use GKE, so this controller plays that role on Grid'5000:

  every --interval seconds
    1. read the Pending/Unschedulable pods of the WORKLOAD cluster
    2. subtract what is already coming: free room on Ready nodes + nodes that
       are booting (MachineDeployment spec.replicas - readyReplicas)
    3. for what is left, GUESSTIMATE the node shape: bin-pack the leftover pods
       on every candidate N1-like machine type (highcpu / standard / highmem,
       2..32 vCPU) and keep the cheapest (GCP unit prices + per-node overhead)
    4. if an existing pool already has (almost) that shape, scale it;
       otherwise create a NEW pool = KubevirtMachineTemplate + MachineDeployment
       sized to that machine type, with replicas = the guessed node count
    5. garbage-collect auto-provisioned pools that stayed empty

The stock Cluster Autoscaler keeps running next to it (same flags as the CA
runs) and remains in charge of scale-DOWN and of any scale-up the controller
missed: every pool gets the CA min/max annotations (NAP pools min=0) plus the
scale-from-zero capacity annotations. CA is started with
--new-pod-scale-up-delay so that the controller gets the first look at fresh
pending pods (in GKE both decisions live in the same process).

Runs on the management control plane, needs only python3 + kubectl.

  nap_controller.py run    --cluster NAME --workload-kubeconfig F [--out-pools CSV]
  nap_controller.py plan   --pods "500m:1024Mi*20,250m:256Mi*10"   (offline)
  nap_controller.py selftest                                         (offline)
  nap_controller.py report --pools-csv CSV                           (Table V)
"""
import argparse
import calendar
import copy
import csv
import json
import math
import os
import subprocess
import sys
import time

# ----------------------------------------------------------------------------
# Machine catalogue (GCE N1 families, the ones the paper's Table V shows)
# ----------------------------------------------------------------------------
PRICE_VCPU_H = 0.0347721      # paper's GCP unit prices (Table VI cost model)
PRICE_GB_H = 0.0046607
FAMILIES = {                  # GB of RAM per vCPU, allowed vCPU sizes
    "highcpu":  (0.90, [2, 4, 8, 16, 32]),
    "standard": (3.75, [1, 2, 4, 8, 16, 32]),
    "highmem":  (6.50, [2, 4, 8, 16]),
}

ENV = os.environ.get
MAX_VM_VCPU = int(ENV("NAP_MAX_VM_VCPU", "16"))         # largest type the paper saw; fits one ecotype host
MIN_VM_VCPU = int(ENV("NAP_MIN_VM_VCPU", "2"))          # smallest type in the paper's Table V
# node size follows the burst: smallest size that hosts the pending set in <= this many nodes
TARGET_NODES = int(ENV("NAP_TARGET_NODES", "6"))
MAX_VM_MEM_GB = float(ENV("NAP_MAX_VM_MEM_GB", "64"))   # (40 HT / ~125 GiB, shared with others)
MIN_VM_MEM_GB = float(ENV("NAP_MIN_VM_MEM_GB", "2"))    # n1-highcpu-2 = 1.8 GB is too small for a k8s node
# per-node overhead that is not available to pods (kubelet/OS + flannel DaemonSet)
NODE_CPU_OVH_M = float(ENV("NAP_NODE_CPU_OVH_M", "100"))
# memory not available to pods = fixed part + share of the guest RAM. Calibrated on
# the smoke test (allocatable vs guest): highcpu-2 -165Mi, standard-1 -260Mi,
# standard-4 -460Mi; + 50Mi for the flannel DaemonSet request.
NODE_MEM_OVH_MI = float(ENV("NAP_NODE_MEM_OVH_MI", "150"))
NODE_MEM_OVH_FRAC = float(ENV("NAP_NODE_MEM_OVH_FRAC", "0.025"))
# fixed cost of one extra node (boot latency + duplicated daemons), in $/h
NODE_PENALTY_H = float(ENV("NAP_NODE_PENALTY_H", "0.02"))
REUSE_TOL = float(ENV("NAP_REUSE_TOL", "0.10"))         # reuse a pool within +10% of best cost


class Shape:
    def __init__(self, family, vcpu, mem_gb):
        self.family, self.vcpu, self.mem_gb = family, vcpu, mem_gb

    @property
    def name(self):
        return f"n1-{self.family}-{self.vcpu}"

    @property
    def alloc_cpu_m(self):
        return self.vcpu * 1000.0 - NODE_CPU_OVH_M

    @property
    def alloc_mem_mi(self):
        return self.mem_gb * 1024.0 * (1 - NODE_MEM_OVH_FRAC) - NODE_MEM_OVH_MI

    @property
    def price_h(self):
        return self.vcpu * PRICE_VCPU_H + self.mem_gb * PRICE_GB_H

    def guest_mem(self):
        """KubeVirt guest memory string."""
        return f"{int(round(self.mem_gb * 1024))}Mi"

    def __repr__(self):
        return f"{self.name}({self.vcpu}c/{self.mem_gb:g}G)"


def catalogue():
    out = []
    for fam, (ratio, sizes) in FAMILIES.items():
        for v in sizes:
            mem = max(MIN_VM_MEM_GB, round(v * ratio, 2))
            if MIN_VM_VCPU <= v <= MAX_VM_VCPU and mem <= MAX_VM_MEM_GB:
                out.append(Shape(fam, v, mem))
    return out


# ----------------------------------------------------------------------------
# Quantities
# ----------------------------------------------------------------------------
def parse_cpu(s):
    if s is None:
        return 0.0
    s = str(s)
    if s.endswith("m"):
        return float(s[:-1])
    if s.endswith("u"):
        return float(s[:-1]) / 1e3
    if s.endswith("n"):
        return float(s[:-1]) / 1e6
    return float(s) * 1000.0


_MEM = [("Ki", 2**10), ("Mi", 2**20), ("Gi", 2**30), ("Ti", 2**40),
        ("K", 1e3), ("M", 1e6), ("G", 1e9), ("T", 1e12)]


def parse_mem(s):
    if s is None:
        return 0.0
    s = str(s)
    for suf, mult in _MEM:
        if s.endswith(suf):
            return float(s[:-len(suf)]) * mult / 2**20
    return float(s) / 2**20


def pod_request(pod):
    c = m = 0.0
    for ct in pod["spec"].get("containers", []):
        r = ct.get("resources", {}).get("requests", {})
        c += parse_cpu(r.get("cpu"))
        m += parse_mem(r.get("memory"))
    return c, m


# ----------------------------------------------------------------------------
# The guesstimator: bin-packing + cheapest shape
# ----------------------------------------------------------------------------
def ffd_fill(pods, bins):
    """First-fit-decreasing of pods [(cpu_m, mem_mi)] into existing bins
    [[free_cpu, free_mem], ...]. Mutates bins, returns the pods that did not fit."""
    left = []
    for c, m in sorted(pods, key=lambda p: (p[0], p[1]), reverse=True):
        for b in bins:
            if b[0] >= c and b[1] >= m:
                b[0] -= c
                b[1] -= m
                break
        else:
            left.append((c, m))
    return left


def nodes_needed(pods, shape):
    """How many nodes of `shape` FFD needs for `pods` (None if a pod is too big)."""
    if not pods:
        return 0
    if any(c > shape.alloc_cpu_m or m > shape.alloc_mem_mi for c, m in pods):
        return None
    bins = []
    for c, m in sorted(pods, key=lambda p: (p[0] / shape.alloc_cpu_m + p[1] / shape.alloc_mem_mi),
                       reverse=True):
        for b in bins:
            if b[0] >= c and b[1] >= m:
                b[0] -= c
                b[1] -= m
                break
        else:
            bins.append([shape.alloc_cpu_m - c, shape.alloc_mem_mi - m])
    return len(bins)


def score(pods, shape):
    n = nodes_needed(pods, shape)
    if n is None:
        return None, None
    return n * (shape.price_h + NODE_PENALTY_H), n


def best_shape(pods, shapes=None, target_nodes=None):
    """Guesstimate the node shape for `pods`; returns (shape, n_nodes, cost).

    Node SIZE follows the burst: the smallest vCPU size that hosts all `pods` in
    <= target_nodes nodes (small bursts -> small nodes, big ramps -> bigger
    nodes, so a node stays small enough to be scaled in later). The FAMILY
    (highcpu/standard/highmem) at that size is the cheapest fit, i.e. the one
    whose RAM/vCPU ratio matches the pods."""
    target_nodes = target_nodes or TARGET_NODES
    by_size = {}
    for s in shapes or catalogue():
        cost, n = score(pods, s)
        if cost is None:
            continue
        if s.vcpu not in by_size or (cost, n) < by_size[s.vcpu][:2]:
            by_size[s.vcpu] = (cost, n, s)
    if not by_size:
        return None, 0, None
    for v in sorted(by_size):
        cost, n, s = by_size[v]
        if n <= target_nodes:
            return s, n, cost
    cost, n, s = by_size[max(by_size)]
    return s, n, cost


# ----------------------------------------------------------------------------
# kubectl helpers
# ----------------------------------------------------------------------------
def kubectl(kubeconfig, args, inp=None, check=False):
    p = subprocess.run(["kubectl", "--kubeconfig", kubeconfig] + args, input=inp,
                       text=True, capture_output=True)
    if p.returncode != 0:
        sys.stderr.write(f"kubectl {' '.join(args[:4])}: {p.stderr.strip()}\n")
        if check:
            raise RuntimeError(p.stderr)
        return None
    return p.stdout


def kjson(kubeconfig, args):
    out = kubectl(kubeconfig, args + ["-o", "json"])
    return json.loads(out) if out else None


ANN_MIN = "cluster.x-k8s.io/cluster-api-autoscaler-node-group-min-size"
ANN_MAX = "cluster.x-k8s.io/cluster-api-autoscaler-node-group-max-size"
ANN_CAP_CPU = "capacity.cluster-autoscaler.kubernetes.io/cpu"
ANN_CAP_MEM = "capacity.cluster-autoscaler.kubernetes.io/memory"
ANN_CAP_PODS = "capacity.cluster-autoscaler.kubernetes.io/maxPods"
LBL_NAP = "capnap.g5k/auto-provisioned"
LBL_CLUSTER = "cluster.x-k8s.io/cluster-name"
LBL_MD = "cluster.x-k8s.io/deployment-name"
LBL_SHAPE = "capnap.g5k/shape"


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


# ----------------------------------------------------------------------------
# The controller
# ----------------------------------------------------------------------------
class NapController:
    def __init__(self, a):
        self.a = a
        self.mgmt = a.management_kubeconfig
        self.wl = a.workload_kubeconfig
        self.ns = a.namespace
        self.shapes = catalogue()
        self.empty_since = {}          # pool -> time it was first seen at 0 replicas
        self.t0 = time.time()
        self.pool_csv = None
        if a.out_pools:
            self.pool_csv = open(a.out_pools, "w", newline="")
            self.pool_w = csv.writer(self.pool_csv)
            self.pool_w.writerow(["t_s", "pool", "shape", "vcpu", "mem_gb", "auto",
                                  "replicas", "ready"])
        self.decisions = open(a.out_decisions, "a") if a.out_decisions else None

    # ---------- read state ----------
    def pools(self):
        """MachineDeployments of this cluster with their shape."""
        mds = kjson(self.mgmt, ["-n", self.ns, "get", "machinedeployments",
                                "-l", f"{LBL_CLUSTER}={self.a.cluster}"]) or {"items": []}
        tmpls = kjson(self.mgmt, ["-n", self.ns, "get", "kubevirtmachinetemplates"]) or {"items": []}
        tshape = {}
        for t in tmpls["items"]:
            dom = (t["spec"]["template"]["spec"]["virtualMachineTemplate"]["spec"]
                   ["template"]["spec"]["domain"])
            v = int(dom.get("cpu", {}).get("cores", 1))
            mem_gb = parse_mem(dom.get("memory", {}).get("guest", "4Gi")) / 1024.0
            # base pools carry no label: they are the paper's n1-standard-N
            fam = t["metadata"].get("labels", {}).get(LBL_SHAPE, "standard")
            tshape[t["metadata"]["name"]] = Shape(fam, v, round(mem_gb, 2))
        out = []
        for md in mds["items"]:
            ann = md["metadata"].get("annotations", {})
            tname = md["spec"]["template"]["spec"]["infrastructureRef"]["name"]
            st = md.get("status", {})
            out.append({
                "name": md["metadata"]["name"],
                "auto": md["metadata"].get("labels", {}).get(LBL_NAP) == "true",
                "shape": tshape.get(tname),
                "template": tname,
                "replicas": int(md["spec"].get("replicas", 0) or 0),
                "ready": int(st.get("readyReplicas", 0) or 0),
                "min": int(ann.get(ANN_MIN, 0)),
                "max": int(ann.get(ANN_MAX, 0)),
                "obj": md,
            })
        return out

    def workload_state(self, now):
        """Unschedulable pods + free room on schedulable Ready worker nodes."""
        pods = kjson(self.wl, ["get", "pods", "-A"]) or {"items": []}
        nodes = kjson(self.wl, ["get", "nodes"]) or {"items": []}
        used = {}
        pending = []
        for p in pods["items"]:
            ph = p.get("status", {}).get("phase")
            if ph in ("Succeeded", "Failed"):
                continue
            node = p["spec"].get("nodeName")
            c, m = pod_request(p)
            if node:
                u = used.setdefault(node, [0.0, 0.0])
                u[0] += c
                u[1] += m
                continue
            if any(o.get("kind") == "DaemonSet" for o in p["metadata"].get("ownerReferences", [])):
                continue
            unsched = any(cd.get("type") == "PodScheduled" and cd.get("status") == "False"
                          and cd.get("reason") == "Unschedulable"
                          for cd in p.get("status", {}).get("conditions", []))
            if not unsched:
                continue
            created = p["metadata"].get("creationTimestamp")
            age = (now - calendar.timegm(time.strptime(created, "%Y-%m-%dT%H:%M:%SZ"))
                   if created else 999)
            if age < self.a.min_pod_age:
                continue
            pending.append((c, m))
        free = []
        for n in nodes["items"]:
            lb = n["metadata"].get("labels", {})
            if "node-role.kubernetes.io/control-plane" in lb or "node-role.kubernetes.io/master" in lb:
                continue
            if n["spec"].get("unschedulable"):
                continue
            if any(t.get("effect") in ("NoSchedule", "NoExecute") for t in n["spec"].get("taints", [])):
                continue
            if not any(c["type"] == "Ready" and c["status"] == "True"
                       for c in n["status"].get("conditions", [])):
                continue
            al = n["status"]["allocatable"]
            u = used.get(n["metadata"]["name"], [0.0, 0.0])
            free.append([parse_cpu(al.get("cpu")) - u[0], parse_mem(al.get("memory")) - u[1]])
        return pending, free

    # ---------- act ----------
    def totals(self, pools):
        cpu = sum(p["replicas"] * p["shape"].vcpu for p in pools if p["shape"])
        mem = sum(p["replicas"] * p["shape"].mem_gb for p in pools if p["shape"])
        return cpu, mem

    def cap_by_limits(self, pools, shape, n):
        cpu, mem = self.totals(pools)
        room_cpu = (self.a.max_cpu - cpu) // shape.vcpu
        room_mem = (self.a.max_mem_gb - mem) // shape.mem_gb
        return int(max(0, min(n, room_cpu, room_mem, self.a.max_step_nodes)))

    def scale(self, pool, new_replicas, why):
        log(f"SCALE {pool['name']} {pool['replicas']} -> {new_replicas}  ({why})")
        if self.a.dry_run:
            return
        kubectl(self.mgmt, ["-n", self.ns, "scale", "machinedeployment", pool["name"],
                            f"--replicas={new_replicas}"])

    def create_pool(self, base, shape, n, why):
        name = f"{self.a.cluster}-nap-{shape.family}-{shape.vcpu}"
        log(f"CREATE pool {name} {shape} replicas={n}  ({why})")
        if self.a.dry_run:
            return
        # 1) KubevirtMachineTemplate: clone the base pool's VM template, change the size
        t = kjson(self.mgmt, ["-n", self.ns, "get", "kubevirtmachinetemplate", base["template"]])
        t = {"apiVersion": t["apiVersion"], "kind": t["kind"],
             "metadata": {"name": name, "namespace": self.ns,
                          "labels": {LBL_NAP: "true", LBL_CLUSTER: self.a.cluster,
                                     LBL_SHAPE: shape.family}},
             "spec": copy.deepcopy(t["spec"])}
        dom = (t["spec"]["template"]["spec"]["virtualMachineTemplate"]["spec"]
               ["template"]["spec"]["domain"])
        dom.setdefault("cpu", {})["cores"] = shape.vcpu
        dom.setdefault("memory", {})["guest"] = shape.guest_mem()
        # 2) MachineDeployment: clone the base pool, point it at the new template
        md = base["obj"]
        spec = copy.deepcopy(md["spec"])
        spec["replicas"] = n
        spec["selector"] = {"matchLabels": {LBL_CLUSTER: self.a.cluster, LBL_MD: name}}
        spec["template"].setdefault("metadata", {})["labels"] = {
            LBL_CLUSTER: self.a.cluster, LBL_MD: name}
        spec["template"]["spec"]["infrastructureRef"]["name"] = name
        pool_max = int(min(self.a.pool_max, self.a.max_cpu // shape.vcpu,
                           self.a.max_mem_gb // shape.mem_gb))
        new_md = {"apiVersion": md["apiVersion"], "kind": md["kind"],
                  "metadata": {"name": name, "namespace": self.ns,
                               "labels": {LBL_NAP: "true", LBL_CLUSTER: self.a.cluster,
                                          LBL_SHAPE: shape.family},
                               "annotations": {
                                   ANN_MIN: "0", ANN_MAX: str(pool_max),
                                   ANN_CAP_CPU: str(shape.vcpu),
                                   ANN_CAP_MEM: shape.guest_mem(),
                                   ANN_CAP_PODS: "110"}},
                  "spec": spec}
        doc = json.dumps({"apiVersion": "v1", "kind": "List", "items": [t, new_md]})
        kubectl(self.mgmt, ["apply", "-f", "-"], inp=doc)
        self.empty_since.pop(name, None)

    def gc(self, pools, now):
        for p in pools:
            if not p["auto"]:
                continue
            if p["replicas"] == 0 and p["ready"] == 0:
                since = self.empty_since.setdefault(p["name"], now)
                if now - since >= self.a.gc_idle:
                    log(f"DELETE empty pool {p['name']} (empty {int(now - since)}s)")
                    if not self.a.dry_run:
                        kubectl(self.mgmt, ["-n", self.ns, "delete", "machinedeployment", p["name"],
                                            "--wait=false"])
                        kubectl(self.mgmt, ["-n", self.ns, "delete", "kubevirtmachinetemplate",
                                            p["template"], "--wait=false"])
                    self.empty_since.pop(p["name"], None)
            else:
                self.empty_since.pop(p["name"], None)

    def step(self):
        now = time.time()
        pools = self.pools()
        if self.pool_csv:
            el = round(now - self.t0, 1)
            for p in pools:
                s = p["shape"]
                self.pool_w.writerow([el, p["name"], s.name if s else "?", s.vcpu if s else "",
                                      s.mem_gb if s else "", int(p["auto"]), p["replicas"], p["ready"]])
            self.pool_csv.flush()
        self.gc(pools, now)
        base = next((p for p in pools if not p["auto"]), None)
        if base is None or base["shape"] is None:
            log("no base pool yet")
            return
        pending, free = self.workload_state(now)
        if not pending:
            return
        # --- what is already on its way: free room + booting nodes ---
        bins = [list(b) for b in free]
        for p in pools:
            if p["shape"]:
                for _ in range(max(0, p["replicas"] - p["ready"])):
                    bins.append([p["shape"].alloc_cpu_m, p["shape"].alloc_mem_mi])
        left = ffd_fill(pending, bins)
        if not left:
            return
        # --- guesstimate: SHAPE from the whole pending set (stable, sized to the
        #     burst), NODE COUNT from the pods nothing is coming for yet ---
        shape, _, _ = best_shape(pending, self.shapes)
        if shape is None or nodes_needed(left, shape) is None:
            shape, _, _ = best_shape(left, self.shapes)
        cost, n = score(left, shape) if shape else (None, 0)
        if shape is None:
            log(f"{len(left)} pending pods fit no catalogue shape (largest "
                f"{max(c for c, _ in left):.0f}m/{max(m for _, m in left):.0f}Mi)")
            return
        why = (f"{len(left)}/{len(pending)} pods unplaced, {sum(c for c, _ in left)/1000:.2f} cores "
               f"{sum(m for _, m in left)/1024:.2f} GB -> best {shape} x{n} ${cost:.3f}/h")
        # --- reuse an existing pool whose shape is nearly as cheap ---
        target, tn = None, n
        for p in sorted(pools, key=lambda p: (not p["auto"], p["name"])):
            if not p["shape"] or p["replicas"] >= p["max"]:
                continue
            if p["shape"].vcpu != shape.vcpu and p["shape"].name != shape.name:
                continue        # only reuse a pool of the guessed size
            pc, pn = score(left, p["shape"])
            if pc is not None and pc <= cost * (1 + REUSE_TOL):
                if target is None or pc < score(left, target["shape"])[0]:
                    target, tn = p, pn
        if target is not None:
            add = self.cap_by_limits(pools, target["shape"], min(tn, target["max"] - target["replicas"]))
            if add > 0:
                self.scale(target, target["replicas"] + add, why + f"; reuse {target['name']} +{add}")
                self.record(now, "scale", target["name"], target["shape"], add, why)
            return
        n = self.cap_by_limits(pools, shape, n)
        if n <= 0:
            log("cluster resource limit reached, " + why)
            return
        name = f"{self.a.cluster}-nap-{shape.family}-{shape.vcpu}"
        existing = next((p for p in pools if p["name"] == name), None)
        if existing:   # same shape exists but is at its max
            log(f"pool {name} at max {existing['max']}, " + why)
            return
        self.create_pool(base, shape, n, why)
        self.record(now, "create", name, shape, n, why)

    def record(self, now, action, pool, shape, n, why):
        if self.decisions:
            self.decisions.write(json.dumps({"t_s": round(now - self.t0, 1), "action": action,
                                             "pool": pool, "shape": shape.name, "vcpu": shape.vcpu,
                                             "mem_gb": shape.mem_gb, "nodes": n, "why": why}) + "\n")
            self.decisions.flush()

    def run(self):
        log(f"NAP controller for cluster {self.a.cluster}: interval {self.a.interval}s, "
            f"limits {self.a.max_cpu} vCPU / {self.a.max_mem_gb} GB, "
            f"catalogue {', '.join(s.name for s in self.shapes)}")
        end = time.time() + self.a.duration if self.a.duration else None
        while end is None or time.time() < end:
            t = time.time()
            try:
                self.step()
            except Exception as e:      # never die mid-run: log and keep going
                log("step error:", repr(e))
            time.sleep(max(0.0, self.a.interval - (time.time() - t)))


# ----------------------------------------------------------------------------
# Offline helpers
# ----------------------------------------------------------------------------
def parse_pods_spec(s):
    """'500m:1024Mi*20,250m:256Mi*10' -> list of (cpu_m, mem_mi)."""
    pods = []
    for part in s.split(","):
        part = part.strip()
        k = 1
        if "*" in part:
            part, k = part.split("*")
        c, m = part.split(":")
        pods += [(parse_cpu(c), parse_mem(m))] * int(k)
    return pods


def explain(pods, top=6):
    rows = []
    for s in catalogue():
        cost, n = score(pods, s)
        if cost is not None:
            rows.append((cost, n, s))
    rows.sort(key=lambda r: (r[0], r[1]))
    tc = sum(c for c, _ in pods) / 1000
    tm = sum(m for _, m in pods) / 1024
    print(f"{len(pods)} pods, {tc:.2f} cores / {tm:.2f} GB (ratio {tm / max(tc, 1e-9):.2f} GB/core)")
    for cost, n, s in rows[:top]:
        print(f"   {s.name:16s} {s.vcpu:3d}c {s.mem_gb:6.2f}G  x{n:<3d} ${cost:.3f}/h")
    s, n, cost = best_shape(pods)
    print(f"   -> PICK {s.name} x{n} (${cost:.3f}/h; smallest size needing <= {TARGET_NODES} nodes)")


def selftest():
    import random
    random.seed(1)
    here = os.path.dirname(os.path.abspath(__file__))
    e1csv = os.path.join(here, "..", "e1", "e1_workload.csv")
    print("== E2 TeaStore burst: 20 replicas of 500m/1024Mi (paper Table III) ==")
    explain([(500, 1024)] * 20)
    if os.path.exists(e1csv):
        rows = list(csv.DictReader(open(e1csv)))
        print("\n== E1 burst: first 60 tasks of the Google-trace workload ==")
        explain([(float(r["cpu_m"]), float(r["mem_mb"]) * 1e6 / 2**20) for r in rows[:60]])
        print("\n== E1 burst: 200 random tasks ==")
        explain([(float(r["cpu_m"]), float(r["mem_mb"]) * 1e6 / 2**20)
                 for r in random.sample(rows, 200)])
    print("\n== memory-heavy burst: 10 x 1 core / 6 GiB ==")
    explain([(1000, 6144)] * 10)
    # invariants
    assert nodes_needed([(500, 1024)] * 7, Shape("standard", 4, 15)) == 1
    assert nodes_needed([(5000, 100)], Shape("standard", 4, 15)) is None
    left = ffd_fill([(1000, 1000)] * 3, [[2500, 5000]])
    assert len(left) == 1, left
    print("\nselftest OK")


def report(pools_csv):
    """Paper Table V: node types and quantities at the moment of peak supply."""
    rows = list(csv.DictReader(open(pools_csv)))
    by_t = {}
    for r in rows:
        by_t.setdefault(r["t_s"], []).append(r)
    def supply(rs):
        return sum(int(r["ready"]) * float(r["vcpu"] or 0) for r in rs)
    t_peak = max(by_t, key=lambda t: supply(by_t[t]))
    print(f"peak supply at t={t_peak}s: {supply(by_t[t_peak]):.0f} vCPU")
    print(f"{'node type':18s} {'mem GB':>7s} {'vCPU':>5s} {'qty':>4s}  pool")
    agg = {}
    for r in by_t[t_peak]:
        if int(r["ready"]) > 0:
            k = (r["shape"], r["mem_gb"], r["vcpu"])
            agg[k] = agg.get(k, 0) + int(r["ready"])
    for (shape, mem, v), q in sorted(agg.items(), key=lambda kv: -kv[1]):
        print(f"{shape:18s} {float(mem):7.2f} {v:>5s} {q:4d}")
    created = sorted({r["pool"] for r in rows if r["auto"] == "1"})
    print(f"auto-provisioned pools over the run: {len(created)} -> {', '.join(created) or '-'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--cluster", required=True, help="Cluster API cluster name")
    r.add_argument("--workload-kubeconfig", required=True)
    r.add_argument("--management-kubeconfig", default="/root/.kube/config")
    r.add_argument("--namespace", default="default")
    r.add_argument("--interval", type=float, default=float(ENV("NAP_INTERVAL", "5")))
    r.add_argument("--min-pod-age", type=float, default=float(ENV("NAP_MIN_POD_AGE", "3")),
                   help="ignore pods pending for less than this (scheduler's turn)")
    r.add_argument("--max-cpu", type=float, default=float(ENV("NAP_MAX_CPU", "200")),
                   help="cluster-wide vCPU limit (GKE NAP resource limit)")
    r.add_argument("--max-mem-gb", type=float, default=float(ENV("NAP_MAX_MEM_GB", "700")))
    r.add_argument("--pool-max", type=int, default=int(ENV("NAP_POOL_MAX", "100")))
    r.add_argument("--max-step-nodes", type=int, default=int(ENV("NAP_MAX_STEP_NODES", "20")),
                   help="max nodes added in one decision")
    r.add_argument("--gc-idle", type=float, default=float(ENV("NAP_GC_IDLE", "300")),
                   help="delete an auto pool after this many seconds at 0 nodes")
    r.add_argument("--duration", type=float, default=0, help="stop after N s (0 = forever)")
    r.add_argument("--out-pools", default=None, help="CSV of pool sizes over time")
    r.add_argument("--out-decisions", default=None, help="JSONL of every decision")
    r.add_argument("--dry-run", action="store_true", help="decide and log, change nothing")
    p = sub.add_parser("plan")
    p.add_argument("--pods", required=True, help="e.g. '500m:1024Mi*20,250m:256Mi*10'")
    sub.add_parser("selftest")
    rp = sub.add_parser("report")
    rp.add_argument("--pools-csv", required=True)
    a = ap.parse_args()
    if a.cmd == "run":
        NapController(a).run()
    elif a.cmd == "plan":
        explain(parse_pods_spec(a.pods), top=10)
    elif a.cmd == "selftest":
        selftest()
    elif a.cmd == "report":
        report(a.pools_csv)


if __name__ == "__main__":
    main()

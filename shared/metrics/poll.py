#!/usr/bin/env python3
"""
Metrics poller: sample demand d_t and supply s_t over time.

  demand  = sum of CPU/memory *requests* of the application pods
            (phase not Succeeded/Failed), in the given namespace.
  supply  = sum of CPU/memory *allocatable* of the Ready cluster nodes.

Writes a CSV time series consumed by compute_spec.py. Runs `kubectl`.
"""
import argparse
import csv
import json
import subprocess
import sys
import time


def kget(args):
    p = subprocess.run(["kubectl"] + args, capture_output=True, text=True)
    if p.returncode != 0:
        sys.stderr.write(p.stderr)
        return None
    return json.loads(p.stdout)


def parse_cpu(s):
    """Any Kubernetes CPU quantity -> millicores (float)."""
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
    """Any Kubernetes memory quantity -> Mebibytes (float)."""
    if s is None:
        return 0.0
    s = str(s)
    for suf, mult in _MEM:
        if s.endswith(suf):
            return float(s[:-len(suf)]) * mult / (2**20)
    return float(s) / (2**20)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--namespace", default="e1")
    ap.add_argument("--interval", type=float, default=10.0, help="sampling period (s)")
    ap.add_argument("--duration", type=float, default=600.0, help="total poll time (s)")
    ap.add_argument("--out", default="/w/metrics/timeseries.csv")
    args = ap.parse_args()

    f = open(args.out, "w", newline="")
    w = csv.writer(f)
    w.writerow(["t_s", "demand_cpu_m", "demand_mem_mi",
                "supply_cpu_m", "supply_mem_mi", "n_nodes", "n_pods"])

    t0 = time.time()
    while True:
        el = time.time() - t0
        if el > args.duration:
            break

        pods = kget(["get", "pods", "-n", args.namespace, "-o", "json"]) or {"items": []}
        dcpu = dmem = 0.0
        npods = 0
        for pod in pods["items"]:
            if pod.get("status", {}).get("phase", "") in ("Succeeded", "Failed"):
                continue
            npods += 1
            for cont in pod["spec"]["containers"]:
                req = cont.get("resources", {}).get("requests", {})
                dcpu += parse_cpu(req.get("cpu"))
                dmem += parse_mem(req.get("memory"))

        nodes = kget(["get", "nodes", "-o", "json"]) or {"items": []}
        scpu = smem = 0.0
        nn = 0
        for nd in nodes["items"]:
            # Supply = the autoscaled WORKER pool only. Exclude the control-plane
            # VM (it is infrastructure overhead, not a paper "node"), matching the
            # paper's supply definition.
            labels = nd.get("metadata", {}).get("labels", {})
            if ("node-role.kubernetes.io/control-plane" in labels
                    or "node-role.kubernetes.io/master" in labels):
                continue
            conds = nd.get("status", {}).get("conditions", [])
            if not any(c["type"] == "Ready" and c["status"] == "True" for c in conds):
                continue
            nn += 1
            alloc = nd["status"]["allocatable"]
            scpu += parse_cpu(alloc.get("cpu"))
            smem += parse_mem(alloc.get("memory"))

        w.writerow([round(el, 1), round(dcpu, 1), round(dmem, 1),
                    round(scpu, 1), round(smem, 1), nn, npods])
        f.flush()
        print(f"[{el:7.1f}s] demand {dcpu/1000:6.2f} cores / {dmem/1024:6.2f} GB | "
              f"supply {scpu/1000:6.2f} cores / {smem/1024:6.2f} GB | "
              f"nodes {nn} pods {npods}", flush=True)

        time.sleep(max(0.0, args.interval - (time.time() - t0 - el)))

    f.close()
    print("wrote", args.out)


if __name__ == "__main__":
    main()

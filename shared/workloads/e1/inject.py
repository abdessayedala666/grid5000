#!/usr/bin/env python3
"""
Workload injector: turn the E1 CSV into Kubernetes objects applied over time.

Each task becomes either an nginx Deployment (long-running service) or a
busybox Job that sleeps for its duration (short task). CPU/memory requests are
taken from the task. Tasks are created at their arrival time, scaled by
--speedup so a 2-hour workload can be replayed in minutes for local testing.

Runs `kubectl` via subprocess (needs a working kubeconfig in the environment).
"""
import argparse
import csv
import subprocess
import sys
import time


def kubectl_apply(yaml_text):
    p = subprocess.run(["kubectl", "apply", "-f", "-"], input=yaml_text,
                       text=True, capture_output=True)
    if p.returncode != 0:
        sys.stderr.write(p.stderr)
    return p.returncode


def deploy_yaml(name, ns, cpu_m, mem_mi):
    return f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {name}
  namespace: {ns}
  labels: {{app: e1workload}}
spec:
  replicas: 1
  selector: {{matchLabels: {{task: {name}}}}}
  template:
    metadata:
      labels: {{app: e1workload, task: {name}}}
    spec:
      terminationGracePeriodSeconds: 0
      containers:
      - name: c
        image: nginx:alpine
        resources:
          requests: {{cpu: "{cpu_m}m", memory: "{mem_mi}Mi"}}
"""


def job_yaml(name, ns, cpu_m, mem_mi, sleep_s):
    return f"""apiVersion: batch/v1
kind: Job
metadata:
  name: {name}
  namespace: {ns}
  labels: {{app: e1workload}}
spec:
  backoffLimit: 0
  ttlSecondsAfterFinished: 120
  template:
    metadata:
      labels: {{app: e1workload, task: {name}}}
    spec:
      restartPolicy: Never
      terminationGracePeriodSeconds: 0
      containers:
      - name: c
        image: busybox:1.36
        command: ["sh", "-c", "sleep {sleep_s}"]
        resources:
          requests: {{cpu: "{cpu_m}m", memory: "{mem_mi}Mi"}}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="/w/workload/e1_workload.csv")
    ap.add_argument("--namespace", default="e1")
    ap.add_argument("--speedup", type=float, default=1.0,
                    help="replay acceleration (e.g. 120 -> 2h becomes 1min)")
    ap.add_argument("--limit", type=int, default=0, help="only first N tasks (0 = all)")
    ap.add_argument("--req-scale", type=float, default=1.0,
                    help="scale CPU/mem requests (shrink for local single-host tests)")
    ap.add_argument("--min-sleep", type=float, default=5.0, help="floor on Job sleep (s)")
    args = ap.parse_args()

    rows = []
    with open(args.csv) as f:
        rows = list(csv.DictReader(f))
    rows.sort(key=lambda r: float(r["arrival_s"]))
    if args.limit > 0:
        rows = rows[:args.limit]

    subprocess.run(["kubectl", "create", "namespace", args.namespace],
                   capture_output=True, text=True)

    t0 = time.time()
    created = 0
    for r in rows:
        target = float(r["arrival_s"]) / args.speedup
        now = time.time() - t0
        if target > now:
            time.sleep(target - now)
        cpu_m = max(1, int(round(int(r["cpu_m"]) * args.req_scale)))
        mem_mi = max(4, int(round(int(r["mem_mb"]) * args.req_scale)))
        if r["kind"] == "Deployment":
            y = deploy_yaml(r["id"], args.namespace, cpu_m, mem_mi)
        else:
            sl = int(max(args.min_sleep, float(r["run_s"]) / args.speedup))
            y = job_yaml(r["id"], args.namespace, cpu_m, mem_mi, sl)
        kubectl_apply(y)
        created += 1
        if created % 25 == 0:
            print(f"[{now:7.1f}s] created {created}/{len(rows)}", flush=True)
    print(f"done: created {created} objects over {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()

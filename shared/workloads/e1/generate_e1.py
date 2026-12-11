#!/usr/bin/env python3
"""
E1 workload generator  --  reproduction of Tamiru et al. (CloudCom 2020).

The paper builds its E1 workload by fitting statistical distributions on the
Google cluster traces (task duration, CPU request, memory request) and
generating a 2-hour workload of 2,467 tasks. Long-running tasks become nginx
Deployments, short-running tasks become Jobs.

We do not have the raw Google traces here, so we reproduce the *method*:
draw each task from a log-normal distribution whose mean and standard
deviation match the per-column statistics reported in Table I of the paper,
clipped to the reported [min, max] range. This yields a workload with the
same marginal characteristics (heavy right-skew in duration, moderate skew in
CPU/memory requests).

Output: a CSV describing every task. A separate injector turns this CSV into
Kubernetes objects applied over time. Only the Python standard library is used.
"""
import argparse
import csv
import math
import random
import sys

# ----------------------------------------------------------------------
# Table I statistics (Google-traces-derived workload, E1).
#   n = 2467 tasks.  std_err = std / sqrt(n)  ->  std = std_err * sqrt(n).
# ----------------------------------------------------------------------
N_TASKS = 2467
_SQRT_N = math.sqrt(N_TASKS)

STATS = {
    # column          min        max         mean       std_err
    "duration_s": (0.97, 178600.77, 1451.52, 99.77),
    "cpu_m":      (15.0, 3760.00,    258.41,  4.73),
    "mem_mb":     (13.0, 2633.00,    256.83,  4.46),
}


def lognormal_params(mean, std):
    """Method-of-moments: real-space (mean, std) -> log-space (mu, sigma)."""
    var = std * std
    sigma2 = math.log(1.0 + var / (mean * mean))
    sigma = math.sqrt(sigma2)
    mu = math.log(mean) - 0.5 * sigma2
    return mu, sigma


def draw_clipped_lognormal(rng, mean, std, lo, hi):
    """Draw one log-normal sample matching (mean, std), clipped to [lo, hi]."""
    mu, sigma = lognormal_params(mean, std)
    for _ in range(1000):
        x = math.exp(rng.gauss(mu, sigma))
        if lo <= x <= hi:
            return x
    return min(max(x, lo), hi)  # give up after 1000 tries, clamp


def gen_column(rng, name):
    lo, hi, mean, std_err = STATS[name]
    std = std_err * _SQRT_N
    return [draw_clipped_lognormal(rng, mean, std, lo, hi) for _ in range(N_TASKS)]


def summarize(label, values, unit):
    n = len(values)
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / n
    std = math.sqrt(var)
    std_err = std / math.sqrt(n)
    print(
        f"  {label:<16} min={min(values):>10.2f}  max={max(values):>12.2f}  "
        f"mean={mean:>9.2f}  std_err={std_err:>7.2f}   ({unit})"
    )


def main():
    ap = argparse.ArgumentParser(description="Generate the E1 workload (Table I stats).")
    ap.add_argument("--out", default="e1_workload.csv", help="output CSV path")
    ap.add_argument("--seed", type=int, default=42, help="RNG seed (reproducibility)")
    ap.add_argument("--window", type=float, default=7200.0,
                    help="arrival window in seconds (default 7200 = 2h)")
    ap.add_argument("--long-threshold", type=float, default=7200.0,
                    help="duration (s) at/above which a task is a long-running "
                         "Deployment; below it is a Job (default 7200)")
    ap.add_argument("--jmax", type=float, default=7200.0,
                    help="cap Job run duration to this many seconds (default 7200)")
    args = ap.parse_args()

    rng = random.Random(args.seed)

    durations = gen_column(rng, "duration_s")
    cpus = gen_column(rng, "cpu_m")
    mems = gen_column(rng, "mem_mb")
    arrivals = sorted(rng.uniform(0.0, args.window) for _ in range(N_TASKS))

    rows = []
    n_deploy = 0
    for i in range(N_TASKS):
        dur = durations[i]
        kind = "Deployment" if dur >= args.long_threshold else "Job"
        if kind == "Deployment":
            n_deploy += 1
            run_s = 0  # 0 = runs for the whole experiment (persistent service)
        else:
            run_s = min(dur, args.jmax)
        rows.append({
            "id": f"t{i:04d}",
            "kind": kind,
            "arrival_s": round(arrivals[i], 2),
            "duration_s": round(dur, 2),
            "run_s": round(run_s, 2),
            "cpu_m": int(round(cpus[i])),
            "mem_mb": int(round(mems[i])),
        })

    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "kind", "arrival_s", "duration_s",
                                          "run_s", "cpu_m", "mem_mb"])
        w.writeheader()
        w.writerows(rows)

    # ------------------------------------------------------------------
    # Report: compare generated marginals against the paper's Table I.
    # ------------------------------------------------------------------
    print(f"\nGenerated {N_TASKS} tasks -> {args.out}")
    print(f"  Deployments (long): {n_deploy:>5}   Jobs (short): {N_TASKS - n_deploy:>5}   "
          f"(threshold = {args.long_threshold:.0f}s)")
    print("\nGenerated marginals (compare to paper Table I):")
    summarize("Duration", durations, "seconds")
    summarize("CPU request", cpus, "millicores")
    summarize("Memory request", mems, "MB")
    print("\nPaper Table I (target):")
    print("  Duration         min=      0.97  max=   178600.77  mean=  1451.52  std_err=  99.77   (seconds)")
    print("  CPU request      min=     15.00  max=     3760.00  mean=   258.41  std_err=   4.73   (millicores)")
    print("  Memory request   min=     13.00  max=     2633.00  mean=   256.83  std_err=   4.46   (MB)")
    total_cpu = sum(cpus) / 1000.0
    total_mem = sum(mems) / 1024.0
    print(f"\nAggregate if all tasks ran at once: ~{total_cpu:.0f} CPU cores, "
          f"~{total_mem:.0f} GB memory (upper bound on peak demand).")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Compute the *concurrent* resource demand over time from the E1 workload CSV.

This is the demand signal d_t the paper plots (the "demand" lines in Fig. 4):
at each instant, sum the CPU/memory requests of the tasks that are active
(a Job is active from its arrival until arrival+run; a Deployment is a
persistent service, active from arrival to the end of the experiment).

Pure standard library. Output: a CSV time series + printed peak demand.
"""
import argparse
import csv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="../e1_workload.csv")
    ap.add_argument("--out", default="demand_profile.csv")
    ap.add_argument("--window", type=float, default=9000.0,
                    help="horizon in seconds (default 9000 = 2h inject + 30min observe)")
    ap.add_argument("--step", type=float, default=10.0, help="sampling step (s)")
    args = ap.parse_args()

    events = []  # (start, end, cpu_m, mem_mb)
    with open(args.csv) as f:
        for r in csv.DictReader(f):
            a = float(r["arrival_s"])
            end = float("inf") if r["kind"] == "Deployment" else a + float(r["run_s"])
            events.append((a, end, int(r["cpu_m"]), int(r["mem_mb"])))

    rows = []
    peak_cpu = peak_mem = 0.0
    t = 0.0
    while t <= args.window:
        c = m = 0
        for a, end, cpu, mem in events:
            if a <= t < end:
                c += cpu
                m += mem
        cores, gb = c / 1000.0, m / 1024.0
        peak_cpu, peak_mem = max(peak_cpu, cores), max(peak_mem, gb)
        rows.append((round(t, 1), round(cores, 3), round(gb, 3), c, m))
        t += args.step

    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_s", "cpu_cores", "mem_gb", "cpu_m", "mem_mb"])
        w.writerows(rows)

    print(f"demand profile -> {args.out} ({len(rows)} samples, step {args.step:.0f}s)")
    print(f"peak concurrent demand: {peak_cpu:.1f} CPU cores, {peak_mem:.1f} GB memory")


if __name__ == "__main__":
    main()

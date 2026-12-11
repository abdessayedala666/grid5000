#!/usr/bin/env python3
"""Render the E1 concurrent-demand profile as a PNG (matplotlib)."""
import argparse
import csv

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="demand_profile.csv")
    ap.add_argument("--out", default="e1_demand.png")
    args = ap.parse_args()

    t, cpu, mem = [], [], []
    with open(args.csv) as f:
        for r in csv.DictReader(f):
            t.append(float(r["t_s"]))
            cpu.append(float(r["cpu_cores"]))
            mem.append(float(r["mem_gb"]))

    fig, ax1 = plt.subplots(figsize=(9, 4.5))
    ax1.plot(t, cpu, color="#1f77b4", lw=1.8, label="CPU demand")
    ax1.set_xlabel("Time (seconds)")
    ax1.set_ylabel("CPU cores", color="#1f77b4")
    ax1.tick_params(axis="y", labelcolor="#1f77b4")
    ax1.axvline(7200, color="gray", ls="--", lw=1)
    ax1.text(7200, ax1.get_ylim()[1] * 0.02, " injection ends", color="gray", fontsize=8)

    ax2 = ax1.twinx()
    ax2.plot(t, mem, color="#d62728", lw=1.8, label="Memory demand")
    ax2.set_ylabel("Memory (GB)", color="#d62728")
    ax2.tick_params(axis="y", labelcolor="#d62728")

    ax1.set_title("E1 generated workload — concurrent resource demand (what the autoscaler must track)")
    ax1.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(args.out, dpi=120)
    print("wrote", args.out)


if __name__ == "__main__":
    main()

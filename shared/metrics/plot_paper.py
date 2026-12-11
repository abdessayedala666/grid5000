#!/usr/bin/env python3
"""
Render demand-vs-supply plots in the SAME scale/format as the paper's Fig. 4,
so our Grid'5000 results can be placed side-by-side with the paper for
comparison. Two figures per run: CPU (cores) and memory (GB), each showing
demand vs supply over time.

Fixed axes match the paper's Fig. 4:  CPU 0..180 cores, Memory 0..700 GB,
time 0..9000 s (E1: 2h inject + 30min observe). Override with flags if needed.

Input: the timeseries.csv produced by poll.py.
"""
import argparse
import csv

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def load(csv_path):
    t, dcpu, scpu, dmem, smem = [], [], [], [], []
    with open(csv_path) as f:
        for r in csv.DictReader(f):
            t.append(float(r["t_s"]))
            dcpu.append(float(r["demand_cpu_m"]) / 1000.0)
            scpu.append(float(r["supply_cpu_m"]) / 1000.0)
            dmem.append(float(r["demand_mem_mi"]) / 1024.0)
            smem.append(float(r["supply_mem_mi"]) / 1024.0)
    return t, dcpu, scpu, dmem, smem


def one_plot(t, demand, supply, ylabel, ymax, title, out, inject_end, xmax=9000):
    fig, ax = plt.subplots(figsize=(6.4, 4.0))
    ax.plot(t, demand, color="#1f77b4", lw=1.6, label="demand (CA)")
    ax.plot(t, supply, color="#d62728", lw=1.6, label="supply (CA)")
    ax.axvline(inject_end, color="gray", ls="--", lw=0.8)
    ax.set_xlabel("Time (seconds)")
    ax.set_ylabel(ylabel)
    ax.set_xlim(0, xmax)
    ax.set_ylim(0, ymax)
    ax.set_title(title, fontsize=10)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)
    print("wrote", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--label", default="E1-CA-S1", help="e.g. E1-CA-S1 (used in titles/filenames)")
    ap.add_argument("--out-prefix", default=None, help="output prefix (default from --label)")
    ap.add_argument("--cpu-ymax", type=float, default=180.0)   # paper Fig.4 CPU axis
    ap.add_argument("--mem-ymax", type=float, default=700.0)   # paper Fig.4 memory axis
    ap.add_argument("--inject-end", type=float, default=7200.0)
    ap.add_argument("--xmax", type=float, default=9000.0)      # time axis (paper = 9000s)
    args = ap.parse_args()
    prefix = args.out_prefix or args.label

    t, dcpu, scpu, dmem, smem = load(args.csv)
    one_plot(t, dcpu, scpu, "CPU cores", args.cpu_ymax,
             f"{args.label}: CPU", f"{prefix}_cpu.png", args.inject_end, args.xmax)
    one_plot(t, dmem, smem, "Memory (GB)", args.mem_ymax,
             f"{args.label}: memory", f"{prefix}_mem.png", args.inject_end, args.xmax)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Paper-matched demand/supply plots: near-square box, paper tick spacing."""
import argparse, csv
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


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


def one_plot(t, demand, supply, ylabel, ymax, ystep, title, out, inject_end,
             xmax=9000, xstep=1800):
    fig, ax = plt.subplots(figsize=(5.6, 5.4))
    ax.plot(t, demand, color="#1f77b4", lw=1.6, label="demand (CA)")
    ax.plot(t, supply, color="#d62728", lw=1.6, label="supply (CA)")
    ax.axvline(inject_end, color="gray", ls="--", lw=0.8)
    ax.set_xlabel("Time (seconds)")
    ax.set_ylabel(ylabel)
    ax.set_xlim(0, xmax)
    ax.set_ylim(0, ymax)
    ax.set_xticks(np.arange(0, xmax + 1, xstep))
    ax.set_yticks(np.arange(0, ymax + 1, ystep))
    ax.set_title(title, fontsize=10)
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=8, loc="upper left")
    ax.set_box_aspect(0.95)          # near-square data box, like the paper
    fig.tight_layout()
    fig.savefig(out, dpi=120)
    plt.close(fig)
    print("wrote", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--label", default="E1-CA-S1")
    ap.add_argument("--out-prefix", default=None)
    ap.add_argument("--cpu-ymax", type=float, default=180.0)
    ap.add_argument("--mem-ymax", type=float, default=700.0)
    ap.add_argument("--inject-end", type=float, default=7200.0)
    ap.add_argument("--xmax", type=float, default=9000.0)
    args = ap.parse_args()
    prefix = args.out_prefix or args.label
    t, dcpu, scpu, dmem, smem = load(args.csv)
    one_plot(t, dcpu, scpu, "CPU cores", args.cpu_ymax, 20,
             "%s: CPU" % args.label, "%s_cpu.png" % prefix, args.inject_end, args.xmax)
    one_plot(t, dmem, smem, "Memory (GB)", args.mem_ymax, 100,
             "%s: memory" % args.label, "%s_mem.png" % prefix, args.inject_end, args.xmax)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
CA vs CA-NAP on the same axes: demand and supply over time, per scenario.

  colour = autoscaler  (CA blue, CA-NAP orange)
  style  = role        (supply solid, demand thin dashed)
  band   = CA min..max supply over its 3 runs (CA line = 3-run mean)

Axes follow the paper's Fig. 4/5 (CPU 0..180 cores, memory 0..700 GB).
Writes, for E1 and E2:
  <out>/<EXP>_S<n>_CA_vs_CANAP.png   one scenario, CPU | memory
  <out>/<EXP>_CA_vs_CANAP_grid.png   3 scenarios x (CPU, memory)
  <out>/sigma_summary.csv             SPEC sigma + cost, both autoscalers

  plot_compare.py --ca-root ued --nap-root ued/capnap_results --out ued/capnap_results/comparison
"""
import argparse
import csv
import os
import re

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

CA_C, NAP_C = "#257de0", "#f47230"          # validated pair (dataviz palette slots 1-2)
BAND_C = "#cce3fd"                           # blue ramp step 100: CA spread
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
EXP = {  # inject end, x max, title
    "E1": (7200, 9000, "E1 - Google-trace workload (2 h inject + 30 min observe)"),
    "E2": (3600, 5400, "E2 - TeaStore + HPA, JMeter 1000 users (1 h load + 30 min observe)"),
}
NODES = {1: "small: n1-standard-4", 2: "medium: n1-standard-8", 3: "large: n1-standard-16"}


def load(path):
    cols = {k: [] for k in ("t", "dc", "dm", "sc", "sm")}
    with open(path) as f:
        for r in csv.DictReader(f):
            cols["t"].append(float(r["t_s"]))
            cols["dc"].append(float(r["demand_cpu_m"]) / 1000)
            cols["dm"].append(float(r["demand_mem_mi"]) / 1024)
            cols["sc"].append(float(r["supply_cpu_m"]) / 1000)
            cols["sm"].append(float(r["supply_mem_mi"]) / 1024)
    return {k: np.array(v) for k, v in cols.items()}


def sigma_cost(path):
    with open(path) as f:
        for line in f:
            p = line.split()
            if len(p) == 8 and re.match(r"E\d-", p[0]):
                return float(p[6]), float(p[7])
    return None, None


def style(ax, xmax, ymax, ylabel):
    ax.set_xlim(0, xmax)
    ax.set_ylim(0, ymax)
    ax.set_ylabel(ylabel, color=TEXT2, fontsize=8)
    ax.tick_params(colors=TEXT2, labelsize=7, length=0)
    ax.grid(True, color=GRID, lw=0.6)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#bdbdbd")


def panel(ax, ca, band, nap, key_d, key_s, inject, xmax, ymax, ylabel):
    style(ax, xmax, ymax, ylabel)
    ax.axvline(inject, color="#9c9c9c", ls=":", lw=0.9)
    if band is not None:
        ax.fill_between(band[0], band[1], band[2], color=BAND_C, lw=0, label="supply CA (min-max, 3 runs)")
    ax.plot(ca["t"], ca[key_d], color=CA_C, lw=1.0, ls=(0, (3, 2)), label="demand CA")
    ax.plot(nap["t"], nap[key_d], color=NAP_C, lw=1.0, ls=(0, (3, 2)), label="demand CA-NAP")
    ax.plot(ca["t"], ca[key_s], color=CA_C, lw=2.0, label="supply CA (mean of 3 runs)")
    ax.plot(nap["t"], nap[key_s], color=NAP_C, lw=2.0, label="supply CA-NAP (1 run)")


def ca_band(runs, grid, key):
    if not runs:
        return None
    ys = np.vstack([np.interp(grid, r["t"], r[key]) for r in runs])
    return grid, ys.min(0), ys.max(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ca-root", required=True, help="dir holding e1_results/ e2_results/")
    ap.add_argument("--nap-root", required=True, help="capnap_results/")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cpu-ymax", type=float, default=180)
    ap.add_argument("--mem-ymax", type=float, default=700)
    ap.add_argument("--dpi", type=int, default=160)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "text.color": TEXT})
    rows = []
    for exp, (inject, xmax, etitle) in EXP.items():
        gfig, gax = plt.subplots(2, 3, figsize=(13, 6.6), sharex=True)
        for s in (1, 2, 3):
            cadir = f"{a.ca_root}/{exp.lower()}_results/S{s}"
            napdir = f"{a.nap_root}/{exp}/S{s}"
            ca = load(f"{cadir}/raw_csv/{exp}-CA-S{s}-AVG_timeseries.csv")
            runs = [load(f"{cadir}/raw_csv/{exp}-CA-S{s}-r{r}_timeseries.csv") for r in (1, 2, 3)
                    if os.path.exists(f"{cadir}/raw_csv/{exp}-CA-S{s}-r{r}_timeseries.csv")]
            nap = load(f"{napdir}/raw_csv/{exp}-NAP-S{s}-r1_timeseries.csv")
            grid = np.arange(0, xmax + 1, 15.0)
            # sigma/cost: CA = AVERAGE row of the 3 runs, CA-NAP = its single run
            ca_sig = ca_cost = None
            avgf = f"{cadir}/S{s}_metrics_AVERAGE.txt"
            if os.path.exists(avgf):
                for line in open(avgf):
                    p = line.split()
                    if len(p) >= 8 and p[0].startswith("AVERAGE"):
                        ca_sig, ca_cost = float(p[-2]), float(p[-1])
            nap_sig, nap_cost = sigma_cost(f"{napdir}/metrics/{exp}-NAP-S{s}-r1_metrics.txt")
            rows.append([exp, s, ca_sig, nap_sig, ca_cost, nap_cost])
            sub = f"S{s} - base pool {NODES[s]}"
            if ca_sig and nap_sig:
                sub += f"\n\u03c3  CA {ca_sig:.1f}  |  CA-NAP {nap_sig:.1f}"
            for row, (kd, ks, lab, ym) in enumerate((("dc", "sc", "CPU (cores)", a.cpu_ymax),
                                                     ("dm", "sm", "Memory (GB)", a.mem_ymax))):
                panel(gax[row][s - 1], ca, ca_band(runs, grid, ks), nap, kd, ks, inject, xmax, ym, lab)
            gax[0][s - 1].set_title(sub, fontsize=9, color=TEXT, loc="left")
            # single-scenario figure
            fig, axs = plt.subplots(1, 2, figsize=(11, 3.9))
            for ax, (kd, ks, lab, ym) in zip(axs, (("dc", "sc", "CPU (cores)", a.cpu_ymax),
                                                   ("dm", "sm", "Memory (GB)", a.mem_ymax))):
                panel(ax, ca, ca_band(runs, grid, ks), nap, kd, ks, inject, xmax, ym, lab)
                ax.set_xlabel("Time (s)", color=TEXT2, fontsize=8)
            axs[0].legend(fontsize=7, loc="upper left", frameon=False)
            fig.suptitle(f"{exp} {sub.replace(chr(10), '   ')}", fontsize=10, x=0.01, ha="left", color=TEXT)
            fig.text(0.01, 0.01, f"Dotted line: end of load ({inject} s). CA = mean of 3 runs, "
                     "band = min-max of those runs; CA-NAP = 1 run. Same platform (Grid'5000, nested KubeVirt).",
                     fontsize=7, color=TEXT2)
            fig.tight_layout(rect=(0, 0.04, 1, 0.94))
            fig.savefig(f"{a.out}/{exp}_S{s}_CA_vs_CANAP.png", dpi=a.dpi)
            plt.close(fig)
        for ax in gax[1]:
            ax.set_xlabel("Time (s)", color=TEXT2, fontsize=8)
        h, l = gax[0][0].get_legend_handles_labels()
        gfig.legend(h, l, loc="lower center", ncol=5, fontsize=8, frameon=False)
        gfig.suptitle(f"{etitle}: demand and supply, CA vs CA-NAP", fontsize=11, x=0.01, ha="left")
        gfig.text(0.01, 0.045, f"Dotted line: end of load. CA = mean of 3 runs (band = min-max); "
                  "CA-NAP = 1 run. sigma = SPEC aggregate deviation, lower is better (CA: 3-run average, CA-NAP: 1 run).",
                  fontsize=7.5, color=TEXT2)
        gfig.tight_layout(rect=(0, 0.07, 1, 0.97), h_pad=1.2)
        gfig.savefig(f"{a.out}/{exp}_CA_vs_CANAP_grid.png", dpi=a.dpi)
        plt.close(gfig)
    with open(f"{a.out}/sigma_summary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["experiment", "scenario", "sigma_CA_avg3", "sigma_CANAP", "cost_CA_avg3", "cost_CANAP"])
        w.writerows(rows)
    for r in rows:
        print(*r)


if __name__ == "__main__":
    main()

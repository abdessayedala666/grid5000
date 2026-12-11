#!/usr/bin/env python3
"""
Projector-readable CA vs CA-NAP grids for the landscape A0 poster.

Same data and encoding as plot_compare.py (CA blue = 3-run mean, band = min-max;
CA-NAP orange = 1 run; solid = supply, dashed = demand), but:
  * figure sized in poster CSS px (--w x --h), fonts in poster px, so that after
    the poster is scaled to a 1080p projector (x0.34) ticks stay >= ~19 screen px;
  * no in-figure legend / suptitle / footnote (the poster carries them in HTML);
  * time in minutes, few ticks, thick lines.

  plot_poster.py --ca-root . --nap-root capnap_results --out poster_proj
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from plot_compare import CA_C, NAP_C, BAND_C, load, ca_band, sigma_cost

TEXT, TEXT2, GRID = "#1b2333", "#3d4a5c", "#dde2e8"
PX = 0.75                       # 1 CSS px = 0.75 pt at 96 px/in
LABELS = {"en": {"cpu": "CPU (cores)", "mem": "RAM (GB)", "time": "time (min)"},
          "fr": {"cpu": "CPU (c\u0153urs)", "mem": "RAM (Go)", "time": "temps (min)"}}
EXP = {"E1": (7200, 9000, (50, 100, 150)), "E2": (3600, 5400, (30, 60, 90))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ca-root", required=True)
    ap.add_argument("--nap-root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--w", type=int, default=2094, help="figure width, poster px")
    ap.add_argument("--h", type=int, default=950, help="figure height, poster px")
    ap.add_argument("--font", type=int, default=58, help="tick/label size, poster px")
    ap.add_argument("--scale", type=float, default=2.0, help="PNG px per poster px")
    ap.add_argument("--lang", choices=("en", "fr"), default="en")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    fs = a.font * PX
    L = LABELS[a.lang]
    plt.rcParams.update({"font.family": "DejaVu Sans", "text.color": TEXT,
                         "axes.linewidth": 0, "font.size": fs})
    for exp, (inject, xmax, xt) in EXP.items():
        fig, ax = plt.subplots(2, 3, figsize=(a.w / 96, a.h / 96), sharex=True, sharey="row")
        for s in (1, 2, 3):
            cadir = f"{a.ca_root}/{exp.lower()}_results/S{s}"
            napdir = f"{a.nap_root}/{exp}/S{s}"
            ca = load(f"{cadir}/raw_csv/{exp}-CA-S{s}-AVG_timeseries.csv")
            runs = [load(p) for p in (f"{cadir}/raw_csv/{exp}-CA-S{s}-r{r}_timeseries.csv" for r in (1, 2, 3))
                    if os.path.exists(p)]
            nap = load(f"{napdir}/raw_csv/{exp}-NAP-S{s}-r1_timeseries.csv")
            grid = np.arange(0, xmax + 1, 15.0)
            ca_sig = None
            for line in open(f"{cadir}/S{s}_metrics_AVERAGE.txt"):
                p = line.split()
                if len(p) >= 8 and p[0].startswith("AVERAGE"):
                    ca_sig = float(p[-2])
            nap_sig, _ = sigma_cost(f"{napdir}/metrics/{exp}-NAP-S{s}-r1_metrics.txt")
            for row, (kd, ks, lab, ym, yt) in enumerate((
                    ("dc", "sc", L["cpu"], 180, (0, 60, 120, 180)),
                    ("dm", "sm", L["mem"], 700, (0, 300, 600)))):
                x = ax[row][s - 1]
                x.set_xlim(0, xmax / 60)
                x.set_ylim(0, ym)
                x.set_xticks(xt)
                x.set_yticks(yt)
                x.tick_params(colors=TEXT2, labelsize=fs, length=0, pad=10 * PX)
                x.grid(True, color=GRID, lw=2 * PX)
                x.axvline(inject / 60, color="#7a8494", ls=(0, (1.5, 1.5)), lw=3 * PX)
                b = ca_band(runs, grid, ks)
                if b is not None:
                    x.fill_between(b[0] / 60, b[1], b[2], color=BAND_C, lw=0)
                x.plot(ca["t"] / 60, ca[kd], color=CA_C, lw=4 * PX, ls=(0, (3, 1.6)))
                x.plot(nap["t"] / 60, nap[kd], color=NAP_C, lw=4 * PX, ls=(0, (3, 1.6)))
                x.plot(ca["t"] / 60, ca[ks], color=CA_C, lw=8 * PX)
                x.plot(nap["t"] / 60, nap[ks], color=NAP_C, lw=8 * PX)
                if s == 1:
                    x.set_ylabel(lab, color=TEXT, fontsize=fs, labelpad=14 * PX)
            ax[0][s - 1].set_title(f"S{s} · σ {ca_sig:.0f}→{nap_sig:.0f}", loc="left",
                                   fontsize=a.font * PX, fontweight="bold", color=TEXT, pad=18 * PX)
        ax[1][1].set_xlabel(L["time"], color=TEXT, fontsize=fs, labelpad=10 * PX)
        fig.tight_layout(pad=0.3, h_pad=1.0, w_pad=1.6)
        fig.savefig(f"{a.out}/{exp}_poster.png", dpi=96 * a.scale)
        plt.close(fig)
        print(f"{a.out}/{exp}_poster.png")


if __name__ == "__main__":
    main()

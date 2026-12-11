#!/usr/bin/env python3
"""
Compute the SPEC Cloud Group autoscaling metrics from a demand/supply time
series (the CSV produced by poll.py), following Table IV of the paper.

For a resource with demand d_t and supply s_t sampled at times t_i
(interval Dt_i = t_i - t_{i-1}, horizon T = sum of Dt_i):

  theta_U = 100/T * sum max(d-s,0)/d * Dt        under-provisioning accuracy
  theta_O = 100/T * sum max(s-d,0)/d * Dt        over-provisioning accuracy
  tau_U   = 100/T * sum [d>s] * Dt               under-provisioning timeshare
  tau_O   = 100/T * sum [s>d] * Dt               over-provisioning timeshare
  upsilon = 100/T * sum min(|sgn(ds)-sgn(dd)|,1)*Dt   elasticity instability
  theta   = (theta_U+theta_O)/2 ; tau = (tau_U+tau_O)/2
  sigma   = (theta^3 + tau^3 + upsilon^3)^(1/3)  deviation from optimal

Metrics are computed for CPU and memory separately then averaged, as in the
paper. Cost is a *model*: time-weighted average supply x GCP unit price.
Pure standard library.
"""
import argparse
import csv

# GCP unit prices quoted in the paper (Section IV-D5).
PRICE_CPU_HR = 0.0347721   # $ per vCPU-hour
PRICE_MEM_HR = 0.0046607   # $ per GB-hour


def sgn(x):
    return (x > 0) - (x < 0)


def metrics_for(series):
    """series: list of (t, d, s). Returns dict of the five base metrics."""
    T = 0.0
    thU = thO = tU = tO = ups = 0.0
    for i in range(1, len(series)):
        t, d, s = series[i]
        tp, dp, sp = series[i - 1]
        dt = t - tp
        if dt <= 0:
            continue
        T += dt
        if d > 0:
            thU += max(d - s, 0.0) / d * dt
            thO += max(s - d, 0.0) / d * dt
        tU += (1.0 if d > s else 0.0) * dt
        tO += (1.0 if s > d else 0.0) * dt
        ups += min(abs(sgn(s - sp) - sgn(d - dp)), 1) * dt
    if T == 0:
        return dict(thU=0, thO=0, tU=0, tO=0, ups=0)
    return dict(thU=100*thU/T, thO=100*thO/T, tU=100*tU/T, tO=100*tO/T, ups=100*ups/T)


def avg_supply(series):
    """Time-weighted average supply over the series (for the cost model)."""
    T = num = 0.0
    for i in range(1, len(series)):
        dt = series[i][0] - series[i - 1][0]
        if dt <= 0:
            continue
        T += dt
        num += series[i][2] * dt
    return num / T if T else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="/w/metrics/timeseries.csv")
    ap.add_argument("--label", default="E1-CA-1", help="row label for the output")
    args = ap.parse_args()

    cpu = []  # (t, d_cores, s_cores)
    mem = []  # (t, d_gb, s_gb)
    with open(args.csv) as f:
        for r in csv.DictReader(f):
            t = float(r["t_s"])
            cpu.append((t, float(r["demand_cpu_m"]) / 1000.0, float(r["supply_cpu_m"]) / 1000.0))
            mem.append((t, float(r["demand_mem_mi"]) / 1024.0, float(r["supply_mem_mi"]) / 1024.0))

    mc, mm = metrics_for(cpu), metrics_for(mem)

    def avg(k):
        return (mc[k] + mm[k]) / 2.0

    thU, thO = avg("thU"), avg("thO")
    tU, tO = avg("tU"), avg("tO")
    ups = avg("ups")
    theta = (thU + thO) / 2.0
    tau = (tU + tO) / 2.0
    sigma = (theta**3 + tau**3 + ups**3) ** (1.0 / 3.0)

    cost = avg_supply(cpu) * PRICE_CPU_HR + avg_supply(mem) * PRICE_MEM_HR

    print("\nSPEC autoscaling metrics (averaged over CPU and memory):")
    print(f"  {'Scenario':<12} {'thetaU':>8} {'thetaO':>8} {'tauU':>8} "
          f"{'tauO':>8} {'upsilon':>8} {'sigma':>8} {'Cost$/h':>8}")
    print(f"  {args.label:<12} {thU:8.2f} {thO:8.2f} {tU:8.2f} "
          f"{tO:8.2f} {ups:8.2f} {sigma:8.2f} {cost:8.2f}")
    print("\n(Lower is better for all metrics. Cost is a model: avg supply x GCP unit price.)")


if __name__ == "__main__":
    main()

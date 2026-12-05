"""What NASIM would do on the UQU roof in Makkah: control/sim.py in Makkah climate mode.
SIMULATION ONLY [SIM]: the twin's pump and spray values are [LIT-PLACEHOLDER] until the bucket
test; the detector is the frozen C code (export/c/generated/nasim_model_nowind.c).

Runs Dec, Mar and Jul (16 days each, the existing randomized arms 0/30/50/70/100 %), writes
out/control/makkah/<month>/ (logger day files + ctrl_events.csv), then per month:
  detection   an injected spike is detected when a NASIM alarm starts within MATCH_MIN after it
              (lull start, or the shade cloth coming off); an alarm that matches no spike and
              does not fall inside REHEAT_MIN after a sprayed event is a false alarm
  cooling     control/analyze.per_event: drop vs the arm-0 events (effect_C), gamma-based gain
              (-0.40 %/degC, bounds -0.30/-0.50), pump energy, net = gain - pump
and a yearly extrapolation weighted by the spike-prone-hours table. See docs/TWIN_MAKKAH.md.

    python -m control.makkah     -> out/control/makkah/{table.md, <month>/...} + docs figure
"""
import pathlib

import numpy as np
import pandas as pd

import config
from analysis import ingest
from control import analyze, sim

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out/control/makkah"
FIG = ROOT / "docs/twin_makkah/fig1_makkah_months.png"
MONTHS = {"Dec": "2026-12-01", "Mar": "2027-03-01", "Jul": "2027-07-01"}
MATCH_MIN = 30      # [ASSUMPTION] lull / heat-up 20 min + 10 min grace
REHEAT_MIN = 16     # [ASSUMPTION] lockout 15 min + 1: re-heat after our own spray is not a FA
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def run_months(n_days=16, out=OUT):
    """{month: (Result, folder)} for the three months, same seeds as the generic run."""
    res = {}
    for name, start in MONTHS.items():
        r = sim.run(sim.Scenario(n_days=n_days, makkah=True, start=start))
        res[name] = (r, r.write(pathlib.Path(out) / name))
    return res


def detection(rows, truth, events):
    """Alarm onsets vs injected spikes. rows: sim rows (local date/time, alarm); truth: sim
    truth; events: ctrl_events (UTC). Returns per-spike detected flags and the false alarms."""
    t = pd.to_datetime(rows["date"] + " " + rows["time"]).dt.tz_localize(config.TZ)
    a = rows["alarm"].astype(int).to_numpy()
    onsets = t[(a == 1) & (np.r_[0, a[:-1]] == 0)].reset_index(drop=True)
    spikes = pd.to_datetime(truth["t_local"]).dt.tz_convert(config.TZ)
    win = pd.Timedelta(minutes=MATCH_MIN)
    hit = np.array([((onsets >= s) & (onsets <= s + win)).any() for s in spikes], dtype=bool)
    in_spike = np.array([((o >= spikes) & (o <= spikes + win)).any() for o in onsets], dtype=bool)
    ev = events[events["event_id"] != ""]
    t0 = pd.to_datetime(ev["date"] + " " + ev["time"], utc=True).dt.tz_convert(config.TZ)
    sprayed = t0[ev["duty_pct"].astype(int).to_numpy() > 0]
    reheat = np.array([((o > sprayed) & (o <= sprayed + pd.Timedelta(minutes=REHEAT_MIN))).any()
                       for o in onsets], dtype=bool)
    fa = onsets[~in_spike & ~reheat]
    fa_events = int(sum(((x >= spikes) & (x <= spikes + win)).sum() == 0 for x in t0))
    return hit, fa, fa_events, int(reheat.sum())


def month_summary(r, folder):
    """One dict of [SIM] metrics for one simulated month."""
    n = r.scenario.n_days
    nat = r.truth["kind"].str.startswith("natural").to_numpy()
    hit, fa, fa_events, reheat = detection(r.rows, r.truth, r.events)
    ev = analyze.per_event(ingest.read_logger(folder), analyze.read_events(folder))
    sp = ev[ev["usable"] & (ev["duty_pct"] > 0) & ev["net_J"].notna()]
    wh = 1 / 3600
    return dict(
        days=n, natural=int(nat.sum()), controlled=int((~nat).sum()),
        natural_per_day=nat.sum() / n, controlled_per_day=(~nat).sum() / n,
        natural_hit=int(hit[nat].sum()), controlled_hit=int(hit[~nat].sum()),
        recall_natural=hit[nat].mean() if nat.any() else np.nan,
        fa_per_day=len(fa) / n, fa_events_per_day=fa_events / n, reheat_per_day=reheat / n,
        events=int((ev["event_id"] > 0).sum()), sprayed=len(sp),
        effect_C=sp["effect_C"].mean(),
        net_Wh=sp["net_J"].mean() * wh,
        net_lo_Wh=(sp["gain_lo_J"] - sp["pump_J"]).mean() * wh,
        net_hi_Wh=(sp["gain_hi_J"] - sp["pump_J"]).mean() * wh,
        gain_Wh=sp["gain_J"].mean() * wh, pump_Wh=sp["pump_J"].mean() * wh,
        effect_by_arm=ev[ev["usable"]].groupby("duty_pct")["effect_C"].mean().to_dict(),
        water_C=sim.water_c(r.scenario, r.scenario.start))


def nearest_simulated(month_idx, simulated):
    """The simulated month whose midday air temperature is closest ([ASSUMPTION])."""
    ta = config.MAKKAH_TA_MIDDAY_C
    return min(simulated, key=lambda s: abs(ta[month_idx] - ta[MONTH_NAMES.index(s)]))


def yearly(summ):
    """Year = sum over the 12 months; each month takes its spike count from the spike-prone
    hours (x MAKKAH_LULLS_PER_SPIKE_H) and its rates from the nearest simulated month.
    Every detected spike is sprayed (operation, not the randomized experiment). Natural recall
    of a month with no lulls (Jul) = the pooled natural recall."""
    pooled = (sum(s["natural_hit"] for s in summ.values())
              / max(sum(s["natural"] for s in summ.values()), 1))
    y = dict(spikes=0.0, detected=0.0, fa=0.0, fa_sprays=0.0, net=0.0, net_lo=0.0, net_hi=0.0,
             pump=0.0)
    for m in range(12):
        s = summ[nearest_simulated(m, list(summ))]
        days = pd.Timestamp(2027, m + 1, 1).days_in_month
        spikes = config.MAKKAH_SPIKE_PRONE_H[m] * config.MAKKAH_LULLS_PER_SPIKE_H
        rec = s["recall_natural"] if np.isfinite(s["recall_natural"]) else pooled
        sprays = spikes * rec + days * s["fa_events_per_day"]
        y["spikes"] += spikes
        y["detected"] += spikes * rec
        y["fa"] += days * s["fa_per_day"]
        y["fa_sprays"] += days * s["fa_events_per_day"]
        y["net"] += sprays * s["net_Wh"]
        y["net_lo"] += sprays * min(s["net_lo_Wh"], s["net_hi_Wh"])
        y["net_hi"] += sprays * max(s["net_lo_Wh"], s["net_hi_Wh"])
        y["pump"] += sprays * s["pump_Wh"]
    return y


def table(summ, y):
    f = lambda x, d=2: "n/a" if not np.isfinite(x) else f"{x:.{d}f}"
    lines = ["| [SIM] | Dec | Mar | Jul |", "|---|---|---|---|"]
    def row(name, fn):
        lines.append(f"| {name} | " + " | ".join(fn(summ[m]) for m in summ) + " |")
    row("injected spikes/day: wind lulls", lambda s: f(s["natural_per_day"]))
    row("injected spikes/day: shade-cloth tests", lambda s: f(s["controlled_per_day"]))
    row("detected: wind lulls", lambda s: f"{s['natural_hit']}/{s['natural']}")
    row("detected: shade-cloth tests", lambda s: f"{s['controlled_hit']}/{s['controlled']}")
    row("false alarms/day (alarms)", lambda s: f(s["fa_per_day"]))
    row("false-alarm events/day (started the controller)", lambda s: f(s["fa_events_per_day"]))
    row("re-heat alarms/day after own spray (not counted as FA; lockout blanks them)",
        lambda s: f(s["reheat_per_day"]))
    row("events started / sprayed and usable", lambda s: f"{s['events']} / {s['sprayed']}")
    row("tank water, degC (= midday air)", lambda s: f(s["water_C"], 1))
    row("temperature drop per sprayed event vs arm 0, degC", lambda s: f(s["effect_C"]))
    row("gain per sprayed event, Wh (gamma -0.40)", lambda s: f(s["gain_Wh"], 3))
    row("pump energy per sprayed event, Wh [LIT-PLACEHOLDER pump]", lambda s: f(s["pump_Wh"], 3))
    row("net energy per sprayed event, Wh (gamma -0.40)", lambda s: f(s["net_Wh"], 3))
    row("net, Wh, gamma -0.30 / -0.50",
        lambda s: f"{f(min(s['net_lo_Wh'], s['net_hi_Wh']), 3)} / "
                  f"{f(max(s['net_lo_Wh'], s['net_hi_Wh']), 3)}")
    yr = [f"| **Year [SIM], weighted by spike-prone hours** | | | |",
          f"| wind-lull spikes / detected | {y['spikes']:.0f} / {y['detected']:.0f} | | |",
          f"| false alarms / false-alarm sprays | {y['fa']:.0f} / {y['fa_sprays']:.0f} | | |",
          f"| pump energy, Wh | {y['pump']:.1f} | | |",
          f"| net energy, Wh (gamma -0.40; -0.30 .. -0.50) | {y['net']:.1f} "
          f"({y['net_lo']:.1f} .. {y['net_hi']:.1f}) | | |"]
    return "\n".join(lines + yr) + "\n"


def figure(summ, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    surface, ink, ink2, grid, idle = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df", "#c3c2b7"
    col = {"Dec": "#2a78d6", "Mar": "#eb6834", "Jul": "#1baf7a"}
    fig, ax = plt.subplots(1, 3, figsize=(13, 4), facecolor=surface)
    for a in ax:
        a.set_facecolor(surface)
        a.grid(axis="y", color=grid, lw=0.8)
        a.set_axisbelow(True)
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
        a.tick_params(colors=ink2)
    h = config.MAKKAH_SPIKE_PRONE_H
    ax[0].bar(MONTH_NAMES, h, color=[col.get(m, idle) for m in MONTH_NAMES], width=0.7,
              edgecolor=surface, linewidth=2)
    for i, v in enumerate(h):
        ax[0].text(i, v + 0.4, str(v), ha="center", fontsize=8, color=ink2)
    ax[0].set_title("Spike-prone hours per month (PVGIS)\n= yearly weights; coloured = simulated",
                    fontsize=10, color=ink, loc="left")
    for m, s in summ.items():
        arms = sorted(k for k in s["effect_by_arm"] if k > 0)
        ys = [s["effect_by_arm"][k] for k in arms]
        ax[1].plot(arms, ys, "-o", color=col[m], lw=2, ms=6, label=m)
        ax[1].annotate(m, (arms[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                       color=ink2, fontsize=9, va="center")
    ax[1].set_xlabel("pump duty, %", color=ink2)
    ax[1].set_ylabel("drop vs arm 0, degC", color=ink2)
    ax[1].set_title("[SIM] temperature drop per arm", fontsize=10, color=ink, loc="left")
    ax[1].legend(frameon=False, fontsize=9)
    for i, (m, s) in enumerate(summ.items()):
        lo, hi = sorted((s["net_lo_Wh"], s["net_hi_Wh"]))
        ax[2].bar(i, s["net_Wh"], color=col[m], width=0.5)
        ax[2].errorbar(i, s["net_Wh"], yerr=[[s["net_Wh"] - lo], [hi - s["net_Wh"]]],
                       color=ink, capsize=4, lw=1)
        ax[2].text(i, hi, f"{s['net_Wh']:.2f}", ha="center", va="bottom", fontsize=9, color=ink2)
    ax[2].axhline(0, color=ink2, lw=0.8)
    ax[2].set_xticks(range(len(summ)), list(summ))
    ax[2].set_ylabel("Wh per sprayed event", color=ink2)
    ax[2].set_title("[SIM] net energy per sprayed event\ngamma -0.40, bars -0.30..-0.50\n"
                    "pump = [PLACEHOLDER]", fontsize=10, color=ink, loc="left")
    fig.text(0.01, 0.01, "SIMULATION (control/sim.py, Makkah mode) - not a measurement",
             color=ink2, fontsize=8)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, dpi=130, facecolor=surface)
    plt.close(fig)


def main():
    res = run_months()
    summ = {m: month_summary(r, folder) for m, (r, folder) in res.items()}
    y = yearly(summ)
    text = table(summ, y)
    (OUT / "table.md").write_text(text)
    FIG.parent.mkdir(parents=True, exist_ok=True)
    figure(summ, FIG)
    print(text)
    print("# [SIM] month -> simulated month used for the year: " + ", ".join(
        f"{MONTH_NAMES[m]}->{nearest_simulated(m, list(summ))}" for m in range(12)))
    print(f"# [SIM] files: {OUT}")


if __name__ == "__main__":
    main()

"""pvlib baseline: what a standard, published PV model expects from our module.

    python -m twin.pvlib_baseline --data <copy of the SD card> --real    real rig files
    python -m twin.pvlib_baseline --demo                                 SYNTHETIC files, today
    python -m twin.pvlib_baseline --models                               pvlib against the twin

Purpose. For every logged row the baseline gives the module temperature and the maximum
power that pvlib (Sandia's open-source PV library) expects from the measured in-plane
irradiance, ambient temperature and wind. It is a second, independent opinion next to the
twin (twin/electrical.py, twin/thermal.py):

  * sanity check of Campaign 1 data: a measured temperature or power far from BOTH models
    points at the rig (sensor, wiring, soiling, a full battery), not at the weather;
  * spray gain: the temperature drop of a spray burst is "measured" minus "what an
    uncooled module would do", and the baseline is that uncooled module.

Everything here calls pvlib functions; nothing is taken from twin/electrical.py or
twin/thermal.py, so an error in the twin cannot hide in the baseline.

  temperature   pvlib.temperature.faiman (steady state, u0 25 / u1 6.84 = pvlib's default,
                [LIT]), then pvlib.temperature.prilliman for the thermal lag (moving
                average over 20 min, weights from wind and the module's mass per area).
                A second steady-state opinion: pvlib.temperature.sapm_module, Sandia
                "open rack, glass/polymer" [LIT]. The distance between the two is a first
                idea of how far published models disagree on a module they were not
                fitted to.
  power         (a) De Soto single-diode model: pvlib.ivtools.sdm.fit_desoto on the seller
                listing, pvlib.pvsystem.calcparams_desoto + max_power_point;
                (b) PVWatts: P = P_stc * G/1000 * (1 + gamma (T_cell - 25)), the simplest
                industry formula. (b) has no low-light or series-resistance behaviour, so
                (a) - (b) shows how much those matter.
  cell          cell = back sheet + 3 degC * G/1000 (pvlib.temperature.sapm_cell_from_module,
                King et al. 2004), as in config.CELL_MINUS_BACK_C.

What is NOT a datasheet value (the listing gives only Pmax, Vmp, Imp, Voc, Isc, size, mass):
  [ASSUMPTION] 36 cells in series; alpha_sc +0.05 %/degC (typical c-Si);
  [ASSUMPTION] gamma = config.GAMMA_LIT (-0.40 %/degC, literature, never measured). The
               listing has no temperature coefficient, and fit_desoto needs the one of V_oc:
               beta_voc is CHOSEN so that the fitted model's P_mp coefficient equals gamma.
  [ASSUMPTION] measured in-plane irradiance is used as effective irradiance: no spectral or
               angle-of-incidence correction (the PYR20 is a silicon sensor in the module's
               plane, which removes most of both; what is left is inside its 5 % accuracy);
  [ASSUMPTION] wind: config.CUSUM_WIND_CONST when the files have none. Faiman wants wind at
               module height, SAPM at 10 m; the same number is given to both.
Logged power is the PWM charge controller's operating point, NOT P_mp (docs/STATUS.md
section 2): "measured / expected" below 1 is normal and is a diagnostic, never a gain.
"""
import argparse
import pathlib
import warnings

import numpy as np
import pandas as pd
import pvlib

import config
from data.schema import BACK_SENSORS

NOTICE = ("MODEL BASELINE (pvlib) - seller-listing values and literature coefficients, not "
          "measurements of our module. Logged power is not P_mp.")
LISTING = {"p_max": 100.0, "v_mp": 18.0, "i_mp": 5.55, "v_oc": 21.5, "i_sc": 5.88,
           "area_m2": 1.200 * 0.540, "mass_kg": 4.0}            # seller listing, not a datasheet
CELLS_IN_SERIES = 36            # [ASSUMPTION] 12 V class module; read the label
ALPHA_SC_REL = 0.0005           # [ASSUMPTION] 1/degC, typical crystalline silicon
U0, U1 = 25.0, 6.84             # [LIT] Faiman 2008, pvlib default
SAPM_RACK = "open_rack_glass_polymer"                           # [LIT] King et al. 2004
UNIT_MASS = LISTING["mass_kg"] / LISTING["area_m2"]             # kg/m2, from the listing
MIN_G = 50.0                    # W/m2: rows below are not scored
MIN_POWER_W = 1.0


# --- the module -------------------------------------------------------------------------------

_START = {"IL_0": 5.88, "Io_0": 4e-10, "Rs_0": 0.13, "Rsh_0": 500.0, "a_0": 0.92}
_BETA_START = -0.0038           # 1/degC: where the walk in fit_module() starts


def _fit(beta_voc_rel, guess=None):
    """pvlib's De Soto fit of the listing for one beta_voc; None when its solver fails
    (it is sensitive to the starting point)."""
    try:
        m = pvlib.ivtools.sdm.fit_desoto(
            v_mp=LISTING["v_mp"], i_mp=LISTING["i_mp"], v_oc=LISTING["v_oc"],
            i_sc=LISTING["i_sc"], alpha_sc=ALPHA_SC_REL * LISTING["i_sc"],
            beta_voc=beta_voc_rel * LISTING["v_oc"], cells_in_series=CELLS_IN_SERIES,
            init_guess=guess or _START)[0]
    except RuntimeError:
        return None
    return m if min(m["R_s"], m["R_sh_ref"], m["I_o_ref"]) > 0 else None


def _as_guess(m):
    return {"IL_0": m["I_L_ref"], "Io_0": m["I_o_ref"], "Rs_0": m["R_s"],
            "Rsh_0": m["R_sh_ref"], "a_0": m["a_ref"]}


def pmp_desoto(module, g, t_cell):
    """Maximum power (W) of the fitted single-diode model. Arrays broadcast."""
    g, t = np.broadcast_arrays(np.asarray(g, float), np.asarray(t_cell, float))
    out = np.zeros(g.shape)
    lit = np.isfinite(g) & np.isfinite(t) & (g >= 1.0)
    if lit.any():
        sd = pvlib.pvsystem.calcparams_desoto(
            g[lit], t[lit], alpha_sc=module["alpha_sc"], a_ref=module["a_ref"],
            I_L_ref=module["I_L_ref"], I_o_ref=module["I_o_ref"], R_sh_ref=module["R_sh_ref"],
            R_s=module["R_s"], EgRef=module["EgRef"], dEgdT=module["dEgdT"])
        out[lit] = np.asarray(pvlib.pvsystem.max_power_point(*sd, method="newton")["p_mp"])
    out[~np.isfinite(g) | ~np.isfinite(t)] = np.nan
    return out


def gamma_of(module, g=1000.0, t_lo=25.0, t_hi=65.0):
    """P_mp temperature coefficient of a fitted module, 1/degC (same definition as
    twin.electrical.gamma_pmp: straight line through P_mp(T), divided by its 25 degC value)."""
    t = np.linspace(t_lo, t_hi, 9)
    slope, at25 = np.polyfit(t - 25.0, pmp_desoto(module, g, t), 1)
    return float(slope / at25)


def fit_module(gamma=None, step=2e-5):
    """De Soto parameters fitted by pvlib to the seller listing, with beta_voc chosen so
    that the model's P_mp coefficient equals `gamma` (default config.GAMMA_LIT).
    beta_voc is walked in small steps from _BETA_START, each fit starting from the one
    before, until gamma is crossed; then interpolated."""
    gamma = config.GAMMA_LIT if gamma is None else gamma
    m = _fit(_BETA_START)
    if m is None:
        raise RuntimeError("pvlib fit_desoto failed on the seller listing")
    beta, g = _BETA_START, gamma_of(m)
    direction = -1.0 if gamma < g else 1.0        # a more negative beta gives a more negative gamma
    for _ in range(200):
        nxt = _fit(beta + direction * step, _as_guess(m))
        if nxt is None:
            raise RuntimeError(f"no De Soto fit of the listing reaches gamma {gamma:g} 1/degC "
                               f"(stopped at {g:.5f})")
        b2, g2 = beta + direction * step, gamma_of(nxt)
        if (g2 - gamma) * (g - gamma) <= 0:
            beta = beta + (b2 - beta) * (gamma - g) / (g2 - g)
            m = _fit(beta, _as_guess(nxt)) or nxt
            break
        beta, g, m = b2, g2, nxt
    else:
        raise RuntimeError(f"gamma {gamma:g} 1/degC is out of reach of the De Soto fit")
    m = dict(m)
    vt = CELLS_IN_SERIES * 1.380649e-23 * 298.15 / 1.602176634e-19
    m.update(beta_voc_rel=float(beta), gamma=gamma_of(m), ideality=float(m["a_ref"] / vt),
             p_stc=float(pmp_desoto(m, 1000.0, 25.0)))
    return m


def pmp_pvwatts(g, t_cell, gamma=None, p_stc=None):
    """PVWatts DC power, W."""
    gamma = config.GAMMA_LIT if gamma is None else gamma
    p_stc = LISTING["v_mp"] * LISTING["i_mp"] if p_stc is None else p_stc
    return np.asarray(pvlib.pvsystem.pvwatts_dc(np.asarray(g, float), np.asarray(t_cell, float),
                                                p_stc, gamma))


# --- temperature ------------------------------------------------------------------------------

def t_steady(g, ta, wind):
    """Steady-state back-sheet temperature: (Faiman, SAPM open rack)."""
    g, ta, wind = (np.asarray(x, float) for x in (g, ta, wind))
    k = pvlib.temperature.TEMPERATURE_MODEL_PARAMETERS["sapm"][SAPM_RACK]
    return (np.asarray(pvlib.temperature.faiman(g, ta, wind, u0=U0, u1=U1)),
            np.asarray(pvlib.temperature.sapm_module(g, ta, wind, k["a"], k["b"])))


def cell_from_back(t_back, g):
    k = pvlib.temperature.TEMPERATURE_MODEL_PARAMETERS["sapm"][SAPM_RACK]
    return np.asarray(pvlib.temperature.sapm_cell_from_module(
        np.asarray(t_back, float), np.asarray(g, float), k["deltaT"]))


def with_lag(times, t_ss, wind, step_s=None):
    """pvlib's transient model (Prilliman et al. 2020) on one unbroken stretch of rows.
    `times`: DatetimeIndex. Rows are put on a regular grid first (the model needs one);
    stretches shorter than its 20-min window come back unchanged."""
    times = pd.DatetimeIndex(times)
    if len(times) < 3:
        return np.asarray(t_ss, float)
    x = np.asarray((times - times[0]).total_seconds(), float)
    step = float(step_s or max(round(float(np.median(np.diff(x)))), 1))
    grid = pd.date_range(times[0], times[-1], freq=pd.to_timedelta(step, unit="s"))
    xg = np.asarray((grid - times[0]).total_seconds(), float)
    ss = pd.Series(np.interp(xg, x, t_ss), index=grid)
    w = pd.Series(np.interp(xg, x, wind), index=grid)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sm = pvlib.temperature.prilliman(ss, w, unit_mass=UNIT_MASS)
    return np.interp(x, xg, sm.to_numpy())


# --- replay of logger files -------------------------------------------------------------------

def replay(frame, module=None, with_twin=True):
    """One row per usable logger row: measured values, the pvlib baseline and (optionally)
    the twin. Returns (table, whether the files held wind)."""
    from twin import fit, params
    p = params.load(None, None)
    module = module or fit_module()
    arr = fit.thermal_arrays(frame, p, max_days=None)
    f, g, ta = arr["frame"], arr["g"], arr["ta"]
    wind = (arr["wind"] if arr["has_wind"]
            else np.full(len(g), config.CUSUM_WIND_CONST))
    faiman_ss, sapm_ss = t_steady(g, ta, wind)
    t_pvlib = np.empty(len(g))
    starts = np.flatnonzero(arr["first"])
    for a, b in zip(starts, np.r_[starts[1:], len(g)]):
        t_pvlib[a:b] = with_lag(f["t_utc"].iloc[a:b], faiman_ss[a:b], wind[a:b])
    out = pd.DataFrame({
        "t_local": f["t_local"].to_numpy(), "date": f["date"].to_numpy(), "g": g,
        "t_ambient": ta, "wind_used": wind,
        "t_meas": arr["t_meas"], "t_pvlib": t_pvlib, "t_pvlib_steady": faiman_ss,
        "t_sapm_steady": sapm_ss,
        "p_meas": f["power"].to_numpy(float) if "power" in f else np.nan,
        "p_pvlib": pmp_desoto(module, g, cell_from_back(t_pvlib, g)),
        "p_pvwatts": pmp_pvwatts(g, cell_from_back(t_pvlib, g)),
        "p_pvlib_tmeas": pmp_desoto(module, g, cell_from_back(arr["t_meas"], g))})
    if with_twin:
        from twin import electrical
        t_twin = fit.replay_temperature(p, arr)
        out["t_twin"] = t_twin
        out["p_twin"] = electrical.module_mpp(p, g, t_twin + p.cell_minus_back_c * g / 1000)[0]
    out["load_mode"] = (f["load_mode"].fillna("none").to_numpy() if "load_mode" in f
                        else "none")
    out["scored"] = (g >= MIN_G) & np.isfinite(arr["t_meas"])
    out["scored_p"] = out["scored"] & (out["p_meas"] >= MIN_POWER_W)
    out["p_ratio"] = np.where(out["scored_p"], out["p_meas"] / out["p_pvlib_tmeas"], np.nan)
    return out, arr["has_wind"]


def summarise(table):
    from twin.validate import errors
    s, sp = table[table["scored"]], table[table["scored_p"]]
    out = {"t_pvlib": errors(s["t_pvlib"], s["t_meas"]),
           "t_sapm_steady": errors(s["t_sapm_steady"], s["t_meas"]),
           "p_rows": int(len(sp))}
    if "t_twin" in table:
        out["t_twin"] = errors(s["t_twin"], s["t_meas"])
        out["pvlib_minus_twin_t"] = errors(s["t_pvlib"], s["t_twin"])
        out["pvlib_minus_twin_p"] = errors(s["p_pvlib"], s["p_twin"])
    if len(sp):
        out["p_ratio_median"] = float(sp["p_ratio"].median())
        out["p_ratio_p10_p90"] = [float(sp["p_ratio"].quantile(q)) for q in (0.1, 0.9)]
        out["energy_meas_over_expected"] = float(sp["p_meas"].sum() / sp["p_pvlib_tmeas"].sum())
    rows = []
    for date, d in table.groupby("date"):
        ds, dp = d[d["scored"]], d[d["scored_p"]]
        e = errors(ds["t_pvlib"], ds["t_meas"])
        rows.append({"date": date, "rows": len(ds), "T_bias_C": e.get("bias"),
                     "T_rmse_C": e.get("rmse"), "T_p95_C": e.get("p95_abs"),
                     "P_rows": len(dp),
                     "P_ratio_median": float(dp["p_ratio"].median()) if len(dp) else np.nan})
    return out, pd.DataFrame(rows)


def report(stats, days, module, source, has_wind, title):
    from twin.validate import _fmt
    lines = [
        f"# {title}", "", f"> {NOTICE}", "",
        f"- Data: {source}",
        f"- pvlib {pvlib.__version__}. Module: De Soto fit to the seller listing, "
        f"P_stc {module['p_stc']:.1f} W, gamma {100 * module['gamma']:+.2f} %/degC [ASSUMPTION], "
        f"beta_voc {100 * module['beta_voc_rel']:+.3f} %/degC (chosen to give that gamma), "
        f"{CELLS_IN_SERIES} cells [ASSUMPTION]",
        f"- Temperature: Faiman u0 {U0:g} / u1 {U1:g} [LIT] + Prilliman lag, "
        f"unit mass {UNIT_MASS:.1f} kg/m2 (listing)",
        "- Wind: " + ("measured (wind column of the files)" if has_wind else
                      f"not in the files; {config.CUSUM_WIND_CONST:g} m/s used throughout "
                      "[ASSUMPTION], so no model here can follow wind lulls"),
        f"- Days: {len(days)}; rows below {MIN_G:g} W/m2 are not scored", "",
        "| Module temperature (mean of T1..T5) | Model minus measured |", "|---|---|",
        f"| pvlib: Faiman + lag | {_fmt(stats['t_pvlib'], 'degC')} |",
        f"| pvlib: SAPM open rack, steady state | {_fmt(stats['t_sapm_steady'], 'degC')} |"]
    if "t_twin" in stats:
        lines += [f"| twin (twin/thermal.py) | {_fmt(stats['t_twin'], 'degC')} |", "",
                  "pvlib minus twin, same rows: temperature "
                  f"{_fmt(stats['pvlib_minus_twin_t'], 'degC')}; P_mp "
                  f"{_fmt(stats['pvlib_minus_twin_p'], 'W')}."]
    if stats.get("p_rows"):
        lo, hi = stats["p_ratio_p10_p90"]
        lines += ["", f"Logged power / expected P_mp at the measured temperature "
                      f"({stats['p_rows']} rows): median {stats['p_ratio_median']:.3f}, "
                      f"10-90 % {lo:.3f}-{hi:.3f}; energy ratio "
                      f"{stats['energy_meas_over_expected']:.3f}. With the charge controller "
                      "this ratio is below 1 by design (the load does not hold the maximum "
                      "power point); watch it for CHANGES from day to day, not for its value."]
    lines += ["", "## Per day", "",
              "| Date | Rows | T bias, degC | T RMSE, degC | T 95 %, degC | Power rows | "
              "P ratio, median |", "|---|---|---|---|---|---|---|"]

    def num(x, fmt="+.2f"):
        return "-" if x is None or not np.isfinite(x) else format(x, fmt)
    for _, r in days.iterrows():
        lines.append(f"| {r['date']} | {r['rows']} | {num(r['T_bias_C'])} | {num(r['T_rmse_C'])} | "
                     f"{num(r['T_p95_C'])} | {r['P_rows']} | {num(r['P_ratio_median'], '.3f')} |")
    return "\n".join(lines) + "\n"


def figure(table, path, title):
    """The day with the median temperature RMSE: measured, pvlib, twin."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    s = table[table["scored"]]
    rmse = s.groupby("date").apply(
        lambda d: float(np.sqrt(np.mean((d["t_pvlib"] - d["t_meas"]) ** 2))), include_groups=False)
    day = rmse.sort_values().index[len(rmse) // 2]
    d = table[table["date"] == day]
    fig, ax = plt.subplots(2, 1, figsize=(9, 5.5), sharex=True)
    ax[0].plot(d["t_local"], d["t_meas"], color="#2a78d6", lw=1.2, label="measured (mean of T1..T5)")
    ax[0].plot(d["t_local"], d["t_pvlib"], color="#eb6834", lw=1.2, label="pvlib (Faiman + lag)")
    ax[0].plot(d["t_local"], d["t_sapm_steady"], color="#999999", lw=0.8,
               label="pvlib (SAPM, steady state)")
    if "t_twin" in d:
        ax[0].plot(d["t_local"], d["t_twin"], color="#1baf7a", lw=1.0, ls="--", label="twin")
    ax[0].set_ylabel("module temperature, degC")
    ax[1].plot(d["t_local"], d["p_meas"], color="#2a78d6", lw=1.2, label="logged power (not P_mp)")
    ax[1].plot(d["t_local"], d["p_pvlib"], color="#eb6834", lw=1.2, label="pvlib P_mp (De Soto)")
    ax[1].plot(d["t_local"], d["p_pvwatts"], color="#999999", lw=0.8, label="pvlib PVWatts")
    if "p_twin" in d:
        ax[1].plot(d["t_local"], d["p_twin"], color="#1baf7a", lw=1.0, ls="--", label="twin P_mp")
    ax[1].set_ylabel("power, W")
    ax[0].set_title(f"{title} - {day}", fontsize=10)
    for a in ax:
        a.legend(frameon=False, loc="upper left", fontsize=8)
        a.grid(alpha=0.3)
        a.spines[["top", "right"]].set_visible(False)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def run(frame, out, source, title="pvlib baseline", module=None, log=print):
    """Baseline on an ingested frame; writes report.md, per_day.csv, rows.csv and a figure."""
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    module = module or fit_module()
    table, has_wind = replay(frame, module)
    stats, days = summarise(table)
    (out / "report.md").write_text(report(stats, days, module, source, has_wind, title),
                                   encoding="utf-8")
    days.to_csv(out / "per_day.csv", index=False)
    table.to_csv(out / "rows.csv", index=False)
    figure(table, out / "example_day.png", title)
    from twin.validate import _fmt
    log(f"{title}: T pvlib - measured {_fmt(stats['t_pvlib'], 'degC')}")
    if stats.get("p_rows"):
        log(f"{' ' * len(title)}  logged power / expected P_mp, median "
            f"{stats['p_ratio_median']:.3f}")
    log(f"{' ' * len(title)}  -> {out / 'report.md'}")
    return {**stats, "has_wind": has_wind}


# --- pvlib against the twin, no data needed ---------------------------------------------------

def model_table(module=None):
    """P_mp and steady temperature of pvlib and of the twin on a grid of conditions."""
    from twin import electrical, params, thermal
    p = params.load(None, None)
    module = module or fit_module()
    rows = []
    for g in (200.0, 400.0, 600.0, 800.0, 1000.0):
        for t in (25.0, 45.0, 65.0):
            rows.append({"G": g, "T_cell": t, "pvlib_desoto_W": float(pmp_desoto(module, g, t)),
                         "pvlib_pvwatts_W": float(pmp_pvwatts(g, t)),
                         "twin_W": float(electrical.module_mpp(p, g, t)[0])})
    power = pd.DataFrame(rows)
    rows = []
    for g in (500.0, 900.0):
        for w in (0.5, 1.5, 3.0):
            f, s = t_steady(g, 30.0, w)
            rows.append({"G": g, "T_ambient": 30.0, "wind": w, "pvlib_faiman_C": float(f),
                         "pvlib_sapm_C": float(s),
                         "twin_C": float(thermal.steady_state(p, g, 30.0, w))})
    return power, pd.DataFrame(rows), {"pvlib": module["gamma"],
                                       "twin": electrical.gamma_pmp(p)}


def demo(out="out/twin/pvlib_baseline_demo", seed=11, n_days=10, log=print):
    from analysis import ingest
    from twin import validate
    out = pathlib.Path(out)
    raw, _ = validate.build_demo_files(out, seed, n_days)
    return run(ingest.read_logger(raw), out, f"SYNTHETIC rig files ({n_days} days, seed {seed}, "
               "data/synth.py): a test of the hook, not of the model",
               title="pvlib baseline, SYNTHETIC logger files", log=log)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", help="folder with the logger's day files")
    ap.add_argument("--real", action="store_true", help="confirm that --data holds REAL rig files")
    ap.add_argument("--demo", action="store_true", help="run on synthetic rig files")
    ap.add_argument("--models", action="store_true", help="print pvlib against the twin")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.models:
        power, temp, gam = model_table()
        print(NOTICE, "", power.round(2).to_string(index=False), "",
              temp.round(2).to_string(index=False), "",
              f"gamma: pvlib {100 * gam['pvlib']:+.3f} %/degC, twin placeholder "
              f"{100 * gam['twin']:+.3f} %/degC", sep="\n")
    elif a.demo:
        demo(a.out or "out/twin/pvlib_baseline_demo")
    elif a.data:
        if not a.real:
            ap.error("--data needs --real: say that these are real rig files")
        from analysis import ingest
        run(ingest.read_logger(a.data), a.out or "out/twin/pvlib_baseline",
            f"REAL rig files, {a.data}", title="pvlib baseline, real rig files")
    else:
        ap.error("give --data <folder> --real, --demo or --models")


if __name__ == "__main__":
    main()

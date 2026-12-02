"""Secondary analysis B (docs/PREREGISTRATION.md §10.2): Alarm timing on Sandia 2020 test split.

Evaluates the frozen §8 `0.20 FA/day` operating points for `NASIM-GBT` (`p >= 0.81`, `persist = 2`)
and `CUSUM` (`kappa = 0.22 degC`, `h = 1.50 degC`) on `test` (`2020-07-17 .. 2020-12-31`, `591`
valid spikes) and reports median and IQR (`[Q25, Q75]`, `IQR = Q75 - Q25`) by cause for:

  1. `onset_to_alarm_min`:   `(t_alarm - t_onset)` in minutes (`>= 0`).
  2. `cross3c_to_alarm_min`: `(t_alarm - t_3C)` in minutes (negative = BEFORE 3 C crossing;
                             positive = AFTER 3 C crossing; equals `-lead_time`).
  3. `alarm_to_peak_min`:    `(t_peak - t_alarm)` in minutes (positive = climb time remaining
                             before peak; negative down to `-2` = post-peak grace detection).
  4. `frac_rise_remaining`:  `0.0` if `t_alarm >= t_peak`, else
                             `clip((T_mod(t_peak) - T_mod(t_alarm)) / (T_mod(t_peak) - T_mod(t_onset)), 0, 1)`.

Reports both all spikes detected by each detector and the paired mutually-detected subset
(`NASIM ∩ CUSUM`) with 95% whole-day bootstrap CIs (`n = 2000`, `seed = 0`).
"""
import json
import pathlib
import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd

from analysis import metrics, sandia_ingest, sandia_real_train, sandia_spikes, sandia_transfer
from data.schema import BACK_SENSORS

DEFAULT_OUT = pathlib.Path("out/learning_curve_sandia")
REAL_TRAIN_VAL_DIR = sandia_real_train.DEFAULT_OUT / "val_artifacts"
CAUSE_GROUPS = ("non_irradiance", "irradiance", "mixed", "all")
TIMING_METRICS = (
    "onset_to_alarm_min",
    "cross3c_to_alarm_min",
    "alarm_to_peak_min",
    "frac_rise_remaining",
)


def extract_spike_timing_table(frame, events, alarms, detector_name):
    """Per-valid-spike timing & remaining-rise table matching `analysis.metrics.score`."""
    ts = pd.to_datetime(frame["t_local"]).to_numpy(dtype="datetime64[ns]")
    t_mod = frame[BACK_SENSORS].mean(axis=1).to_numpy(dtype=np.float64)
    ts_to_row = {int(t.astype("int64")): i for i, t in enumerate(ts)}

    sp = events[(events["class"] == "spike") & events["valid"]].reset_index(drop=True)
    s0 = pd.to_datetime(sp["start"]).to_numpy(dtype="datetime64[ns]")
    st = pd.to_datetime(sp["t_theta"]).to_numpy(dtype="datetime64[ns]")
    s1 = pd.to_datetime(sp["end"]).to_numpy(dtype="datetime64[ns]")
    t_al = ts[np.asarray(alarms, dtype=bool)]

    first = {}
    for t in t_al:
        k = np.flatnonzero((s0 <= t) & (t <= s1 + metrics.GRACE))
        if len(k):
            first.setdefault(int(k[0]), t)

    sec = np.timedelta64(1, "s")
    rows = []
    for k in range(len(sp)):
        i_on = ts_to_row[int(s0[k].astype("int64"))]
        i_pk = ts_to_row[int(s1[k].astype("int64"))]
        t_on_c = float(t_mod[i_on])
        t_pk_c = float(t_mod[i_pk])
        rise_tot = max(t_pk_c - t_on_c, 1e-9)
        t_first = first.get(k)
        detected = t_first is not None
        if detected:
            i_al = ts_to_row[int(t_first.astype("int64"))]
            t_al_c = float(t_mod[i_al])
            on_to_al = float((t_first - s0[k]) / sec / 60.0)
            c3_to_al = float((t_first - st[k]) / sec / 60.0)
            al_to_pk = float((s1[k] - t_first) / sec / 60.0)
            post_peak = bool(t_first > s1[k])
            pre_3c = bool(t_first < st[k])
            if t_first >= s1[k]:
                rem_c = 0.0
                frac_rem = 0.0
            else:
                rem_c = max(0.0, t_pk_c - t_al_c)
                frac_rem = float(np.clip((t_pk_c - t_al_c) / rise_tot, 0.0, 1.0))
        else:
            t_al_c = np.nan
            on_to_al = np.nan
            c3_to_al = np.nan
            al_to_pk = np.nan
            post_peak = False
            pre_3c = False
            rem_c = np.nan
            frac_rem = np.nan

        rows.append({
            "detector": detector_name,
            "event_id": int(sp.at[k, "event_id"]) if "event_id" in sp.columns else k,
            "date_local": str(sp.at[k, "date_local"]),
            "cause": str(sp.at[k, "cause"]),
            "t_onset": str(sp.at[k, "start"]),
            "t_3C": str(sp.at[k, "t_theta"]),
            "t_peak": str(sp.at[k, "end"]),
            "t_alarm": (pd.Timestamp(t_first).strftime(sandia_spikes.FMT) if detected else ""),
            "detected": detected,
            "size_C": float(sp.at[k, "size_C"]),
            "duration_min": float((s1[k] - s0[k]) / sec / 60.0),
            "onset_to_3c_min": float((st[k] - s0[k]) / sec / 60.0),
            "T_onset_C": t_on_c,
            "T_peak_C": t_pk_c,
            "T_alarm_C": t_al_c,
            "remaining_rise_C": rem_c,
            "onset_to_alarm_min": on_to_al,
            "cross3c_to_alarm_min": c3_to_al,
            "alarm_to_peak_min": al_to_pk,
            "frac_rise_remaining": frac_rem,
            "pre_3c_alarm": pre_3c,
            "post_peak_alarm": post_peak,
        })
    return pd.DataFrame(rows)


def _metric_stats(vals):
    arr = np.asarray(vals, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if len(arr) == 0:
        return {"median": np.nan, "q25": np.nan, "q75": np.nan, "iqr": np.nan, "mean": np.nan}
    q25, med, q75 = np.percentile(arr, [25.0, 50.0, 75.0])
    return {
        "median": float(med),
        "q25": float(q25),
        "q75": float(q75),
        "iqr": float(q75 - q25),
        "mean": float(np.mean(arr)),
    }


def _day_boot_paired_median_diff(all_days, ev_days, a_vals, b_vals, n_boot=2000, seed=0):
    """Whole-day bootstrap 95% CI for `median(a) - median(b)` and `median(a - b)`."""
    days = sorted(all_days)
    day_to_i = {d: i for i, d in enumerate(days)}
    n_days = len(days)
    buckets_a = [[] for _ in range(n_days)]
    buckets_b = [[] for _ in range(n_days)]
    for d, va, vb in zip(ev_days, a_vals, b_vals):
        di = day_to_i.get(d)
        if di is not None and np.isfinite(va) and np.isfinite(vb):
            buckets_a[di].append(float(va))
            buckets_b[di].append(float(vb))
    ba = [np.array(x, dtype=np.float64) for x in buckets_a]
    bb = [np.array(x, dtype=np.float64) for x in buckets_b]

    rng = np.random.default_rng(seed)
    diff_meds = np.full(n_boot, np.nan, dtype=np.float64)
    med_diffs = np.full(n_boot, np.nan, dtype=np.float64)
    for bi in range(n_boot):
        idx = rng.integers(0, n_days, n_days)
        va = [ba[i] for i in idx if len(ba[i])]
        if not va:
            continue
        xa = np.concatenate(va)
        xb = np.concatenate([bb[i] for i in idx if len(bb[i])])
        diff_meds[bi] = float(np.median(xa) - np.median(xb))
        med_diffs[bi] = float(np.median(xa - xb))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return (
            (float(np.nanpercentile(diff_meds, 2.5)), float(np.nanpercentile(diff_meds, 97.5))),
            (float(np.nanpercentile(med_diffs, 2.5)), float(np.nanpercentile(med_diffs, 97.5))),
        )


def summarize_timing(ev_df, test_dates, n_boot=2000, seed=0):
    """Build per-detector summary table (median & IQR) and paired NASIM-vs-CUSUM table."""
    sum_rows = []
    for det, gd in ev_df.groupby("detector", sort=False):
        for grp in CAUSE_GROUPS:
            sub = gd if grp == "all" else gd[gd["cause"] == grp]
            det_sub = sub[sub["detected"]]
            row = {
                "detector": det,
                "cause": grp,
                "n_total": int(len(sub)),
                "n_detected": int(len(det_sub)),
                "recall": float(len(det_sub) / len(sub)) if len(sub) else np.nan,
                "n_pre_3c": int(det_sub["pre_3c_alarm"].sum()),
                "pct_pre_3c": float(100.0 * det_sub["pre_3c_alarm"].mean()) if len(det_sub) else np.nan,
                "n_post_peak": int(det_sub["post_peak_alarm"].sum()),
                "pct_post_peak": float(100.0 * det_sub["post_peak_alarm"].mean()) if len(det_sub) else np.nan,
            }
            for mcol in TIMING_METRICS:
                st = _metric_stats(det_sub[mcol].to_numpy())
                for k, v in st.items():
                    row[f"{mcol}_{k}"] = v
            sum_rows.append(row)
    sum_df = pd.DataFrame(sum_rows)

    # Paired mutually-detected subset: NASIM-GBT vs CUSUM
    dn = ev_df[ev_df["detector"] == "NASIM-GBT"].set_index("event_id")
    dc = ev_df[ev_df["detector"] == "CUSUM"].set_index("event_id")
    both_ids = dn.index[dn["detected"] & dc.reindex(dn.index)["detected"]]
    dn_b = dn.loc[both_ids].reset_index()
    dc_b = dc.loc[both_ids].reset_index()

    paired_rows = []
    for grp in CAUSE_GROUPS:
        mask = np.ones(len(dn_b), dtype=bool) if grp == "all" else (dn_b["cause"].to_numpy() == grp)
        an = dn_b[mask]
        ac = dc_b[mask]
        row = {
            "cause": grp,
            "n_paired": int(len(an)),
            "nasim_only_detected": int(
                (dn["detected"] & ~dc.reindex(dn.index)["detected"]
                 & (True if grp == "all" else dn["cause"] == grp)).sum()
            ),
            "cusum_only_detected": int(
                (~dn["detected"] & dc.reindex(dn.index)["detected"]
                 & (True if grp == "all" else dc["cause"] == grp)).sum()
            ),
        }
        for mcol in TIMING_METRICS:
            va = an[mcol].to_numpy(dtype=np.float64)
            vb = ac[mcol].to_numpy(dtype=np.float64)
            sn = _metric_stats(va)
            sc = _metric_stats(vb)
            sd = _metric_stats(va - vb)
            dm_ci, md_ci = _day_boot_paired_median_diff(
                test_dates, an["date_local"].to_numpy(), va, vb, n_boot=n_boot, seed=seed
            )
            row[f"nasim_{mcol}_med"] = sn["median"]
            row[f"nasim_{mcol}_q25"] = sn["q25"]
            row[f"nasim_{mcol}_q75"] = sn["q75"]
            row[f"cusum_{mcol}_med"] = sc["median"]
            row[f"cusum_{mcol}_q25"] = sc["q25"]
            row[f"cusum_{mcol}_q75"] = sc["q75"]
            row[f"diff_of_medians_{mcol}"] = float(sn["median"] - sc["median"])
            row[f"diff_of_medians_{mcol}_lo"] = dm_ci[0]
            row[f"diff_of_medians_{mcol}_hi"] = dm_ci[1]
            row[f"median_paired_diff_{mcol}"] = sd["median"]
            row[f"median_paired_diff_{mcol}_lo"] = md_ci[0]
            row[f"median_paired_diff_{mcol}_hi"] = md_ci[1]
            row[f"mean_paired_diff_{mcol}"] = sd["mean"]
        paired_rows.append(row)
    paired_df = pd.DataFrame(paired_rows)
    return sum_df, paired_df


def run_timing_analysis(test_frame, test_events, nasim_alarms, cusum_alarms,
                        out_dir=DEFAULT_OUT, n_boot=2000, seed=0):
    """Run full timing breakdown for NASIM-GBT and CUSUM and save artifacts."""
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    test_dates = sorted(test_frame["date"].unique())

    ev_n = extract_spike_timing_table(test_frame, test_events, nasim_alarms, "NASIM-GBT")
    ev_c = extract_spike_timing_table(test_frame, test_events, cusum_alarms, "CUSUM")
    ev_df = pd.concat([ev_n, ev_c], ignore_index=True)
    sum_df, paired_df = summarize_timing(ev_df, test_dates, n_boot=n_boot, seed=seed)

    ev_df.to_csv(out_dir / "test_alarm_timing_events.csv", index=False)
    sum_df.to_csv(out_dir / "test_alarm_timing_summary.csv", index=False)
    paired_df.to_csv(out_dir / "test_alarm_timing_paired.csv", index=False)

    payload = {
        "secondary_analysis_note": (
            "Sandia 2020 test split (2020-07-17..2020-12-31) was already evaluated in prior "
            "studies; this alarm-timing analysis is secondary (docs/PREREGISTRATION.md §10.2)."
        ),
        "test_dates": [test_dates[0], test_dates[-1], len(test_dates)],
        "summary_all_detected": sum_df.to_dict(orient="records"),
        "paired_common_detected": paired_df.to_dict(orient="records"),
    }
    (out_dir / "test_alarm_timing_summary.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    return {"events": ev_df, "summary": sum_df, "paired": paired_df, "json": payload}


def main():
    import argparse

    ap = argparse.ArgumentParser(description="Sandia 2020 secondary alarm-timing analysis (§10.2)")
    ap.add_argument("--nc", default=str(sandia_ingest.DEFAULT_NC_PATH))
    ap.add_argument("--val-dir", default=str(REAL_TRAIN_VAL_DIR))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--boot", type=int, default=2000)
    a = ap.parse_args()

    val_dir = pathlib.Path(a.val_dir)
    frz = json.loads((val_dir / "frozen_val_selections.json").read_text(encoding="utf-8"))
    nasim_pers = int(frz["nasim_selected"]["persist"])
    nasim_thr = float(frz["selections_overall"]["0.2"][sandia_transfer.NASIM_NAME]["setting"])
    cusum_k, cusum_h = [float(x) for x in frz["selections_overall"]["0.2"][sandia_transfer.CUSUM_NAME]["setting"]]

    df = sandia_ingest.read_sandia(a.nc, exclude_january=True)
    frame = sandia_ingest.detector_frame(df)
    ev = sandia_spikes.label_1min(frame, site=df.attrs["site"])
    parts = sandia_transfer.split_chronological_halves(frame["date"].unique())
    test_frame = frame[frame["date"].isin(parts["test"])].reset_index(drop=True)
    test_frame.attrs["site"] = df.attrs["site"]
    test_events = ev[ev["date_local"].isin(parts["test"])].reset_index(drop=True)

    X_test, t_f_test = sandia_transfer.build_features_1min(test_frame, site=df.attrs["site"])
    seg_test = test_frame["segment"].to_numpy()
    booster = lgb.Booster(model_file=str(val_dir / "nasim_gbt_real_sandia.txt"))
    p_test = sandia_real_train.predict_proba_booster(booster, X_test)

    nasim_alarms = sandia_transfer.alarm_rule_1min(p_test, nasim_thr, seg_test, persist=nasim_pers)
    cusum_alarms = sandia_transfer.cusum_inc_alarms_1min(t_f_test, seg_test, cusum_k, cusum_h)

    res = run_timing_analysis(test_frame, test_events, nasim_alarms, cusum_alarms,
                              out_dir=a.out, n_boot=a.boot)
    print(f"Frozen 0.20 FA/day points: NASIM (persist={nasim_pers}, p>={nasim_thr}), "
          f"CUSUM (kappa={cusum_k}, h={cusum_h})")
    cols = [
        "detector", "cause", "n_detected", "n_total", "pct_pre_3c", "pct_post_peak",
        "onset_to_alarm_min_median", "onset_to_alarm_min_q25", "onset_to_alarm_min_q75",
        "cross3c_to_alarm_min_median", "cross3c_to_alarm_min_q25", "cross3c_to_alarm_min_q75",
        "alarm_to_peak_min_median", "alarm_to_peak_min_q25", "alarm_to_peak_min_q75",
        "frac_rise_remaining_median", "frac_rise_remaining_q25", "frac_rise_remaining_q75",
    ]
    print("\n=== ALARM TIMING BY CAUSE (ALL DETECTED SPIKES) ===")
    print(res["summary"][cols].to_string(index=False))
    pcols = [
        "cause", "n_paired", "nasim_only_detected", "cusum_only_detected",
        "nasim_onset_to_alarm_min_med", "cusum_onset_to_alarm_min_med",
        "nasim_cross3c_to_alarm_min_med", "cusum_cross3c_to_alarm_min_med",
        "nasim_alarm_to_peak_min_med", "cusum_alarm_to_peak_min_med",
        "nasim_frac_rise_remaining_med", "cusum_frac_rise_remaining_med",
        "mean_paired_diff_cross3c_to_alarm_min", "mean_paired_diff_frac_rise_remaining",
    ]
    print("\n=== PAIRED ALARM TIMING (MUTUALLY DETECTED SPIKES) ===")
    print(res["paired"][pcols].to_string(index=False))


if __name__ == "__main__":
    main()

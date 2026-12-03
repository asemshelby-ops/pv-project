"""Jeddah cross-site test: everything RUN AFTER THE PRIMARY RESULT (docs/PREREGISTRATION.md §13).

  python -m analysis.jeddah_after

H1 was scored once by `analysis.jeddah_transfer test`; nothing here changes that result, the
frozen selections or `docs/jeddah_transfer/results.json`. This module adds, in a separate file:
  1. a second look: the same frozen detectors on Jeddah TEST with the §13.6 per-event rule;
  2. rows A and C, the cell "row B -> Sandia TEST" and the 14-day threshold recalibration of
     the row A model (pending until the Sandia file was used).
Choices §13 left open, made AFTER the primary result (not pre-registered): see CHOICES.
"""
import json

import lightgbm as lgb
import numpy as np
import pandas as pd

import config
from analysis import dl_models, jeddah_ingest, sandia_ingest
from analysis import jeddah_transfer as jt
from analysis.sandia_learning_curve import _train_gbt_subset
from analysis.sandia_real_train import H_GRID_DENSE, P_GRID_DENSE, predict_proba_booster
from analysis.sandia_transfer import split_chronological_halves

SANDIA_FIT_SHARE = 0.8
CUSUM, THR = "CUSUM", "Threshold (3 degC / 10 min)"
ROW_B, ROW_A, ROW_A_JVAL, ROW_C = "B (Jeddah TRAIN)", "A (Sandia)", "A, threshold from Jeddah VAL", "C (Sandia + Jeddah TRAIN)"
CHOICES = [
    "Sandia has no separate validation split: the first 80 % of the days of the existing "
    "train-and-tune half (2020-02-01..2020-07-16) fit the model and the Faiman U, the last 20 % "
    "choose alarm thresholds and the Sandia CUSUM setting; Sandia TEST = 2020-07-17..2020-12-31.",
    "Sandia 5-min rows are built from the usable daytime 1-min rows of analysis/sandia_ingest.py "
    "(its own range limits, January excluded); the Jeddah cleaning limits (Ta 0..55 degC, flat "
    "Tm) are not applied to Sandia.",
    "Faiman U follows the training site: row A uses the Sandia U on Jeddah, row B the Jeddah U "
    "on Sandia; row C uses each site's own U for that site's rows.",
    "Row C threshold: chosen on Jeddah VAL for the Jeddah column and on the Sandia validation "
    "days for the Sandia column.",
    "14-day recalibration of row A: the 5 random 14-day subsets of villa 1 TRAIN of the "
    "learning curve (seeds 100..104); only the alarm threshold is chosen on them.",
    "All thresholds here are chosen with the scorer of the primary result; the per-event "
    "second look re-scores the same alarms.",
]


def resample_5min(df):
    """1-min rows (t_local, Tm, Ta, G, wind) -> 5-min means over (t - 5 min, t], labelled t.
    A bin is kept only if >= 4 of its 5 minutes have Tm, Ta and G."""
    s = df.dropna(subset=["Tm", "Ta", "G"]).set_index("t_local")[["Tm", "Ta", "G", "wind"]]
    r = s.resample("5min", closed="right", label="right")
    return r.mean()[r["Tm"].count() >= 4].reset_index()


def sandia_frame():
    """Sandia at 5 min in the Jeddah frame layout, its site and the existing day split."""
    df = sandia_ingest.read_sandia()
    one = sandia_ingest.detector_frame(df)
    parts = split_chronological_halves(one["date"].unique())
    one = pd.DataFrame({"t_local": one["t_local"], "Tm": one[sandia_ingest.BACK_SENSORS].mean(axis=1),
                        "Ta": one["T_ambient"], "G": one["irradiance"], "wind": one["wind"]})
    frame = jeddah_ingest.add_segments(resample_5min(one))
    return frame[frame["segment"] >= 0].reset_index(drop=True), df.attrs["site"], parts


class Site:
    def __init__(self, frame, site):
        self.frame, self.site = frame, site
        self.events = jt.label(frame, site)
        self.y, self.use = jt.targets(frame, self.events)
        self.seg, self.tm = frame["segment"].to_numpy(), frame["Tm"].to_numpy(dtype=float)
        self._x = {}

    def X(self, u):
        if u not in self._x:
            self._x[u] = jt.features(self.frame, u, self.site)
        return self._x[u]

    def days(self, span):
        return jt.days_between(self.frame["date"], span)

    def rows(self, days):
        return self.frame["date"].isin(days).to_numpy()

    def alarms(self, booster, u, thr):
        return jt.score_alarms(predict_proba_booster(booster, self.X(u)), thr, self.seg)

    def pick_thr(self, booster, u, days):
        p = predict_proba_booster(booster, self.X(u))
        thr, val, met = jt.tune(self.frame, self.events, days, lambda s: jt.score_alarms(p, s, self.seg), P_GRID_DENSE)
        return thr, {"p_thr": thr, "val": val, "val_met_budget": met, "val_days": len(days)}

    def counts(self, days):
        sp = self.events[self.events["valid"] & self.events["date_local"].isin(days)]
        return {"days": len(days), "spikes": len(sp), **{c: int((sp["cause"] == c).sum()) for c in jt.CAUSES}}


def _cell(scored, extra=()):
    ci, diff = jt.bootstrap({k: v for k, v in scored.items() if k not in extra}, ref=CUSUM)
    return {"stats": {k: jt.summarise(*v) for k, v in scored.items()}, "ci": ci, "minus_cusum": diff}


def run():
    frozen = json.loads((jt.DOCS / "frozen_val_selections.json").read_text())
    u_j = frozen["nasim"]["all"]["u"]
    s_frame, s_site, parts = sandia_frame()
    S = Site(s_frame, s_site)
    n_fit = int(SANDIA_FIT_SHARE * len(parts["val"]))
    s_fit, s_val, s_test = parts["val"][:n_fit], parts["val"][n_fit:], parts["test"]
    u_s = jt.fit_u(s_frame, S.rows(s_fit))
    J = {v: Site(jeddah_ingest.detector_frame(v)[0], jt.SITE) for v in (1, 2)}
    j_tr, j_va = J[1].days(jt.TRAIN), J[1].days(jt.VAL)

    # --- models -------------------------------------------------------------------------
    b = lgb.Booster(model_file=str(jt.OUT / "nasim_all.txt"))
    a = _train_gbt_subset(S.X(u_s), S.y, S.use & S.rows(s_fit)).booster_
    c = _train_gbt_subset(np.vstack([S.X(u_s), J[1].X(u_j)]), np.r_[S.y, J[1].y],
                          np.r_[S.use & S.rows(s_fit), J[1].use & J[1].rows(j_tr)]).booster_
    sel = {"u_sandia": u_s, "u_jeddah": u_j}
    for name, m in (("rowA", a), ("rowC", c)):
        m.save_model(str(jt.OUT / f"nasim_{name}.txt"))
        sel[f"{name}_sha256"] = jt._sha(jt.OUT / f"nasim_{name}.txt")
    thr_a, sel["A on Sandia validation"] = S.pick_thr(a, u_s, s_val)
    thr_a_j, sel["A on Jeddah VAL (extra, labelled)"] = J[1].pick_thr(a, u_s, j_va)
    thr_c_j, sel["C on Jeddah VAL"] = J[1].pick_thr(c, u_j, j_va)
    thr_c_s, sel["C on Sandia validation"] = S.pick_thr(c, u_s, s_val)
    grid = [(k, h) for h in H_GRID_DENSE for k in jt.KAPPA_GRID]
    (kap, h), val, met = jt.tune(s_frame, S.events, s_val, lambda s: jt.cusum_alarms(S.tm, S.seg, *s), grid)
    sel["CUSUM on Sandia validation"] = {"kappa": kap, "h": h, "val": val, "val_met_budget": met}
    thr_b = frozen["nasim"]["all"]["p_thr"]

    # --- alarms -------------------------------------------------------------------------
    recal = {}
    train_days = jt.days_between(J[1].frame.loc[J[1].frame["date"] <= jt.VAL[1], "date"], jt.TRAIN)
    for s in jt.LC_SEEDS:        # the same subsets as the frozen n14 learning-curve models
        sub = sorted(np.random.default_rng(s).choice(train_days, 14, replace=False).tolist())
        recal[f"A recalibrated n14 s{s}"], sel[f"A recalibrated n14 s{s}"] = J[1].pick_thr(a, u_s, sub)
    alarms = {"sandia": {
        CUSUM: jt.cusum_alarms(S.tm, S.seg, kap, h),
        THR: jt.score_alarms(S.X(u_s)[:, 2], config.SPIKE_THETA_C - 1e-9, S.seg),
        ROW_A: S.alarms(a, u_s, thr_a), ROW_B: S.alarms(b, u_j, thr_b), ROW_C: S.alarms(c, u_s, thr_c_s)}}
    for v, d in J.items():
        al = {CUSUM: jt.cusum_alarms(d.tm, d.seg, frozen["cusum"]["kappa"], frozen["cusum"]["h"]),
              THR: jt.score_alarms(d.X(u_j)[:, 2], config.SPIKE_THETA_C - 1e-9, d.seg),
              ROW_B: d.alarms(b, u_j, thr_b), ROW_A: d.alarms(a, u_s, thr_a),
              ROW_A_JVAL: d.alarms(a, u_s, thr_a_j), ROW_C: d.alarms(c, u_j, thr_c_j)}
        al.update({k: d.alarms(a, u_s, t) for k, t in recal.items()})
        win, ok = jt.gru_windows(d.frame)
        for s, rec in frozen["gru"].items():
            w = np.load(jt.OUT / f"gru_seed{s}.npz")
            net = dl_models.CausalGRUNet(in_ch=len(jt.GRU_CHANNELS), hidden_dim=32, head_dim=32, seed=int(s))
            net.load_weights(w)
            p = np.where(ok, net.predict_proba(np.nan_to_num(dl_models.apply_scaler(win, w["mean"], w["std"]))), np.nan)
            al[f"GRU seed {s}"] = jt.score_alarms(p, rec["p_thr"], d.seg)
        alarms[f"villa{v}"] = al

    # --- scoring: the scorer of the primary result, then the per-event second look ------
    out = {"label": "run after the primary result", "choices": CHOICES, "selections": sel,
           "data_summary": {"sandia": {"usable_5min_rows": len(s_frame),
                                       "fit": S.counts(s_fit), "validation": S.counts(s_val), "TEST": S.counts(s_test),
                                       "fit_span": [s_fit[0], s_fit[-1]], "validation_span": [s_val[0], s_val[-1]],
                                       "test_span": [s_test[0], s_test[-1]]}}}
    for key, per_event in (("scorer_of_primary_result", False), ("second_look_per_event", True)):
        cells = {}
        for span_name, span in (("TEST", jt.TEST), ("Oct-Feb", jt.WINTER)):
            sc = {v: {k: jt.score(d.frame, al, d.events, d.days(span), per_event)
                      for k, al in alarms[f"villa{v}"].items()} for v, d in J.items()}
            sc["pooled"] = {k: jt.pool(sc[1][k], sc[2][k]) for k in sc[1]}
            for where, name in (("pooled", "pooled"), (1, "villa1"), (2, "villa2")):
                cells[f"Jeddah {span_name} / {name}"] = _cell(sc[where], extra=recal)
        cells["Sandia TEST"] = _cell({k: jt.score(s_frame, al, S.events, s_test, per_event)
                                      for k, al in alarms["sandia"].items()})
        out[key] = cells
    (jt.DOCS / "after_primary.json").write_text(json.dumps(out, indent=1))
    sp = S.events[S.events["valid"]]
    mon = sp.assign(month=sp["date_local"].str[:7]).groupby(["month", "cause"]).size().unstack(fill_value=0)
    n_days = s_frame.assign(month=s_frame["date"].str[:7]).groupby("month")["date"].nunique()
    mon.reindex(n_days.index, fill_value=0).assign(days=n_days).reset_index().to_csv(
        jt.DOCS / "sandia_spikes_per_month.csv", index=False)

    old = json.loads((jt.DOCS / "results.json").read_text())["cells"]["TEST / pooled"]
    new = out["scorer_of_primary_result"]["Jeddah TEST / pooled"]
    assert abs(new["stats"][ROW_B]["recall_non_irradiance"] - old["stats"]["NASIM-GBT"]["recall_non_irradiance"]) < 1e-12
    assert np.allclose(new["minus_cusum"][ROW_B]["recall_non_irradiance"], old["nasim_minus_cusum"]["recall_non_irradiance"])
    print("primary result reproduced; written", jt.DOCS / "after_primary.json")


if __name__ == "__main__":
    run()

"""TinyML: a small neural network (MLP) that replaces NASIM's tree model on the ESP32.

    python -m tinyml.train_mlp                 (variant/seed of config.EXPORT_*)
    python -m tinyml.train_mlp --seeds 0 1 2 3 4

What it does (same data, features, targets and alarm rule as NASIM-GBT, so the
two models are compared like for like):
  1. synthetic days (data/synth.py, EVERY VALUE IS SYNTHETIC), chronological split;
  2. the 10 hybrid no-wind features of detect/features.py -- the very features
     export/c/nasim.c computes on the ESP32;
  3. trains NASIM-GBT (detect/gbt.py) and an MLP 10 -> 16 -> 8 -> 1 (Keras),
     same sample mask and sqrt class weighting;
  4. converts the MLP to a full-int8 TensorFlow Lite model (post-training
     quantisation, representative set = training features);
  5. tunes each model's p threshold on the VALIDATION days only (same grid and
     alarm rule as eval/run.py: persist GBT_PERSIST, 10-min silence) and scores
     the validation days; then scores the held-out test days once, each model at
     its validation threshold (synthetic data: no pre-registered TEST lock applies).
     Test days also give the C/ESP32 parity vectors, like export/run.py.
  6. writes firmware/tinyml_nasim/nasim_mlp_model.h (model bytes + input
     scaling + tuned threshold + parity vectors) and out/tinyml/report.json.

Standardisation (x - mean) / std is done in C before int8 quantisation: the
features have very different ranges (cos_zenith ~1, cusum_S ~100s), and one
int8 scale for all inputs would wipe out the small ones.
"""
import argparse
import json
import os
import pathlib
import time

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import numpy as np

import config
from data import synth
from detect import gbt
from detect.features import feature_names
from eval.run import P_GRID, P_EXT, alarms_from_p, evaluate, tune_grid, p_trace
from eval.split import split_days

OUT = pathlib.Path("out/tinyml")
HDR = pathlib.Path("firmware/tinyml_nasim/nasim_mlp_model.h")
USE_WIND, HYBRID = False, True          # the on-board model: no anemometer, hybrid
HIDDEN = (16, 8)
EPOCHS, BATCH = 30, 512
N_PARITY = 64                           # feature vectors embedded for the on-board check


def load(seed, hard):
    days, events = synth.generate(seed, n_days=config.HARD_N_DAYS if hard else config.N_DAYS,
                                  hard=hard)
    return split_days(days, events, config.HARD_SPLIT_DAYS if hard else config.SPLIT_DAYS)


def features(seed, hard, parts):
    """Feature matrices per part, cached (the streaming extractor is slow in Python)."""
    cache = OUT / f"features_{'hard' if hard else 'base'}_seed{seed}.npz"
    if cache.exists():
        z = np.load(cache)
        return {k: z[k] for k in ("train", "val", "test")}
    X = {k: gbt.build_features(parts[k][0], USE_WIND, hybrid=HYBRID) for k in parts}
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, **X)
    return X


def build_mlp(n_in, seed):
    import tensorflow as tf
    tf.keras.utils.set_random_seed(seed)
    tf.config.experimental.enable_op_determinism()
    layers = [tf.keras.Input((n_in,))]
    layers += [tf.keras.layers.Dense(h, activation="relu") for h in HIDDEN]
    layers += [tf.keras.layers.Dense(1, activation="sigmoid")]
    m = tf.keras.Sequential(layers)
    m.compile(optimizer=tf.keras.optimizers.Adam(1e-3), loss="binary_crossentropy")
    return m


def to_int8_tflite(model, rep):
    import tensorflow as tf
    # fixed batch of 1: TFLite Micro wants static shapes
    fixed = tf.keras.Sequential([tf.keras.Input((rep.shape[1],), batch_size=1)]
                                + [tf.keras.layers.Dense(l.units, activation=l.activation)
                                   for l in model.layers])
    fixed.set_weights(model.get_weights())
    conv = tf.lite.TFLiteConverter.from_keras_model(fixed)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    conv.representative_dataset = lambda: ([r[None, :].astype(np.float32)] for r in rep)
    conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    conv.inference_input_type = tf.int8
    conv.inference_output_type = tf.int8
    # one weight scale per layer (per-tensor), not per output channel: the TFLite Micro in
    # the Arduino library Chirale_TensorFLowLite 2.0.0 ignores per-channel scales for
    # FULLY_CONNECTED, which gave wrong outputs on the ESP32-C3 (PARITY 42/64, worst 99 LSB)
    conv._experimental_disable_per_channel_quantization_for_dense_layers = True
    return conv.convert()


class Int8Runner:
    """Runs the int8 .tflite exactly as the ESP32 will: quantise, invoke, dequantise.
    Uses the TensorFlow Lite Micro runtime (pip tflite-micro), i.e. the same reference
    kernels the ESP32 library compiles; the desktop TFLite interpreter (XNNPACK) can
    differ from them by several LSB near p = 0.5."""

    def __init__(self, blob):
        from tflite_micro.python.tflite_micro import runtime
        import tensorflow as tf
        q = tf.lite.Interpreter(model_content=blob)     # only to read the quantisation
        self.si, self.zi = q.get_input_details()[0]["quantization"]
        self.so, self.zo = q.get_output_details()[0]["quantization"]
        self.it = runtime.Interpreter.from_bytes(blob)

    def quant(self, z):
        z = np.asarray(z, dtype=np.float32)
        return np.clip(np.round(z / np.float32(self.si)) + self.zi, -128, 127).astype(np.int8)

    def raw(self, q):
        self.it.set_input(q[None, :], 0)
        self.it.invoke()
        return int(self.it.get_output(0)[0, 0])

    def p(self, Z):
        """Probabilities for standardised rows Z; NaN rows stay NaN (warm-up)."""
        out = np.full(len(Z), np.nan)
        for i, z in enumerate(Z):
            if not np.isnan(z).any():
                out[i] = (self.raw(self.quant(z)) - self.zo) * self.so
        return out


def score_at(p, thr, part):
    m = evaluate(alarms_from_p(p, thr, part[0], config.GBT_PERSIST), part)
    keep = ("spikes", "TP", "FP", "recall", "precision", "F1", "FA_per_day", "delay_median_min")
    return {"p_threshold": thr, **{k: float(m[k]) for k in keep}}


def tune_and_score(p, part):
    (thr,), at_edge = tune_grid(
        lambda s: evaluate(alarms_from_p(p, s[0], part[0], config.GBT_PERSIST), part),
        [P_GRID], [P_EXT])
    m = evaluate(alarms_from_p(p, thr, part[0], config.GBT_PERSIST), part)
    keep = ("spikes", "TP", "FP", "recall", "precision", "F1", "FA_per_day", "delay_median_min")
    return {"p_threshold": thr, "at_edge": at_edge,
            **{k: float(m[k]) for k in keep}}


def run_seed(seed, hard):
    t0 = time.time()
    parts = load(seed, hard)
    X = features(seed, hard, parts)
    y, use = gbt.sample_targets(*parts["train"])
    names = feature_names(USE_WIND, HYBRID)
    print(f"[seed {seed}] features ready ({time.time() - t0:.0f} s)", flush=True)

    # NASIM-GBT, exactly as eval/run.py trains it
    clf = gbt.train(X["train"], y, use, seed, names=names, weighting=config.GBT_CLASS_WEIGHT)
    p_gbt = p_trace(clf, USE_WIND, parts["val"][0], hybrid=HYBRID)

    # MLP on the same rows and weights
    ok = use & ~np.isnan(X["train"]).any(axis=1)
    Xt, yt = X["train"][ok], y[ok]
    mean, std = Xt.mean(axis=0), Xt.std(axis=0)
    std[std < 1e-9] = 1.0
    Zt = (Xt - mean) / std
    w_pos = np.sqrt((len(yt) - yt.sum()) / max(yt.sum(), 1))
    mlp = build_mlp(len(names), seed)
    mlp.fit(Zt, yt, epochs=EPOCHS, batch_size=BATCH, verbose=0,
            class_weight={0: 1.0, 1: float(w_pos)}, shuffle=True)
    Zv = (X["val"] - mean) / std
    ok_v = ~np.isnan(Zv).any(axis=1)
    p_float = np.full(len(Zv), np.nan)
    p_float[ok_v] = mlp.predict(Zv[ok_v], batch_size=4096, verbose=0)[:, 0]

    rng = np.random.default_rng(seed)
    rep = Zt[rng.choice(len(Zt), size=min(2000, len(Zt)), replace=False)]
    blob = to_int8_tflite(mlp, rep)
    runner = Int8Runner(blob)
    p_int8 = runner.p(Zv)

    res = {"seed": seed, "variant": "hard" if hard else "base",
           "train_days": int(parts["train"][0]["date"].nunique()),
           "val_days": int(parts["val"][0]["date"].nunique()),
           "val": {"NASIM-GBT": tune_and_score(p_gbt, parts["val"]),
                   "MLP float32": tune_and_score(p_float, parts["val"]),
                   "MLP int8 (on-board)": tune_and_score(p_int8, parts["val"])},
           "int8_vs_float_max_abs_dp": float(np.nanmax(np.abs(p_int8 - p_float))),
           "sizes_bytes": {"mlp_tflite_int8": len(blob),
                           "mlp_params": int(mlp.count_params()),
                           "gbt_trees": config.GBT_N_ESTIMATORS}}
    # held-out test days, each model at the threshold tuned on validation
    p_gbt_te = p_trace(clf, USE_WIND, parts["test"][0], hybrid=HYBRID)
    Zte = (X["test"] - mean) / std
    res["test"] = {"NASIM-GBT": score_at(p_gbt_te, res["val"]["NASIM-GBT"]["p_threshold"],
                                         parts["test"]),
                   "MLP int8 (on-board)": score_at(
                       runner.p(Zte), res["val"]["MLP int8 (on-board)"]["p_threshold"],
                       parts["test"])}
    res["test_days"] = int(parts["test"][0]["date"].nunique())
    print(json.dumps({"val": res["val"], "test": res["test"]}, indent=1), flush=True)
    return res, (blob, runner, mean, std, names, X, parts)


def c_array(name, data, per_line=12, ctype="unsigned char"):
    rows = [", ".join(f"0x{b:02x}" for b in data[i:i + per_line])
            for i in range(0, len(data), per_line)]
    return f"alignas(16) const {ctype} {name}[] = {{\n  " + ",\n  ".join(rows) + "\n};\n"


def write_header(blob, runner, mean, std, names, thr, X, seed, hard):
    """Model + scaling + threshold + parity vectors (raw features from test days and the
    int8 output the Python TFLite interpreter gives for each)."""
    Xte = X["test"][~np.isnan(X["test"]).any(axis=1)]
    pick = Xte[np.linspace(0, len(Xte) - 1, N_PARITY).astype(int)]
    exp = [runner.raw(runner.quant((r.astype(np.float32) - mean.astype(np.float32))
                              / std.astype(np.float32))) for r in pick]
    def lit(x):          # C float literal: "0f" is not valid C/C++, "0.0f" is
        t = f"{x:.9g}"
        return (t if any(c in t for c in ".en") else t + ".0") + "f"
    f = lambda v: ", ".join(lit(x) for x in v)
    lines = [
        "/* GENERATED by tinyml/train_mlp.py -- do not edit. EVERY VALUE COMES FROM SYNTHETIC DATA",
        f" * (data/synth.py, variant {'hard' if hard else 'base'}, seed {seed}). MLP {len(names)}"
        f" -> {' -> '.join(map(str, HIDDEN))} -> 1, full int8. */",
        "#pragma once", "#include <stdint.h>", "",
        f"#define MLP_N_IN {len(names)}",
        f"#define MLP_P_THRESHOLD {thr:.6g}f   /* tuned on validation days */",
        f"#define MLP_IN_SCALE {runner.si:.9g}f",
        f"#define MLP_IN_ZERO {int(runner.zi)}",
        f"#define MLP_OUT_SCALE {runner.so:.9g}f",
        f"#define MLP_OUT_ZERO {int(runner.zo)}",
        f"#define MLP_N_PARITY {N_PARITY}", "",
        "/* feature order: " + ", ".join(names) + " */",
        f"static const float MLP_MEAN[MLP_N_IN] = {{{f(mean)}}};",
        f"static const float MLP_STD[MLP_N_IN] = {{{f(std)}}};", "",
        f"/* {len(blob)} bytes */",
        c_array("g_nasim_mlp_tflite", blob),
        f"const unsigned int g_nasim_mlp_tflite_len = {len(blob)};", "",
        "/* parity: raw feature vectors (test days) and the int8 output of the PC interpreter */",
        "static const float MLP_PARITY_X[MLP_N_PARITY][MLP_N_IN] = {",
        ",\n".join("  {" + f(r) + "}" for r in pick), "};",
        "static const int8_t MLP_PARITY_Q[MLP_N_PARITY] = {" + ", ".join(map(str, exp)) + "};", ""]
    HDR.parent.mkdir(parents=True, exist_ok=True)
    HDR.write_text("\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="*", default=[config.EXPORT_SEED])
    ap.add_argument("--base", action="store_true", help="base variant instead of hard")
    a = ap.parse_args()
    hard = not a.base if config.EXPORT_VARIANT == "hard" else False
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    for s in a.seeds:
        res, art = run_seed(s, hard)
        results.append(res)
        if s == config.EXPORT_SEED:
            blob, runner, mean, std, names, X, _ = art
            (OUT / "nasim_mlp_int8.tflite").write_bytes(blob)
            write_header(blob, runner, mean, std, names,
                         res["val"]["MLP int8 (on-board)"]["p_threshold"], X, s, hard)
            print(f"wrote {HDR} ({len(blob)} B model)")
    (OUT / "report.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()

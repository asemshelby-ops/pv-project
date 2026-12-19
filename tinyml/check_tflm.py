"""PC check of firmware/tinyml_nasim/nasim_mlp_model.h with the real TensorFlow Lite Micro
runtime (pip package tflite-micro: the same C++ kernels the ESP32 library compiles).

    python -m tinyml.check_tflm

Reads the header exactly as the sketch sees it (model bytes, scaling, parity vectors),
runs every parity vector through TFLM, and compares the int8 output with the value the
TensorFlow Lite interpreter gave when the header was written. Pass = every output within
1 LSB (the same rule the sketch prints on the board), and every tensor has a single
quantisation scale (per-tensor), which the board's library needs.
"""
import pathlib
import re

import numpy as np

HDR = pathlib.Path("firmware/tinyml_nasim/nasim_mlp_model.h")


def parse(text):
    d = {k: float(v) for k, v in re.findall(r"#define (MLP_\w+) (-?[\d.e+-]+)f?\b", text)}
    arr = lambda name: np.array([float(x.rstrip("f")) for x in re.search(
        name + r"\[[^\]]*\](?:\[[^\]]*\])? = \{(.*?)\};", text, re.S).group(1)
        .replace("{", " ").replace("}", " ").replace(",", " ").split()])
    blob = bytes(int(b, 16) for b in re.findall(r"0x([0-9a-f]{2})",
                 re.search(r"g_nasim_mlp_tflite\[\] = \{(.*?)\};", text, re.S).group(1)))
    n = int(d["MLP_N_IN"])
    return d, blob, arr("MLP_MEAN"), arr("MLP_STD"), arr("MLP_PARITY_X").reshape(-1, n), \
        arr("MLP_PARITY_Q").astype(int)


def main():
    from tflite_micro.python.tflite_micro import runtime
    d, blob, mean, std, X, Q = parse(HDR.read_text())
    interp = runtime.Interpreter.from_bytes(blob)
    got = []
    for x in X:
        z = (x.astype(np.float32) - mean.astype(np.float32)) / std.astype(np.float32)
        q = np.clip(np.round(z / np.float32(d["MLP_IN_SCALE"])) + d["MLP_IN_ZERO"], -128, 127)
        interp.set_input(q.astype(np.int8)[None, :], 0)
        interp.invoke()
        got.append(int(interp.get_output(0)[0, 0]))
    diff = np.abs(np.array(got) - Q)
    # the ESP32 library (Chirale_TensorFLowLite 2.0.0) ignores per-channel scales in
    # FULLY_CONNECTED: every tensor must have one scale, or the board gives wrong outputs
    import tensorflow as tf
    multi = [t["name"] for t in tf.lite.Interpreter(model_content=blob).get_tensor_details()
             if len(t["quantization_parameters"]["scales"]) > 1]
    if multi:
        print("FAIL: per-channel quantised tensors (not supported on the board):", multi)
    ok = diff.max() <= 1 and not multi
    print(f"TFLM (PC) vs TFLite: {int((diff == 0).sum())}/{len(Q)} identical, "
          f"worst {diff.max()} LSB -> {'PASS' if ok else 'FAIL'}; model {len(blob)} B")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()

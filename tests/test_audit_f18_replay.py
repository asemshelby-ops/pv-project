"""Audit F18 tests: nasim_replay.ino uses exported NASIM_TUNED_P_THRESHOLD, build_all.py
includes hello_nasim and nasim_replay (13 builds), and export/replay.py targets the paper
run (out/paper_demo/seed5, nasim_gbt_nowind.txt, 0.98)."""
import importlib.util
import json
import pathlib
import re

import numpy as np
import pandas as pd
import pytest

from analysis import fake_logger
from data import synth
from export import replay

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_build_all():
    spec = importlib.util.spec_from_file_location("build_all", ROOT / "firmware/build_all.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_nasim_replay_uses_exported_tuned_threshold_not_stale_literal():
    ino = (ROOT / "firmware/nasim_replay/nasim_replay.ino").read_text(encoding="utf-8")
    assert '#include "nasim_tuned.h"' in ino
    assert re.search(r"static const real P_THRESHOLD = NASIM_TUNED_P_THRESHOLD;", ino)
    assert re.search(r"static const int PERSIST = NASIM_GBT_PERSIST;", ino)
    assert "0.995" not in ino
    assert (ROOT / "firmware/nasim_replay/sketch.yaml").exists()
    assert replay.exported_threshold() == pytest.approx(0.98)


def test_build_all_covers_hello_nasim_and_nasim_replay_for_13_targets():
    ba = _load_build_all()
    names = [name for _, name, _ in ba.BUILDS]
    assert len(names) == 17
    assert "rs485_diag" in names
    assert "hello_nasim" in names
    assert "nasim_replay" in names
    assert "tinyml_nasim" in names
    assert ("logger" in names and "logger_pump" in names and "logger_pump_float" in names
            and "logger_wifi" in names and "logger_bucket" in names)
    src = (ROOT / "firmware/build_all.py").read_text(encoding="utf-8")
    assert '"nasim_replay"' in src and "export/c/generated" in src


def test_replay_defaults_to_paper_demo_seed5_and_loads_paper_test_days(tmp_path):
    assert replay.DEFAULT_RUN.as_posix().endswith("out/paper_demo/seed5")
    assert replay.MODEL_FILE == "nasim_gbt_nowind.txt"

    # Build a small synthetic paper-run folder and verify load_paper_run() + compare()
    days, _ = synth.generate(seed=13, n_days=5, hard=False)
    run_dir = tmp_path / "paper_run"
    raw, res = run_dir / "raw", run_dir / "results"
    res.mkdir(parents=True)
    fake_logger.write_logger_files(days, raw)
    (res / "tuned.json").write_text(json.dumps({"nasim_p_threshold": 0.98}), encoding="utf-8")
    (res / "nasim_gbt_nowind.txt").write_text("dummy", encoding="utf-8")

    dates = sorted(days["date"].unique())
    test_day = dates[-1]
    ev = pd.DataFrame([{
        "event_id": 1,
        "date_local": test_day,
        "class": "spike",
        "valid": True,
        "cause": "irradiance",
        "origin": "natural",
        "size_C": 3.5,
        "start": f"{test_day} 10:00:00",
        "t_theta": f"{test_day} 10:04:00",
        "end": f"{test_day} 10:08:00",
    }])
    ev.to_csv(res / "events.csv", index=False)

    loaded = replay.load_paper_run(run_dir)
    assert loaded["threshold"] == pytest.approx(0.98)
    assert loaded["model_path"] == res / "nasim_gbt_nowind.txt"
    assert loaded["test_days"] == [test_day]
    tf = loaded["test_frame"]
    assert len(tf) > 0 and (tf["date"] == test_day).all()

    # the button presses of the run, all in the second file (the card refused the first)
    assert loaded["excluded"] is None
    fake_logger.write_markers({d: [("06:10:00", "cleaning start", ""), ("06:20:00", "cleaning end", "")] for d in dates}, raw)
    (raw / "markers.csv").rename(raw / "markers_2.csv")
    assert len(replay.load_paper_run(run_dir)["excluded"]) == len(dates)

    n = len(tf)
    p = np.full(n, 0.1)
    p[:59] = np.nan
    a = np.zeros(n, dtype=bool)
    hit = int(np.flatnonzero(tf["t_local"] == pd.Timestamp(f"{test_day} 10:02:00"))[0])
    a[hit] = True
    us = np.full(n, 150.0)
    cmp = replay.compare(p, a, p, a, us, tf, loaded["test_events"], loaded["excluded"])
    assert cmp["alarm_mismatches"] == 0
    assert cmp["event_python"]["F1"] == pytest.approx(1.0)
    assert cmp["event_esp32"]["F1"] == pytest.approx(1.0)

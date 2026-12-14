"""twin/pvlib_baseline.py: the independent pvlib baseline next to the twin."""
import numpy as np
import pytest

import config
from tests.test_twin_fit import _hidden_days
from twin import electrical, params, pvlib_baseline as pb, thermal

P = params.load(None, None)
M = pb.fit_module()


def test_fit_passes_through_the_seller_listing_and_has_the_assumed_gamma():
    assert M["p_stc"] == pytest.approx(18.0 * 5.55, abs=0.05)
    assert M["gamma"] == pytest.approx(config.GAMMA_LIT, abs=2e-5)
    assert M["I_L_ref"] == pytest.approx(5.88, abs=0.01)
    assert -0.0045 < M["beta_voc_rel"] < -0.0025


@pytest.mark.parametrize("gamma", [-0.0030, -0.0050])
def test_the_sensitivity_bounds_of_gamma_can_be_fitted(gamma):
    assert pb.fit_module(gamma)["gamma"] == pytest.approx(gamma, abs=2e-5)


def test_pvlib_and_twin_agree_at_stc_and_differ_by_their_gamma_when_hot():
    assert float(pb.pmp_desoto(M, 1000, 25)) == pytest.approx(
        float(electrical.module_mpp(P, 1000, 25)[0]), abs=0.05)
    hot_pvlib = float(pb.pmp_desoto(M, 1000, 65))
    hot_twin = float(electrical.module_mpp(P, 1000, 65)[0])
    # the twin's placeholder parameters carry a steeper coefficient than config.GAMMA_LIT
    assert electrical.gamma_pmp(P) < config.GAMMA_LIT
    assert 1.5 < hot_pvlib - hot_twin < 3.5
    # with the twin's own gamma the two single-diode models agree
    same = pb.fit_module(electrical.gamma_pmp(P))
    assert float(pb.pmp_desoto(same, 1000, 65)) == pytest.approx(hot_twin, abs=0.15)
    assert float(pb.pmp_desoto(same, 400, 45)) == pytest.approx(
        float(electrical.module_mpp(P, 400, 45)[0]), abs=0.15)


def test_pvwatts_is_the_linear_formula():
    assert float(pb.pmp_pvwatts(800, 45)) == pytest.approx(99.9 * 0.8 * (1 - 0.004 * 20))


def test_faiman_steady_state_is_the_twins_and_sapm_is_a_second_opinion():
    f, s = pb.t_steady(900.0, 30.0, 1.5)
    assert float(f) == pytest.approx(float(thermal.steady_state(P, 900.0, 30.0, 1.5)), abs=1e-9)
    assert 1.0 < float(f) - float(s) < 5.0


def test_lag_smooths_a_step_and_keeps_a_constant():
    import pandas as pd
    t = pd.date_range("2026-12-15 09:00", periods=360, freq="10s", tz="UTC")
    wind = np.full(360, 1.5)
    assert np.allclose(pb.with_lag(t, np.full(360, 50.0), wind), 50.0)
    step = np.where(np.arange(360) < 120, 40.0, 50.0)
    out = pb.with_lag(t, step, wind)
    assert 40.0 < out[150] < 50.0 and out[-1] == pytest.approx(50.0, abs=0.01)
    assert np.all(np.diff(out[120:]) >= -1e-9)


def test_replay_on_a_table_made_by_the_twin(tmp_path):
    frame = _hidden_days(P, True)
    table, has_wind = pb.replay(frame, M)
    stats, days = pb.summarise(table)
    assert has_wind and len(days) == 3
    # same Faiman coefficients, a different lag model: close, not identical
    assert stats["t_pvlib"]["rmse"] < 2.0
    assert abs(stats["t_pvlib"]["bias"]) < 0.5
    out = pb.run(frame, tmp_path, "SYNTHETIC test table", log=lambda *a: None)
    text = (tmp_path / "report.md").read_text()
    assert pb.NOTICE in text and "SYNTHETIC test table" in text and "[ASSUMPTION]" in text
    assert (tmp_path / "rows.csv").exists() and (tmp_path / "example_day.png").exists()
    assert out["has_wind"]

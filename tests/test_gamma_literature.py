"""Literature gamma with a sensitivity range (decision 2026-11-21, docs/paper/02 section 9):
with the fixed ~3 ohm resistor there are no I-V sweeps, so the power cost of a spike is
given at the central literature value and at both bounds of the range."""
import pandas as pd

import config
from analysis import report


def _events():
    return pd.DataFrame({
        "class": ["spike"] * 3, "valid": [True] * 3, "cause": [report.CAUSES[0]] * 3,
        "size_C": [3.0, 3.0, 3.0], "duration_s": [600.0] * 3,
        "max_rate_C_per_min": [0.5] * 3, "dG": [0.0] * 3})


def test_the_literature_values_are_the_decided_ones():
    assert config.GAMMA_LIT == -0.0040
    assert config.GAMMA_LIT_RANGE == (-0.0030, -0.0050)
    lo, hi = config.GAMMA_LIT_RANGE
    assert hi < config.GAMMA_LIT < lo                       # the central value is inside


def test_power_cost_is_given_at_the_central_value_and_both_bounds(tmp_path):
    t = report.table_spikes(_events(), 1, config.GAMMA_LIT, tmp_path,
                            gamma_range=config.GAMMA_LIT_RANGE)
    row = t[t["cause"] == "all"].iloc[0]
    assert row["power cost %, median"] == "1.2"             # 0.40 %/degC x 3 degC
    assert row["power cost %, gamma range"] == "0.9-1.5"    # 0.30 ... 0.50 %/degC x 3 degC


def test_a_measured_gamma_gives_no_range_column(tmp_path):
    t = report.table_spikes(_events(), 1, -0.0042, tmp_path)
    assert "power cost %, gamma range" not in t.columns

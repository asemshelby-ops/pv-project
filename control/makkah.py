"""What NASIM would do on the UQU roof in Makkah: control/sim.py in Makkah climate mode.
SIMULATION ONLY [SIM]: the twin's pump and spray values are [LIT-PLACEHOLDER] until the bucket
test; the detector is the frozen C code (export/c/generated/nasim_model_nowind.c).

Runs Dec, Mar and Jul (16 days each, the existing randomized arms 0/30/50/70/100 %), writes
out/control/makkah/<month>/ (logger day files + ctrl_events.csv). See docs/TWIN_MAKKAH.md.

    python -m control.makkah
"""
import pathlib

from control import sim

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out/control/makkah"
MONTHS = {"Dec": "2026-12-01", "Mar": "2027-03-01", "Jul": "2027-07-01"}


def run_months(n_days=16, out=OUT):
    """{month: (Result, folder)} for the three months, same seeds as the generic run."""
    res = {}
    for name, start in MONTHS.items():
        r = sim.run(sim.Scenario(n_days=n_days, makkah=True, start=start))
        res[name] = (r, r.write(pathlib.Path(out) / name))
    return res


def main():
    for name, (r, folder) in run_months().items():
        started = (r.events["event_id"] != "").sum()
        print(f"# [SIM] {name}: {len(r.truth)} injected spikes, {started} events -> {folder}")


if __name__ == "__main__":
    main()

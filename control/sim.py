"""Control-loop simulation on the PC (step 5). SYNTHETIC: every number here is simulation.

The plant is the digital twin's ONE module (twin/thermal.py lumped Faiman model, twin/spray.py
spray cooling, evaporation and pump curve; all twin parameters are [LIT-PLACEHOLDER]). On it
runs the firmware's OWN C code, compiled on the PC, not a Python copy:
    NASIM-GBT detector   export/c/nasim.c + export/c/generated/nasim_model_nowind.c (trained
                         on synthetic data), fed 10 s rows as on the board
    pump protection      firmware/libraries/PvDaq/src/pv_pump_logic.c (soft start, trips)
    controller           firmware/libraries/PvDaq/src/pv_ctrl_logic.c (arms, gates, events,
                         the /ctrl_events.csv line)
Spikes are injected as in the team simulation (CLAUDE.md): a wind lull (2 -> 0.8 m/s for
20 min). Controlled spikes: a shade cloth over the module AND the PYR20 for 20 min (G x 0.8)
with a marker press, the rise when it comes off is the spike. Faults are injected on purpose
(scenario): a pump over-current, a low battery, a board reboot in the middle of an event.

Three values differ from the firmware's assumed ones, so that the 30 % arm can run at all:
the pump's lowest duty (0.30 instead of the assumed 0.50), its dry-run current (0.10 A
instead of 0.20 A: the twin's pump draws 0.17 A at 30 %) and the twin's pump curve, extended
linearly from its 50 % point down to 30 %. The simulation therefore stands for the case
"the bucket test found that the pump runs at 30 %". [SIM ASSUMPTION]

Makkah climate mode (Scenario(makkah=True, start=...), default OFF = config.MAKKAH_CLIMATE):
monthly midday ambient and wind means and a lull rate from PVGIS tables; see docs/TWIN_MAKKAH.md.

    python -m control.sim        16 synthetic days: prints the events table, writes
                                 out/control/sim/ (logger day files CSV v5 + ctrl_events.csv)
"""
import ctypes
import dataclasses
import datetime as dt
import pathlib
import subprocess
import tempfile

import numpy as np
import pandas as pd

import config
from analysis import fake_logger
from control import clib
from data import synth
from data.schema import CTRL_EVENTS_COLUMNS
from twin import electrical, spray, thermal
from twin import params as twin_params

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out/control/sim"
C_DIR = ROOT / "export/c"
LABEL = "SYNTHETIC (control/sim.py: twin plant + firmware C code; not measured)"

DT_ROW_S = 10
UTC_OFFSET_S = 3 * 3600
START_LOCAL = "2026-12-01"            # first simulated day (local date)
FLOW_PPL_SIM = 5000.0                 # [SIM placeholder] pulses per litre; our YF-S401's is NOT known
T_WATER_C = 30.0                      # [ASSUMPTION] tank water = 30 degC (CLAUDE.md team simulation)
RH_PCT = 20.0                         # [ASSUMPTION] hot-dry afternoon
SENSOR_SD_C = 0.05                    # DS18B20 noise in the simulation
BAT_V = 12.8                          # [ASSUMPTION] resting battery voltage
SIM_PUMP = dict(d_min=0.30, i_dry_a=0.10)                # [SIM ASSUMPTION], see the docstring
SIM_CTRL = dict(d_min=0.30)

NASIM_WRAPPER = r"""
#include "nasim.h"
#include "nasim_tuned.h"
void nasim_score_nowind(real *input, real *output);
static gbt_detector_t det;
void sim_nasim_init(void) {
  gbt_init(&det, nasim_score_nowind, 0, 1, NASIM_TUNED_P_THRESHOLD, NASIM_GBT_PERSIST);
}
void sim_nasim_reset(void) { gbt_reset(&det); }
int sim_nasim_update(const double *t5, double ta, double g, int doy, double minute, double *p) {
  sample_t s;
  for (int k = 0; k < N_BACK; k++) s.t_back[k] = t5[k];
  s.ta = ta;
  s.g = g;
  s.wind = NAN;
  s.doy = doy;
  s.minute = minute;
  const int a = gbt_update(&det, &s);
  *p = det.p;
  return a;
}
"""
_NASIM = None


def nasim_lib():
    """The on-board NASIM detector (double precision, no wind) as a shared library."""
    global _NASIM
    if _NASIM is not None:
        return _NASIM
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="nasim_sim_"))
    (tmp / "wrap.c").write_text(NASIM_WRAPPER)
    out = tmp / "nasim_sim.so"
    subprocess.run([clib.find_gcc(), "-std=c99", "-O2", "-shared", "-fPIC",
                    f"-I{C_DIR}", f"-I{C_DIR / 'generated'}", str(C_DIR / "nasim.c"),
                    str(C_DIR / "generated/nasim_model_nowind.c"), str(tmp / "wrap.c"),
                    "-o", str(out), "-lm"], check=True)
    so = ctypes.CDLL(str(out))
    so.sim_nasim_update.argtypes = [ctypes.POINTER(ctypes.c_double), ctypes.c_double,
                                    ctypes.c_double, ctypes.c_int, ctypes.c_double,
                                    ctypes.POINTER(ctypes.c_double)]
    so.sim_nasim_init()
    _NASIM = so
    return so


class Nasim:
    def __init__(self):
        self.so = nasim_lib()
        self.so.sim_nasim_init()

    def reset(self):
        self.so.sim_nasim_reset()

    def update(self, t5, ta, g, doy, minute):
        p = ctypes.c_double()
        arr = (ctypes.c_double * 5)(*t5)
        a = self.so.sim_nasim_update(arr, ta, g, doy, minute, ctypes.byref(p))
        return bool(a), p.value


@dataclasses.dataclass
class Scenario:
    n_days: int = 16
    seed: int = 1
    design_seed: int = 20261201               # the controller's randomization seed
    arms: tuple = (0, 30, 50, 70, 100)
    natural_per_day: int = 6                  # wind lulls
    controlled_per_day: int = 1               # shade-cloth tests with a marker press
    lull_wind: float = 0.8                    # m/s during a lull (base 2 m/s)
    load_mode: str = "controller"             # daily mode, the only one (MAIN 2026-11-22)
    fault_event: int = 14                     # this event's pump draws 2.5 A: over-current
    low_battery: tuple = (5, "11:00", "13:30")  # (day, from, to): bat_V 12.0 V
    reboot_event: int = 24                    # the board resets 20 s into this event
    ctrl: dict = dataclasses.field(default_factory=dict)   # controller overrides (caps...)
    start: str = START_LOCAL                  # first simulated local date
    makkah: bool = config.MAKKAH_CLIMATE      # Makkah monthly climate (config.py, PVGIS tables)


@dataclasses.dataclass
class Result:
    rows: pd.DataFrame                        # one per 10 s, local date/time (schema + control)
    events: pd.DataFrame                      # /ctrl_events.csv as the firmware writes it
    lines: list                               # the same, as text lines
    pump_max: dict                            # event_id -> the highest pump duty during it
    truth: pd.DataFrame                       # injected spikes: day, start, kind
    scenario: Scenario

    def write(self, out=None):
        out = pathlib.Path(out or OUT)
        out.mkdir(parents=True, exist_ok=True)
        for f in out.glob("*.csv"):
            f.unlink()
        fake_logger.write_logger_files(self.rows, out)
        (out / "ctrl_events.csv").write_text("\n".join([clib.events_header(), *self.lines]) + "\n")
        self.truth.to_csv(out / "injected_spikes.csv", index=False)
        return out


def _twin():
    p = twin_params.load()
    curve = [tuple(r) for r in p.pump_curve]
    d0, q0, w0 = curve[0]
    k = 0.30 / d0                               # linear from the first point down to 30 %
    curve = [(0.30, q0 * k, w0 * k)] + curve if d0 > 0.30 else curve
    return p.replace(tag="[SIM ASSUMPTION]", source="control/sim.py", pump_curve=tuple(curve),
                     pump_min_duty=0.30)


def _place(rng, n, lo_s, hi_s, gap_s):
    out = []
    for _ in range(2000):
        if len(out) == n:
            break
        s = rng.uniform(lo_s, hi_s)
        if all(abs(s - o) >= gap_s for o in out):
            out.append(s)
    return sorted(out)


def makkah_lulls_per_day(day):
    """Mean injected lulls per day in Makkah mode: the month's spike-prone hours spread over
    its days, x config.MAKKAH_LULLS_PER_SPIKE_H (one lull per spike-prone hour)."""
    return (config.MAKKAH_SPIKE_PRONE_H[day.month - 1] / day.days_in_month
            * config.MAKKAH_LULLS_PER_SPIKE_H)


def water_c(sc, date):
    """Tank water: 30 degC (team simulation); Makkah mode: the month's midday air mean
    (conservative: a shaded tank does not stay below the midday air for long)."""
    return config.MAKKAH_TA_MIDDAY_C[pd.Timestamp(date).month - 1] if sc.makkah else T_WATER_C


def _weather(rng, date, sc):
    """10 s samples 06:00-18:00 local: in-plane G (clear sky; x0.8 under a shade cloth),
    ambient, wind (2 m/s with noise; lulls), plus the injected spikes.
    Makkah mode: the month's midday ambient mean and wind mean, a Poisson number of lulls in
    proportion to the month's spike-prone hours, each down to 1.5 m/s and starting where the
    clear-sky G >= 700 W/m2 (config.py, all [ASSUMPTION] mappings of the PVGIS tables)."""
    times = pd.date_range(f"{date} 06:00:00", f"{date} 17:59:50", freq="10s", tz=config.TZ)
    n = len(times)
    g = synth.clear_sky_poa(times) * (1 + rng.normal(0, 0.003, n))
    h = 6 + np.arange(n) * DT_ROW_S / 3600
    shape = 7.0 * np.sin(np.pi * (h - 8.0) / 14.0)
    base_ta, base_v, lull_v, n_nat = 27.0, 2.0, sc.lull_wind, sc.natural_per_day
    lo_s, hi_s = 1.5 * 3600, 10.0 * 3600
    if sc.makkah:
        m = times[0].month - 1
        base_ta = config.MAKKAH_TA_MIDDAY_C[m] - shape[(h >= 11) & (h < 15)].mean()
        base_v, lull_v = config.MAKKAH_WIND10_MIDDAY_MS[m], config.MAKKAH_LULL_WIND_MS
        n_nat = int(rng.poisson(makkah_lulls_per_day(times[0])))
        sunny = np.flatnonzero(g >= config.MAKKAH_LULL_MIN_G_WM2) * DT_ROW_S
        lo_s, hi_s = sunny[0], sunny[-1] - 20 * 60
    ta = base_ta + shape + synth.ou_process(rng, n, 0.15, 600)
    wind = base_v + synth.ou_process(rng, n, 0.25, 120)
    rows_20 = 20 * 60 // DT_ROW_S
    starts = _place(rng, n_nat + sc.controlled_per_day, lo_s, hi_s, 50 * 60)
    kinds = ["controlled"] * sc.controlled_per_day + ["natural"] * n_nat
    rng.shuffle(kinds)
    truth, marks = [], []
    for s, kind in zip(starts, kinds):
        k = int(s // DT_ROW_S)
        w = synth.ramp_window(n, k, k + rows_20, 6)
        if kind == "natural":
            wind = wind - w * (base_v - lull_v)
            truth.append((date, times[k], "natural (wind lull)"))
        else:                                   # cloth on for 20 min; the spike comes after it
            g = g * (1 - 0.2 * w)
            marks.append(k)
            truth.append((date, times[k + rows_20], "controlled (shade cloth off)"))
    return times, g, ta, np.clip(wind, 0.3, None), marks, truth


def run(sc=None):
    """The whole scenario. Returns a Result (SYNTHETIC)."""
    sc = sc or Scenario()
    p = _twin()
    rng = np.random.default_rng(sc.seed)
    offsets = rng.normal(0.0, 0.2, 5)
    nasim = Nasim()
    cfg = {**SIM_CTRL, **sc.ctrl}
    ctrl = clib.Controller(sc.arms, seed=sc.design_seed, **cfg)
    pump = clib.Pump(**SIM_PUMP)
    rows, lines, pump_max, truth = [], [], {}, []
    pulses = 0.0
    t0_unix = int(pd.Timestamp(f"{sc.start} 00:00", tz=config.TZ).timestamp())
    rebooted = False

    def line(ev):
        utc = dt.datetime.fromtimestamp(ev.unix_s, dt.timezone.utc).strftime("%Y-%m-%d,%H:%M:%S") \
            if ev.unix_s else ""
        lines.append(clib.event_line(ev, utc, sc.load_mode, FLOW_PPL_SIM))

    dates = pd.date_range(sc.start, periods=sc.n_days, freq="D").strftime("%Y-%m-%d")
    for day, date in enumerate(dates):
        times, g, ta, wind, marks, tr = _weather(rng, date, sc)
        truth += tr
        t_w = water_c(sc, date)
        nasim.reset()                            # a new day starts with empty buffers
        if pump.tripped or ctrl.C.flow_fault:    # the morning check: a person types PUMP RESET
            pump.clear()
            ctrl.clear_fault()
        t_mod = float(thermal.steady_state(p, g[0], ta[0], wind[0]))
        for k, t_local in enumerate(times):
            unix = int(t_local.timestamp())
            now = (unix - t0_unix) * 1000
            if k in marks:
                ctrl.mark(now)
            # the plant from the last row to this one
            busy = ctrl.C.active or pump.P.d > 0 or pump.P.d_req > 0
            if k > 0:
                if busy:
                    for s in range(DT_ROW_S):
                        ms = now - (DT_ROW_S - s - 1) * 1000
                        if pump.P.d < pump.P.d_req:        # soft start: serviced every 20 ms
                            for sub in range(1, 50):
                                pump.service(ms - 1000 + 20 * sub)
                        d = pump.service(ms)
                        q, w_el = spray.pump_point(p, d) if d > 0 else (0.0, 0.0)
                        amps = w_el / BAT_V
                        if ctrl.C.active and ctrl.C.ev.id == sc.fault_event and d > 0 \
                                and ctrl.C.ev.sprayed_ms > 5000:
                            amps = 2.5                         # a blocked hose: over-current
                        if d > 0:
                            pump.reading(ms, amps)
                            d = pump.service(ms)
                            q, w_el = spray.pump_point(p, d) if d > 0 else (0.0, 0.0)
                        k_w, q_ev, _ = spray.cooling(p, t_mod, t_w, q, ta[k - 1], RH_PCT,
                                                     wind[k - 1])
                        t_mod = float(thermal.step(p, t_mod, g[k - 1], ta[k - 1], wind[k - 1],
                                                   1.0, float(k_w), t_w, float(q_ev))[0])
                        pulses += q * FLOW_PPL_SIM / 60.0
                        if ctrl.C.active:
                            eid = ctrl.C.ev.id
                            pump_max[eid] = max(pump_max.get(eid, 0.0), d)
                        done = ctrl.service(ms, d > 0, pump_fault=pump.tripped,
                                            flow_pulses=int(pulses),
                                            pump_w=w_el if d > 0 else 0.0,
                                            pump_v=BAT_V if d > 0 else float("nan"),
                                            pump_i=amps if d > 0 else float("nan"))
                        if done:
                            pump.off(ms)
                            line(done)
                        if (sc.reboot_event and not rebooted and ctrl.C.active
                                and ctrl.C.ev.id == sc.reboot_event
                                and ms - ctrl.C.ev.start_ms >= 20000):
                            rebooted = True                    # the board resets
                            ctrl = clib.Controller.reboot(ctrl.saved, **cfg)
                            pump = clib.Pump(now_ms=ms, **SIM_PUMP)
                            nasim.reset()
                            if ctrl.C.interrupted:
                                line(ctrl.C.cut)
                else:
                    t_mod = float(thermal.step(p, t_mod, g[k - 1], ta[k - 1], wind[k - 1],
                                               float(DT_ROW_S))[0])
                    pump.service(now)
            # this row: sensors, detector, controller
            t5 = [t_mod + o + rng.normal(0, SENSOR_SD_C) for o in offsets]
            ta_m = ta[k] + rng.normal(0, 0.1)
            g_m = max(g[k] * (1 + rng.normal(0, 0.005)), 0.0)
            alarm, score = nasim.update(t5, ta_m, g_m, t_local.day_of_year,
                                        t_local.hour * 60 + t_local.minute + t_local.second / 60)
            bat = BAT_V
            lb_day, lb_from, lb_to = sc.low_battery
            if day == lb_day and lb_from <= t_local.strftime("%H:%M") < lb_to:
                bat = 12.0
            if alarm:
                r, ev = ctrl.alarm(now, score=score, unix_s=unix, g=g_m, bat_v=bat,
                                   pump_fault=pump.tripped, flow_ok=True, flow_pulses=int(pulses))
                if r == clib.STARTED and ctrl.C.duty > 0:
                    pump.request(ctrl.C.duty)
                elif r == clib.SKIPPED:
                    line(ev)
            rows.append(dict(date=t_local.strftime("%Y-%m-%d"), time=t_local.strftime("%H:%M:%S"),
                             **{f"T{j + 1}": round(t5[j], 4) for j in range(5)},
                             T_ambient=round(ta_m, 2), humidity=RH_PCT, irradiance=round(g_m),
                             voltage=np.nan, current=np.nan, power=np.nan, wind=np.nan,
                             p=round(score, 6) if score == score else "", alarm=int(alarm),
                             load_mode=sc.load_mode, bat_V=bat, ctrl_mode="auto",
                             event_id=ctrl.C.ev.id if ctrl.C.active else "",
                             arm=ctrl.C.ev.arm if ctrl.C.active else "",
                             T_module_true=t_mod, _g=g[k]))
        today = rows[-len(times):]                # the module's electrical side, all rows at once
        gg = np.array([r.pop("_g") for r in today])
        tt = np.array([r["T_module_true"] for r in today])
        # LOAD C: the charge controller is not modelled; the module's MPP stands in for the
        # logged power (the analysis does not use it: the gain is gamma-based)
        v, i, pw = np.full(len(gg), np.nan), np.full(len(gg), np.nan), \
            electrical.module_mpp(p, gg, tt)[0]
        for r, a, b, c in zip(today, v, i, pw):
            r.update(voltage=a, current=b, power=round(float(c), 4))
        ms = now                                  # 18:00: an event still running ends on time
        while ctrl.C.active:
            ms += 1000
            d = pump.service(ms)
            p_w = spray.pump_point(p, d)[1] if d > 0 else 0.0
            done = ctrl.service(ms, d > 0, pump_fault=pump.tripped, flow_pulses=int(pulses),
                                pump_w=p_w, pump_v=BAT_V if d > 0 else float("nan"),
                                pump_i=(p_w / BAT_V) if d > 0 else float("nan"))
            pulses += (spray.pump_point(p, d)[0] if d > 0 else 0.0) * FLOW_PPL_SIM / 60.0
            if done:
                pump.off(ms)
                line(done)
    events = pd.DataFrame([dict(zip(CTRL_EVENTS_COLUMNS, l.split(","))) for l in lines],
                          columns=CTRL_EVENTS_COLUMNS)
    tr = pd.DataFrame(truth, columns=["date", "t_local", "kind"])
    return Result(pd.DataFrame(rows), events, lines, pump_max, tr, sc)


def events_table(res, n=None):
    """A short text table of the events file (synthetic)."""
    e = res.events.copy()
    e = e[e["event_id"] != ""] if n is None else e.head(n)
    cols = ["event_id", "date", "time", "origin", "duty_pct", "block", "pos", "score", "G",
            "bat_V", "sprayed_s", "litres", "pump_Wh", "end", "skip"]
    return e[cols].to_string(index=False)


def main():
    res = run()
    out = res.write()
    ev = res.events
    started = ev[ev["event_id"] != ""]
    print(f"# {LABEL}")
    print(f"# design: arms {list(res.scenario.arms)} %, seed {res.scenario.design_seed}; "
          f"{len(started)} events, {int((ev['event_id'] == '').sum())} skipped alarms, "
          f"{len(res.truth)} injected spikes over {res.scenario.n_days} days")
    print("# events per arm (duty %): " + ", ".join(
        f"{d}: {n}" for d, n in started["duty_pct"].astype(int).value_counts().sort_index().items()))
    print("# skipped alarms by reason: " + ", ".join(
        f"{r}: {n}" for r, n in ev.loc[ev["event_id"] == "", "skip"].value_counts().items()))
    print(events_table(res, n=25))
    print(f"# files: {out}")


if __name__ == "__main__":
    main()

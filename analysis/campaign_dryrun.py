"""Campaign 1 readiness dry run: one SYNTHETIC day of logger output, made by the logger's own
C code, pushed through the real pipeline (SCADA ingest + historian + alarms, the pvlib
baseline, the daily report), plus the bad days the field will bring.

    python -m analysis.campaign_dryrun                       every scenario -> out/dryrun
    python -m analysis.campaign_dryrun --scenario stuck85    one scenario
    python -m analysis.campaign_dryrun --make-only           only write the SD-card folders

How the day is made. The rows are NOT formatted in Python. The firmware's row logic and
storage logic (firmware/libraries/PvDaq/src/pv_log_logic.c, pv_store_logic.c) and its
DS18B20 cross-check (pv_probe_logic.c) are compiled on the PC and driven by the fake rig
of firmware/tools/logger_sim.py, row by row, as logger.ino drives them: pvlog_read, then
battery / box temperature / probe check, then pvlog_commit to the fake SD card (and the
LittleFS ring while the card is away). What lands on the fake card (CRLF line ends, the
"# nasim-logger-csv v7" block after every boot, /events.csv, /markers.csv) is written to
disk byte for byte. So the column names, their order, the number formats and the file
rollover at UTC midnight are the firmware's by construction.

What the fake sensors read is a physical toy model [SYNTHETIC, every number an
ASSUMPTION]: clear-sky in-plane irradiance at Makkah for the stand's tilt (pvlib,
data/synth.py) with two passing clouds, a December ambient cycle, a first-order Faiman
module temperature (u0 25, u1 6.84, tau 6.3 min; CLAUDE.md) with a 25-min wind lull at
14:20 (the spike), the PWM charge controller of daily mode (module voltage pinned a little
above the battery, current ~ Isc * G/1000), a 12 V AGM battery and the logger box.
The on-board detector is replaced by a stand-in (p from the 10-min rise, NASIM and
THRESHOLD bits); the real NASIM-GBT is not run here.

Scenarios (one local day each, logged 00:00-24:00 Makkah = 21:00-21:00 UTC):
  good          nothing wrong; the day still crosses UTC midnight at 03:00 local
  missing_hour  power lost 11:30-12:30 local: no rows for an hour, then a new boot
  stuck85       T3 reads the DS18B20 power-on value 85.0 degC for 90 min, and one row
                where the whole 1-Wire bus reads 85.0 (supply dip)
  corrupt       a torn SD write (the store's own torn-append path), a line of 0xFF/NUL
                garbage, a 512-byte block of NULs before a row, a row with a damaged
                date and a row with a damaged number
  midnight      SD card out 23:50-00:20 UTC (rows go through the ring across the file
                rollover) and a watchdog reboot 5 s after UTC midnight

The pipeline is then run on each folder (run_pipeline): live serial ingest with the PC
clock following the data (NO_DATA must fire in a gap), the SD-card copy tailed in chunks
cut at arbitrary bytes, the alarm list, the pvlib baseline and the daily report (PDF),
Telegram OFF. Nothing here is a measurement.
"""
import argparse
import ctypes
import datetime as dt
import importlib.util
import json
import math
import pathlib
import shutil

import numpy as np
import pandas as pd

import config

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("logger_sim", ROOT / "firmware/tools/logger_sim.py")
ls = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ls)

SCENARIOS = ("good", "missing_hour", "stuck85", "corrupt", "midnight")
DATE = "2026-12-22"             # a Campaign 1 day [ASSUMPTION]
N_PROBES = 6                    # T1..T5 back sheet, T6 tank water; T7 not fitted
TAU_S = 6.3 * 60                # thermal time constant (CLAUDE.md, Herteleer et al. 2023)
U0, U1 = 25.0, 6.84             # Faiman, pvlib defaults (CLAUDE.md)
ISC = 5.88                      # seller listing
PROBE_OFFSET_C = (-0.40, 0.20, 0.50, 0.10, -0.30)   # [ASSUMPTION] edge vs centre cells
DS_LSB = 0.0625                 # DS18B20 12-bit step
SENTINEL_C = 85.0               # DS18B20 power-on reset value
TEST_NOTE = "SYNTHETIC dry run (analysis/campaign_dryrun.py), not measurements"


# --- the day's physics ----------------------------------------------------------------------

def physics(date=DATE, seed=1):
    """One local day on the 10 s grid: the values the fake sensors return. SYNTHETIC."""
    from data.synth import clear_sky_poa              # pvlib: slow to import
    rng = np.random.default_rng(seed)
    t_local = pd.date_range(f"{date} 00:00:00", periods=8640, freq="10s", tz=config.TZ)
    h = (t_local.hour + t_local.minute / 60 + t_local.second / 3600).to_numpy()
    g = clear_sky_poa(t_local) * 0.95
    for start, end, depth in ((10.67, 10.87, 0.35), (13.25, 13.33, 0.50)):   # two clouds
        edge = np.clip(np.minimum(h - start, end - h) * 60.0, 0.0, 1.0)      # 1-min edges
        g *= 1.0 - (1.0 - depth) * edge
    g = np.clip(g + rng.normal(0.0, 1.5, g.size) * (g > 5), 0.0, None)
    g[g < 2] = rng.integers(0, 2, int((g < 2).sum()))   # PYR20 night reading 0..1 W/m2
    ta = 24.5 + 5.5 * np.cos(2 * np.pi * (h - 14.5) / 24) + rng.normal(0.0, 0.08, h.size)
    rh = np.clip(55.0 - 25.0 * (ta - 19.0) / 11.0 + rng.normal(0.0, 0.5, h.size), 5, 95)
    wind = np.full(h.size, 2.5) + np.cumsum(rng.normal(0, 0.02, h.size)).clip(-0.8, 0.8)
    lull = (h >= 14.33) & (h < 14.75)
    wind[lull] = 0.6                                      # the spike: a 25-min wind lull
    tm = np.empty(h.size)
    tm[0] = ta[0] - 2.0
    for k in range(1, h.size):
        t_ss = ta[k] + g[k] / (U0 + U1 * wind[k]) - (2.0 if g[k] < 5 else 0.0)  # sky at night
        tm[k] = tm[k - 1] + (t_ss - tm[k - 1]) * (config.DT_S / TAU_S)
    back = [np.round((tm + off + rng.normal(0, 0.04, h.size)) / DS_LSB) * DS_LSB
            for off in PROBE_OFFSET_C]
    tank = np.round((25.0 + 1.5 * np.sin(2 * np.pi * (h - 9) / 24)) / DS_LSB) * DS_LSB
    lit = g > 20
    i = np.where(lit, ISC * g / 1000 * (1 + 0.0005 * (tm - 25)) * 0.97, 0.0)
    i = np.clip(i + rng.normal(0, 0.003, h.size) * lit, 0.0, None)
    charge = np.convolve(np.clip(i / 4.0, 0, 1), np.ones(180) / 180, mode="same")
    bat = 12.45 + 1.05 * charge + rng.normal(0, 0.004, h.size)       # stays below 13.7 V
    v = np.where(lit, bat + 0.35, g / 20.0 * 0.5) + rng.normal(0, 0.004, h.size)
    t_encl = np.round((24.0 + 0.8 * (ta - 19.0) + 8.0 * g / 1000) / 0.25) * 0.25
    return pd.DataFrame({"t_local": t_local, "unix": t_local.as_unit("s").asi8,
                         "h": h, "g": g, "ta": ta, "rh": rh, "wind": wind, "tm": tm,
                         **{f"T{k + 1}": back[k] for k in range(5)}, "T6": tank,
                         "v": v, "i": i, "bat": bat, "t_encl": t_encl})


def detector_standin(day):
    """p and alarm bits in place of the on-board NASIM-GBT (which is not run here): p from
    the 10-min rise of the module temperature, NASIM bit at p >= 0.5 for 2 rows, THRESHOLD
    bit at a rise >= 2.5 degC with irradiance steady within 5 %; 10-min silence after each.
    p is empty outside the detection window (config.DAY_START..DAY_END)."""
    rise = day["tm"] - day["tm"].shift(60)
    dg = (day["g"] - day["g"].shift(60)).abs() / day["g"].clip(lower=1)
    p = 1.0 / (1.0 + np.exp(-(rise - 2.0) * 3.0))
    hhmm = day["t_local"].dt.strftime("%H:%M:%S")
    in_win = ((hhmm >= config.DAY_START) & (hhmm < config.DAY_END) & rise.notna()
              & (day["g"] > 150))
    p = p.where(in_win)
    alarm = np.zeros(len(day), dtype=np.int64)
    quiet = {0: -1, 1: -1}
    above = 0
    for k in range(len(day)):
        above = above + 1 if (p.iloc[k] >= 0.5) else 0
        if above >= 2 and k > quiet[0]:
            alarm[k] |= 1
            quiet[0] = k + 60
        if in_win.iloc[k] and rise.iloc[k] >= 2.5 and dg.iloc[k] < 0.05 and k > quiet[1]:
            alarm[k] |= 2
            quiet[1] = k + 60
    return p.round(6), alarm


# --- the logger, row by row ----------------------------------------------------------------

class Logger:
    """One boot of the board on the fake rig, as logger.ino runs it (rows, events, probe
    check, markers). Logger(rig=old.rig) after a power cut is the next boot: same card,
    same flash, uptime from 5 s again."""

    def __init__(self, rig=None, reason="POWERON (1)"):
        from control import clib
        self.clib = clib
        t_rom = [ls.rom(k) for k in range(N_PROBES)] + [None] * (ls.N_T - N_PROBES)
        self.sim = ls.Sim(rig=rig or ls.Rig(n_probes=N_PROBES), t_rom=t_rom)
        self.so, self.rig = self.sim.so, self.sim.rig
        self.cso = clib.lib()
        self.probe = clib.ProbeCheck()
        cfg = clib.ProbeCfg(enabled=1, check_s=600, fault_checks=3, dev_max_c=3.0,
                            lsb_c=DS_LSB, median_move_c=0.0625)     # pv_config.h values
        self.cso.probe_init(ctypes.byref(self.probe), ctypes.byref(cfg))
        self._keep = (b"controller", b"off")
        self.n = 0
        self.serial = []                 # what the logger prints: rows and '# ' lines
        self.event(b"boot", f"reset={reason}; heap 201344 B".encode())

    def event(self, name, detail):
        self.so.pvlog_event(self.sim.L, name, detail)

    def cycle(self, unix, phys, p=math.nan, alarm=0):
        """One 10 s row at UTC second `unix` with the sensor values of `phys`."""
        rig, so = self.rig, self.so
        rig.ms = ls.BOOT_MS + self.n * ls.PERIOD_MS
        rig.rtc_offset_s = unix - ls.T0_UNIX - self.n * ls.PERIOD_MS // 1000
        rig.g, rig.ta, rig.rh, rig.v, rig.i = phys["g"], phys["ta"], phys["rh"], phys["v"], phys["i"]
        for k in range(N_PROBES):
            rig.probes[ls.rom(k)]["t"] = phys[f"T{k + 1}"]
        row = ls.Row()
        so.pvlog_read(self.sim.L, ctypes.byref(self.sim.io), ctypes.byref(row))
        row.bat_v, row.t_encl = phys["bat"], phys["t_encl"]
        row.load_mode, row.ctrl_mode = self._keep
        t5 = (ctypes.c_float * 5)(*row.t[:5])
        now_s = row.unix_s if row.have_time else row.uptime_ms // 1000
        changed = self.cso.probe_update(ctypes.byref(self.probe), now_s, t5)
        row.probe_flag = self.probe.flags
        for k in range(5):
            for bit, what in ((1 << k, "deviation"), (1 << (k + 5), "stuck")):
                if changed & bit:
                    on = bool(self.probe.flags & bit)
                    self.event(b"probe_fault" if on else b"probe_ok",
                               f"T{k + 1} {what} {'FAULT' if on else 'cleared'} (T={row.t[k]:.2f} C; "
                               f"med={self.probe.last_median:.2f} C)".encode())
        row.p, row.alarm = p, alarm
        n_serial = len(rig.serial)
        line = ctypes.create_string_buffer(400)
        so.pvlog_commit(self.sim.L, self.sim.S, ctypes.byref(self.sim.sio), ctypes.byref(row),
                        line, 400)
        self.serial.append(line.value.decode())
        self.serial += ["# " + s for s in rig.serial[n_serial:]]
        self.n += 1
        return line.value.decode()

    def marker(self, unix, code, meaning):
        ms = self.rig.ms + 137
        when = dt.datetime.fromtimestamp(unix, dt.timezone.utc)
        text = f"{when:%Y-%m-%d},{when:%H:%M:%S}.137,{ms},{code},{meaning}"
        self.sim.marker(text)
        self.serial.append(f"# marker: {text}")


def _local_row(day, hhmmss):
    return int(np.flatnonzero(day["t_local"].dt.strftime("%H:%M:%S") == hhmmss)[0])


def make_day(out, scenario="good", date=DATE, seed=1):
    """Write the fake SD card of one scenario to `out` (byte for byte) and return
    {"folder", "serial" (the logger's serial lines with their UTC second), "truth"}."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; one of {SCENARIOS}")
    out = pathlib.Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    day = physics(date, seed)
    p, alarm = detector_standin(day)
    truth = {"scenario": scenario, "date": date, "rows_expected": len(day), "gaps": []}

    if scenario == "stuck85":                 # T3 at the power-on value, then the whole bus
        a, b = _local_row(day, "12:40:00"), _local_row(day, "14:10:00")
        day.loc[a:b - 1, "T3"] = SENTINEL_C
        c = _local_row(day, "15:02:00")
        for k in range(N_PROBES):
            day.loc[c, f"T{k + 1}"] = SENTINEL_C
        truth.update(stuck_rows=[a, b], bus_glitch_row=c)

    log, serial, power_off = Logger(), [], set()
    if scenario == "missing_hour":
        a, b = _local_row(day, "11:30:00"), _local_row(day, "12:30:00")
        power_off = set(range(a, b))
        truth["gaps"].append([str(day["t_local"][a]), str(day["t_local"][b])])
    card_out, reboot_at, torn_at = set(), None, None
    if scenario == "midnight":
        utc_mid = int(np.flatnonzero(day["t_local"].dt.tz_convert("UTC").dt.strftime("%H:%M:%S")
                                     == "00:00:00")[0])
        card_out = set(range(utc_mid - 60, utc_mid + 120))     # 23:50 .. 00:20 UTC
        reboot_at = utc_mid + 1                                # 00:00:10 UTC row: new boot
    if scenario == "corrupt":
        torn_at = _local_row(day, "09:00:00")
    clean = _local_row(day, "07:05:00")

    for k in range(len(day)):
        if k in power_off:
            continue
        if k == max(power_off, default=-2) + 1 or k == reboot_at:
            rig = log.rig
            rig.card_mounted = False
            serial += log.serial
            log = Logger(rig=rig, reason="TASK_WDT (6)" if k == reboot_at else "POWERON (1)")
        log.rig.card_in = k not in card_out
        if k == torn_at:
            log.rig.card_torn_appends = 1
        phys = day.iloc[k]
        log.cycle(int(phys["unix"]), phys, float(p.iloc[k]), int(alarm[k]))
        if k == clean:
            log.marker(int(phys["unix"]) + 4, 1, "panel_cleaned")
    serial += log.serial
    log.rig.card_in = True
    for _ in range(3):                                   # the card catches up after the day
        log.so.pvstore_service(log.sim.S, ctypes.byref(log.sim.sio))
    for path, data in log.rig.card.items():
        (out / path.lstrip("/")).write_bytes(bytes(data))
    if scenario == "corrupt":
        truth["damaged"] = corrupt_files(out, day)
    (out / "DRYRUN_TRUTH.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    return {"folder": out, "serial": serial, "truth": truth, "day": day}


def corrupt_files(folder, day):
    """Damage the second UTC day file the way SD cards fail. Returns what was done."""
    f = sorted(folder.glob("[0-9]" * 8 + ".csv"))[-1]
    lines = f.read_bytes().split(b"\r\n")
    done = []

    def find(hhmmss_local):
        utc = (pd.Timestamp(f"{DATE} {hhmmss_local}", tz=config.TZ).tz_convert("UTC")
               .strftime("%Y-%m-%d,%H:%M:%S").encode())
        return next(k for k, x in enumerate(lines) if x.startswith(utc))

    k = find("10:00:00")
    lines[k] = bytes([0xFF, 0xFE, 0x00, 0x13]) * 40          # bit rot: not text at all
    done.append("line of 0xFF/NUL bytes in place of the 10:00:00 row")
    k = find("10:30:00")
    lines[k] = b"\x00" * 512 + lines[k]                     # a cluster of NULs, then the row
    done.append("512 NUL bytes in front of the 10:30:00 row")
    k = find("14:00:00")
    lines[k] = lines[k].replace(b"-12-", b"-1\x7f-", 1)    # date damaged
    done.append("damaged date in the 14:00:00 row")
    k = find("14:30:00")
    fields = lines[k].split(b",")
    fields[2] = fields[2][:2] + b"#" + fields[2][3:]         # T1 damaged
    lines[k] = b",".join(fields)
    done.append("damaged T1 value in the 14:30:00 row")
    f.write_bytes(b"\r\n".join(lines))
    return done


# --- the pipeline -------------------------------------------------------------------------------

def _serial_wall(lines, start_unix):
    """(wall second, line) for the serial stream: a row at its own second + 0.4 s; the
    '#' lines with the row before them. Rows without time follow the last one + 10 s."""
    t, out = start_unix, []
    for line in lines:
        f = line.split(",")
        if not line.startswith("#") and len(f) > 2:
            try:
                t = int(pd.Timestamp(f"{f[0]} {f[1]}", tz="UTC").timestamp())
            except ValueError:
                t += 10
        out.append((t + 0.4, line))
    return out


def live_serial(db, serial, start_unix):
    """The day through SerialIngest with the PC clock following the data, and NO_DATA
    checked once per second of wall time as run_serial does. Returns the historian."""
    from scada import historian, ingest
    conn = historian.connect(db)
    historian.set_meta(conn, "mode", "live")
    s = ingest.SerialIngest(conn, "COMDRY")
    wall = start_unix
    for when, line in _serial_wall(serial, start_unix):
        while wall + 1 < when:                     # the read loop idles once a second
            wall += 1
            if int(wall) % 5 == 0:                 # every 5 s is enough to see the alarm
                ingest.alarms.check_no_data(conn, wall)
        wall = when
        s.handle_line(line, wall)
        ingest.alarms.check_no_data(conn, wall)
    conn.commit()
    return conn


def folder_chunks(src, dest, db, chunk=37_123):
    """The SD-card copy growing in chunks cut at arbitrary bytes, polled after each."""
    from scada import historian, ingest
    dest = pathlib.Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    conn = historian.connect(db)
    historian.set_meta(conn, "mode", "live")
    fi = ingest.FolderIngest(conn, dest)
    files = sorted(p for p in pathlib.Path(src).iterdir() if p.suffix == ".csv")
    data = {p.name: p.read_bytes() for p in files}
    pos = dict.fromkeys(data, 0)
    wall = 1.0e9
    while any(pos[n] < len(data[n]) for n in data):
        for n in data:
            if pos[n] < len(data[n]):
                with open(dest / n, "ab") as f:
                    f.write(data[n][pos[n]:pos[n] + chunk])
                pos[n] += chunk
        wall += 30
        fi.poll(wall)
    return conn


def run_pipeline(folder, out, serial, truth):
    """Every stage on one scenario folder; returns a dict of results (never raises for a
    stage: a crash is recorded as that stage's result)."""
    import warnings
    from analysis import daily_report, ingest as a_ingest
    from scada import alarms, historian

    out = pathlib.Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    res = {"scenario": truth["scenario"]}

    def stage(name, fn):
        try:
            res[name] = fn()
        except Exception as e:                    # noqa: BLE001  a crash is a finding
            res[name] = {"CRASH": f"{type(e).__name__}: {e}"}

    start = int(pd.Timestamp(f"{truth['date']} 00:00:00", tz=config.TZ).timestamp())

    def serial_stage():
        conn = live_serial(out / "serial.sqlite", serial, start)
        facts = _historian_facts(conn)
        conn.close()
        return facts

    def folder_stage():
        conn = folder_chunks(folder, out / "sd_copy", out / "folder.sqlite")
        facts = _historian_facts(conn)
        facts["bad_lines"] = sum(json.loads(r[0]).get("bad_lines", 0)
                                 for r in conn.execute("SELECT state_json FROM ingest_files"))
        conn.close()
        return facts

    def analysis_stage():
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            df = a_ingest.read_logger(folder)
        return {"rows": len(df), "attrs": {k: int(v) for k, v in df.attrs.items()},
                "T_max": float(df[["T1", "T2", "T3", "T4", "T5"]].max().max()),
                "warnings": [str(x.message)[:120] for x in w]}

    def pvlib_stage():
        from twin import pvlib_baseline
        df = a_ingest.read_logger(folder)
        s = pvlib_baseline.run(df, out / "pvlib", f"SYNTHETIC dry run {truth['scenario']}",
                               log=lambda *_: None)
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items()
                if not isinstance(v, (dict, list))}

    def report_stage(db=None):
        (folder / "SCADA_FOLDER.txt").write_text(TEST_NOTE + "\n", encoding="utf-8")
        try:
            summary, day_dir = daily_report.run(data=None if db else folder, db=db,
                                                date=truth["date"], out=out / "daily",
                                                telegram=False, log=lambda *_: None)
        finally:
            (folder / "SCADA_FOLDER.txt").unlink()
        return {"verdict": summary["verdict"], "pdf": (day_dir / f"NASIM_daily_{truth['date']}.pdf").exists(),
                "complete": summary.get("completeness", {}).get("share"),
                "checks": {c["name"]: c["status"] for c in summary.get("checks", [])},
                "detector": summary.get("detector"),
                "spikes": {k: summary["spikes"].get(k) for k in ("spikes", "by_cause",
                                                                    "onboard_alarms")}}

    stage("scada_serial", serial_stage)
    stage("scada_folder", folder_stage)
    stage("analysis_ingest", analysis_stage)
    stage("pvlib_baseline", pvlib_stage)
    stage("daily_report_folder", report_stage)
    stage("daily_report_historian", lambda: report_stage(out / "folder.sqlite"))
    (out / "results.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    return res


def _historian_facts(conn):
    from scada import alarms
    n = conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
    tmax = conn.execute("SELECT MAX(T1), MAX(T2), MAX(T3), MAX(T4), MAX(T5) FROM samples").fetchone()
    raised = [(a["code"], a["detail"][:80]) for a in alarms.list_alarms(conn, "all", 500)]
    return {"samples": n,
            "unplaced": conn.execute("SELECT COUNT(*) FROM unplaced_rows").fetchone()[0],
            "events": conn.execute("SELECT COUNT(*) FROM logger_events").fetchone()[0],
            "markers": conn.execute("SELECT COUNT(*) FROM markers").fetchone()[0],
            "T_back_max": max(x for x in tmax if x is not None) if any(tmax) else None,
            "alarms": sorted({c for c, _ in raised}),
            "alarm_detail": raised[:30]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", choices=SCENARIOS, action="append")
    ap.add_argument("--out", default="out/dryrun")
    ap.add_argument("--make-only", action="store_true")
    a = ap.parse_args(argv)
    out = pathlib.Path(a.out)
    allres = {}
    for sc in a.scenario or SCENARIOS:
        made = make_day(out / sc / "sd_card", sc)
        print(f"{sc}: card written to {made['folder']}")
        if not a.make_only:
            allres[sc] = run_pipeline(made["folder"], out / sc / "pipeline", made["serial"],
                                      made["truth"])
            print(json.dumps(allres[sc], indent=1, default=str)[:4000])
    if allres:
        (out / "results.json").write_text(json.dumps(allres, indent=1, default=str),
                                          encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

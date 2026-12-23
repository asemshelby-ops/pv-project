"""Read the ESP32 logger's files into tables the analysis code can use.

The logger writes UTC (firmware/logger). Everything downstream works in Makkah local
time, because the detector features (solar geometry) and the day split are local:
  * `date`, `time`      rewritten to LOCAL time (the schema the detect/ code expects)
  * `date_utc`, `time_utc`, `t_utc`   the logger's own timestamps, kept
  * `t_local`           naive local timestamp
  * `segment`           id of the detector run a usable row belongs to (>= 0), else -1.
                        Usable = in the day window, ambient and irradiance present, at
                        least config.MIN_GOOD_PROBES (3) of T1..T5 good (a value, not
                        flagged by probe_flag), time from the RTC. The board applies the
                        same rule (pv_probe_logic.h probe_detector_inputs, 2026-12-21).
                        The skipping rule is the board's (firmware/logger): a row
                        that is not usable, or absent from the file, is skipped and the
                        run goes on; config.DET_RESET_AFTER_FAILS (5) such rows in a row
                        start a new segment, i.e. up to 4 are bridged. A new local day,
                        a restart of the board (uptime_ms falls), or any change of the
                        set of good back-sheet probes (probe flagged, lost, or back)
                        also starts one, so a step in the subset mean never triggers a
                        false alarm. Skipped rows stay at -1, so inside a segment two
                        rows can be up to 50 s apart: the detectors count samples, as on
                        the board.
  * `n_good_probes`     good back-sheet probes on the row (0..5); `probe_degraded` 1 on a
                        usable row with fewer than 5: detector_frame() empties the bad ones,
                        so the detectors use the mean of the rest.
  * `D`, `load_mode`, `sweep_id`, `uptime_ms`, `status`   the five columns the logger
                        appends since 2026-11-12 (docs/paper/07 sec. 7). Files written
                        before that load too; the columns are then empty (NaN / <NA>).
                        Decode `status` with data.schema.decode_status / has_status.
  * `time_source`       "rtc", "estimated" (firmware estimated the row's UTC from the last
                        accepted RTC time + uptime_ms after a failed RTC read, status bit
                        TIME_ESTIMATED), or "uptime" for a row the logger wrote without
                        RTC time: its time is rebuilt from `uptime_ms` and the nearest row
                        of the same boot that has a time (good to about 1 s, the RTC's step).
  * `csv_version`       format of the block the row was read from: 3 = the logger since
                        2026-11-21 evening (bat_V added), 2 = CSV v2 (its blocks start with
                        "# nasim-logger-csv v2"), 1 = the
                        21 columns written from 2026-11-12, 0 = the 16 columns before.
  * `T6`, `T7`, `pyr_mV`, `sens_fail`, `f_T1` ... `f_sd`, `ring_rows`, `ring_dropped`,
    `cycle_ms`          the columns CSV v2 appends (data/schema.py LOGGER_V2_COLUMNS;
                        docs/paper/13-logger-robustness.md). Empty in older files. Decode
                        `sens_fail` with data.schema.decode_sensors / has_sensor_fail.
  * `bat_V`             CSV v3 (2026-11-21): the 12 V battery's voltage (pump INA226 bus).
  * `charge_limited`    1 where bat_V stayed >= config.CHARGE_LIMIT_V for more than
                        config.CHARGE_LIMIT_ROWS rows in a row (a full battery: the PWM
                        controller cuts the module's current and the module heats); else 0,
                        also where bat_V is empty.
Rows whose time cannot be rebuilt (no uptime_ms, or no timed row in the same boot and
file, as in /nodate.csv) cannot be placed on the time axis: they are left out and
COUNTED in `df.attrs["rows_without_time"]`, with a warning. `df.attrs["rows_time_rebuilt"]`
counts the rebuilt ones.
Duplicates: a row that is in the files twice is used once. Identical lines are dropped
first (a flash-ring segment copied to the card twice after a power cut), then any further
row with a timestamp already seen; `df.attrs["rows_duplicate"]` counts both.
A file is read as a sequence of BLOCKS. A block starts at a header line (`date,time,...`),
with the version line before it if there is one; the logger writes such a block at the
top of a new file and again with the first rows after every boot, so one file can hold
blocks of different formats (a firmware update in the middle of a day). A line that does
not have as many fields as its block's header is not a row (a write cut off by a power
loss, a line damaged on the card): it is left out and COUNTED in
`df.attrs["rows_malformed"]`, with a warning.
Raw values are never changed, except for optional per-sensor calibration offsets.
"""
import csv
import io
import pathlib
import re
import warnings

import numpy as np
import pandas as pd

import config
from data.schema import (BACK_SENSORS, DS18B20_SENTINELS_C, FAIL_COUNTER_COLUMNS,
                         LOGGER_EXTRA_COLUMNS,
                         LOGGER_V2_COLUMNS, LOGGER_V3_COLUMNS, LOGGER_V4_COLUMNS,
                         LOGGER_V5_COLUMNS, LOGGER_V6_COLUMNS, LOGGER_V7_COLUMNS,
                         LOGGER_VERSION_PREFIX, PROBE_FLAG_BITS, STATUS_BITS)

REQUIRED = BACK_SENSORS + ["T_ambient", "irradiance"]     # inputs of every detector
ENV_REQUIRED = ["T_ambient", "irradiance"]                # needed on every usable row; of
                                                          # T1..T5, config.MIN_GOOD_PROBES
DS18B20_COLUMNS = BACK_SENSORS + ["T6", "T7"]             # all 7 1-Wire probe columns
PYR20_MIN_WM2 = 0.0                                       # PYR20 physical range: 0..2000 W/m2
PYR20_MAX_WM2 = 2000.0
DAY_FILE = re.compile(r"\d{8}(_[2-9])?\.csv")      # _2 ... _9: card_files()


def card_files(path):
    """Those that exist of a file of the card, /NAME.csv, and its further parts, /NAME_2.csv to /NAME_9.csv. The
    logger goes on in the second one when the card refuses every line for /NAME.csv (pv_store_logic.h, event
    file_bad); after a change of card the files of the new one are numbered on (docs/paper/05 sec. 6)."""
    path = pathlib.Path(path)
    return [f for f in (path, *(path.with_name(f"{path.stem}_{n}.csv") for n in range(2, 10))) if f.exists()]


def _mask_sensor_sentinels(df):
    """Replace DS18B20 hardware sentinels (85.0, -127.0 C) and impossible PYR20 readings
    (< 0 or > 2000 W/m2) with NaN across all CSV versions, before calibration offsets."""
    for c in DS18B20_COLUMNS:
        if c in df.columns:
            vals = df[c].to_numpy(dtype=float, copy=False)
            bad = np.zeros(len(vals), dtype=bool)
            for s in DS18B20_SENTINELS_C:
                bad |= np.isclose(vals, s, rtol=0.0, atol=1e-4)
            if bad.any():
                df.loc[bad, c] = np.nan
    if "irradiance" in df.columns:
        g = df["irradiance"]
        bad_g = (g < PYR20_MIN_WM2) | (g > PYR20_MAX_WM2)
        if bad_g.any():
            df.loc[bad_g, "irradiance"] = np.nan


def read_logger(src, calib=None):
    """src: one logger CSV or a folder of /YYYYMMDD.csv files.
    calib: optional {"T1": offset_C, ...}; the offset is SUBTRACTED from the reading."""
    src = pathlib.Path(src)
    files = sorted(f for f in src.iterdir() if DAY_FILE.fullmatch(f.name)) if src.is_dir() else [src]
    if not files:
        raise FileNotFoundError(f"no logger files in {src}")
    if src.is_dir():
        files += card_files(src / "nodate.csv")    # rows of boots that never had RTC time
    blocks, malformed = [], 0
    for k, f in enumerate(files):
        tables, bad = _read_blocks(f)
        blocks += [t.assign(_file=k) for t in tables]
        malformed += bad
    if not blocks:
        raise ValueError(f"no rows in the logger files of {src}")
    if malformed:
        warnings.warn(f"{malformed} lines in the logger files are not complete rows and are "
                      f"left out (see df.attrs['rows_malformed'])", stacklevel=2)
    raw = pd.concat(blocks, ignore_index=True)
    # A line that is in a file twice, character for character: a flash-ring segment copied
    # to the card twice (power cut between "copied" and "deleted"). Dropped before the times
    # are worked out, so the repeat is not taken for a restart of the board.
    n_raw = len(raw)
    raw = raw.drop_duplicates().reset_index(drop=True)
    repeated = n_raw - len(raw)
    for c in (LOGGER_EXTRA_COLUMNS + LOGGER_V2_COLUMNS + LOGGER_V3_COLUMNS
              + LOGGER_V4_COLUMNS + LOGGER_V5_COLUMNS + LOGGER_V6_COLUMNS
              + LOGGER_V7_COLUMNS):     # older blocks
        if c not in raw:
            raw[c] = np.nan
    t_utc, source = _row_times(raw)
    lost = int(t_utc.isna().sum())
    if lost:
        warnings.warn(f"{lost} logger rows have no usable time and are left out "
                      f"(see df.attrs['rows_without_time'])", stacklevel=2)
    df = raw.assign(t_utc=t_utc, time_source=source)[t_utc.notna()].drop(columns="_file")
    # One row per timestamp: of rows that share a time but differ, the first in the file
    # is kept (the logger writes one row every 10 s, so a second one is not a new sample).
    n_timed = len(df)
    df = df.drop_duplicates("t_utc").sort_values("t_utc").reset_index(drop=True)
    repeated += n_timed - len(df)
    for c in df.columns.difference(["date", "time", "t_utc", "time_source", "load_mode",
                                         "ctrl_mode"]):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ("sweep_id", "uptime_ms", "status", "sens_fail", *FAIL_COUNTER_COLUMNS,
              "ring_rows", "ring_dropped", "cycle_ms", "event_id", "arm", "probe_flag"):
        df[c] = df[c].astype("Int64")              # whole numbers, <NA> where not recorded
    df["csv_version"] = df["csv_version"].astype("int64")
    _mask_sensor_sentinels(df)
    for name, off in (calib or {}).items():
        df[name] = df[name] - off
    df.attrs["rows_without_time"] = lost
    df.attrs["rows_duplicate"] = repeated
    df.attrs["rows_time_rebuilt"] = int((df["time_source"] == "uptime").sum())
    df.attrs["rows_malformed"] = malformed
    df["charge_limited"] = charge_limited(df)

    return localise_and_segment(df)


def localise_and_segment(df):
    """Add the local-time columns and `segment` (module docstring) to a table that has
    t_utc, time_source, uptime_ms, probe_flag and the detector inputs. Shared by
    read_logger and by readers of other stores of the same rows (the SCADA historian:
    analysis/daily_report.py)."""
    local = df["t_utc"].dt.tz_convert(config.TZ)
    df["date_utc"] = df["t_utc"].dt.strftime("%Y-%m-%d")
    df["time_utc"] = df["t_utc"].dt.strftime("%H:%M:%S")
    df["date"], df["time"] = local.dt.strftime("%Y-%m-%d"), local.dt.strftime("%H:%M:%S")
    df["t_local"] = local.dt.tz_localize(None)

    in_window = (df["time"] >= config.DAY_START) & (df["time"] < config.DAY_END)
    good = good_probes(df)
    n_good = good.sum(axis=1)
    df["n_good_probes"] = n_good.astype("int64")
    use = (in_window & (n_good >= config.MIN_GOOD_PROBES)
           & df[ENV_REQUIRED].notna().all(axis=1)
           & df["time_source"].isin(["rtc", "estimated"]))
    df["probe_degraded"] = (use & (n_good < len(BACK_SENSORS))).astype("int64")
    good_mask = _good_probe_mask(good)
    u = df[use]
    u_mask = good_mask[use]
    # rows the detector did not get between two usable rows: unusable ones and absent ones
    skipped = (u["t_utc"].diff().dt.total_seconds() / config.DT_S).round() - 1
    new = (skipped.isna() | (skipped >= config.DET_RESET_AFTER_FAILS)
           | (u["date"] != u["date"].shift())
           | (u["uptime_ms"].astype("float64").diff() < 0)
           | (u_mask != u_mask.shift()))
    df["segment"] = -1
    df.loc[use, "segment"] = new.cumsum() - 1
    return df


def charge_limited(df):
    """1 where bat_V stayed at or above config.CHARGE_LIMIT_V for more than
    config.CHARGE_LIMIT_ROWS consecutive rows (a gap of more than 1.5 row periods ends a
    run), else 0. Empty bat_V counts as below the limit."""
    v = pd.to_numeric(df["bat_V"], errors="coerce")
    high = (v >= config.CHARGE_LIMIT_V).fillna(False)
    gap = df["t_utc"].diff().dt.total_seconds() > 1.5 * config.DT_S
    run = ((high != high.shift()) | gap).cumsum()
    length = high.groupby(run).transform("size")
    return (high & (length > config.CHARGE_LIMIT_ROWS)).astype("int64")


def _read_blocks(path):
    """One logger file -> ([table of text cells per block], number of malformed lines).
    Each table has the columns of its own header and `csv_version`."""
    tables, bad = [], 0
    header, version, announced, lines = None, 0, None, []

    def close():
        if header and lines:
            text = "\n".join([",".join(header)] + lines)
            tables.append(pd.read_csv(io.StringIO(text), dtype=str, quoting=csv.QUOTE_NONE)
                          .assign(csv_version=version))

    for line in pathlib.Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.lstrip("\x00").strip()   # leading NULs: a card cluster after a power cut
        if "\x00" in line:
            bad += 1                         # interior NULs: damaged / spliced line
            continue
        if line.startswith(LOGGER_VERSION_PREFIX):
            digits = line[len(LOGGER_VERSION_PREFIX):].split()
            announced = int(digits[0]) if digits and digits[0].isdigit() else None
        elif not line or line.startswith("#"):
            continue
        elif line.startswith("date,"):                 # a header line: a new block starts
            close()
            header, lines = line.split(","), []
            version = announced if announced is not None else int("status" in header)
            announced = None
        elif header is None or line.count(",") != len(header) - 1:
            bad += 1                                   # cut-off or damaged line: not a row
        else:
            lines.append(line)
    close()
    return tables, bad


def _row_times(raw):
    """UTC time of every row and where it comes from ("rtc" / "estimated" / "uptime" / "none").
    Rows stamped by the firmware from uptime after a failed RTC read carry status bit
    TIME_ESTIMATED and are labelled "estimated". A row without any written time takes it
    from uptime_ms: within one boot (uptime_ms rising, in one file) `time - uptime` is
    constant, so it is copied from the nearest earlier row that has both, else the nearest
    later one."""
    rtc = pd.to_datetime(raw["date"].fillna("") + " " + raw["time"].fillna(""), utc=True,
                         errors="coerce")
    up = pd.to_numeric(raw["uptime_ms"], errors="coerce")
    st = pd.to_numeric(raw["status"], errors="coerce").fillna(0).astype("int64")
    estimated = (st & (1 << STATUS_BITS["TIME_ESTIMATED"])) != 0
    boot = (up.ffill().diff() < 0).groupby(raw["_file"]).cumsum()   # uptime fell = reboot
    # Prefer direct RTC reads as the boot-start anchor; fall back to estimated rows if needed.
    direct_start = rtc.where(~estimated) - pd.to_timedelta(up, unit="ms")
    any_start = rtc - pd.to_timedelta(up, unit="ms")
    boot_start = direct_start.groupby([raw["_file"], boot]).transform(lambda s: s.ffill().bfill())
    boot_start = boot_start.fillna(
        any_start.groupby([raw["_file"], boot]).transform(lambda s: s.ffill().bfill()))
    rebuilt = (boot_start + pd.to_timedelta(up, unit="ms")).dt.round("s")
    t = rtc.fillna(rebuilt)
    source = np.where(rtc.notna(), np.where(estimated, "estimated", "rtc"),
                      np.where(t.notna(), "uptime", "none"))
    return t, source


def good_probes(df):
    """Table of T1..T5: True where the probe gave a value AND the logger's probe cross-check
    does not flag it (probe_flag DEV bit k or STUCK bit k+5). Sentinels (85 / -127 degC) are
    already empty here. Files without probe_flag (CSV v0..v6) only lose empty values."""
    flags = (pd.to_numeric(df["probe_flag"], errors="coerce").fillna(0).astype("int64")
             if "probe_flag" in df.columns else pd.Series(0, index=df.index, dtype="int64"))
    good = df[BACK_SENSORS].notna()
    for k, s in enumerate(BACK_SENSORS):
        bits = (1 << PROBE_FLAG_BITS[f"{s}_DEV"]) | (1 << PROBE_FLAG_BITS[f"{s}_STUCK"])
        good[s] &= (flags & bits) == 0
    return good


def far_off(df):
    """Table of T1..T5: True where the probe is more than config.PROBE_OFF_C from the median of
    the five, between config.DAY_START and config.PROBE_OFF_S after config.DAY_END (so that a
    fault in the last minutes of the day window is seen too)."""
    end = pd.Timestamp(f"1970-01-01 {config.DAY_END}") + pd.Timedelta(seconds=config.PROBE_OFF_S)
    in_day = (df["time"] >= config.DAY_START) & (df["time"] < f"{end:%H:%M:%S}")
    t = df[BACK_SENSORS].where(in_day)
    return t.sub(t.median(axis=1), axis=0).abs() > config.PROBE_OFF_C


def counted_probes(df):
    """Table of T1..T5: True where the probe counts in a report: good on the row (the board's
    rule), and not far_off for config.PROBE_OFF_S or more of that local day. Such a probe is out
    for the whole day: a mean that changes its probes in the middle of a day has a step in it that
    looks like a spike. When that would leave fewer than config.MIN_GOOD_PROBES, none is."""
    out = far_off(df).groupby(df["date"], dropna=False).transform("sum") * config.DT_S >= config.PROBE_OFF_S
    out[(~out).sum(axis=1) < config.MIN_GOOD_PROBES] = False
    return good_probes(df) & ~out


def report_rows(df):
    """`df` as the reports use it: the probes that do not count (counted_probes) emptied and
    `segment` worked out again without them. The board's detectors ran on the rows of `df`."""
    out = df.copy()
    out[BACK_SENSORS] = out[BACK_SENSORS].where(counted_probes(df))
    return localise_and_segment(out)


def module_temp(df):
    """Module temperature of each row for the reports: the mean of the back sensors that count."""
    return df[BACK_SENSORS].where(counted_probes(df)).mean(axis=1)


def drop_probe_flagged(df):
    """Drop rows flagged by the firmware's DS18B20 probe cross-check (probe_flag != 0).
    Older CSV v0..v6 files (missing or <NA> probe_flag) keep every row unchanged."""
    if "probe_flag" not in df.columns:
        return df.reset_index(drop=True)
    ok = df["probe_flag"].fillna(0) == 0
    return df[ok].reset_index(drop=True)


def _good_probe_mask(good):
    """5-bit mask per row from a good_probes() boolean DataFrame: bit k = BACK_SENSORS[k] good."""
    bits = good[BACK_SENSORS].to_numpy(dtype=np.int64)
    weights = np.int64(1) << np.arange(len(BACK_SENSORS), dtype=np.int64)
    return pd.Series((bits * weights).sum(axis=1), index=good.index, dtype="int64")


def detector_frame(df):
    """Only the rows a detector may see, in order. A probe flagged by the logger's
    cross-check is emptied on its rows, so every detector's mean of T1..T5 is the mean of
    the good probes (at least config.MIN_GOOD_PROBES of them: localise_and_segment). Any
    change of the good-probe set starts a new segment so the detectors restart instead of
    seeing a step in the subset mean."""
    frame = df[df["segment"] >= 0].copy()
    good = good_probes(frame)
    frame[BACK_SENSORS] = frame[BACK_SENSORS].where(good)
    if len(frame):
        mask = _good_probe_mask(good)
        same_seg = frame["segment"] == frame["segment"].shift()
        extra = same_seg & (mask != mask.shift())
        if extra.any():
            starts = (frame["segment"] != frame["segment"].shift()) | extra
            frame["segment"] = starts.cumsum() - 1
    return frame.reset_index(drop=True)


def day_quality(df):
    """Per local day: rows in the day window, share of the expected rows, usable rows,
    number of segments (1 = no interruption)."""
    w = df[(df["time"] >= config.DAY_START) & (df["time"] < config.DAY_END)]
    start, end = (pd.Timedelta(x) for x in (config.DAY_START, config.DAY_END))
    expected = int((end - start).total_seconds() / config.DT_S)
    g = w.groupby("date")
    q = pd.DataFrame({"rows": g.size(),
                      "usable_rows": g["segment"].apply(lambda s: int((s >= 0).sum())),
                      "segments": g["segment"].apply(lambda s: s[s >= 0].nunique())})
    q["completeness"] = q["rows"] / expected
    return q.reset_index()


# --- markers and the daily log sheet ----------------------------------------------------

def read_markers(path):
    """/markers.csv and its further parts (date,time,millis[,code,meaning]; UTC with milliseconds). Returns
    (table, number of presses that had no RTC time). `marker` numbers the presses of each LOCAL day
    from 1, as the log sheet does, so a press counts once even if it is there twice (after a restart
    the logger may copy a waiting line to the card again) and a line cut off before its millis is none."""
    lines = [line for f in card_files(path) or [pathlib.Path(path)] for line in        # damage (0x00, not text) ends a line
             re.split("[\r\n\x00\ufffd]", f.read_text(encoding="utf-8", errors="replace"))]
    cells = [[c.strip() for c in line.split(",")] for line in sorted(lines, key=len)]    # there twice: the longest is whole
    m = pd.DataFrame([(c + ["", ""])[:5] for c in cells if len(c) >= 3 and c[2].isdigit()], dtype=str,
                     columns=["date", "time", "millis", "code", "meaning"]).drop_duplicates()
    t = pd.to_datetime(m["date"] + " " + m["time"], utc=True, errors="coerce", format="ISO8601")
    no_time = int(t.isna().sum())
    m = m.assign(t_utc=t)[t.notna()].drop_duplicates("t_utc", keep="last")
    m = m.sort_values("t_utc").reset_index(drop=True)
    local = m["t_utc"].dt.tz_convert(config.TZ)
    m["t_local"] = local.dt.tz_localize(None)
    m["date_local"] = local.dt.strftime("%Y-%m-%d")
    m["marker"] = m.groupby("date_local").cumcount() + 1
    cols = ["t_utc", "t_local", "date_local", "marker"]
    return m[cols + [c for c in ("code", "meaning") if (m[c] != "").any()]], no_time


def join_logsheets(markers, sheet_dir):
    """Attach `event` and `notes` from <sheet_dir>/YYYY-MM-DD.csv (columns
    marker,local_time,event,notes). Returns (table, problems); a day whose sheet is missing, whose
    number of lines differs from the number of presses, or with a time that does not fit its press
    (lines not in the order of the presses) is reported, not guessed."""
    sheet_dir, parts, problems = pathlib.Path(sheet_dir), [], []
    for date, g in markers.groupby("date_local"):
        f = sheet_dir / f"{date}.csv"
        if not f.exists():
            problems.append(f"{date}: {len(g)} marker presses but no log sheet")
            parts.append(g.assign(event=np.nan, notes=np.nan))
            continue
        sheet = pd.read_csv(f, dtype={"local_time": str, "event": str, "notes": str})
        if len(sheet) != len(g):
            problems.append(f"{date}: {len(g)} presses, {len(sheet)} log-sheet lines")
        j = g.merge(sheet[["marker", "local_time", "event", "notes"]], on="marker", how="left")
        parts.append(j.drop(columns="local_time"))
        written = pd.to_datetime(date + " " + j["local_time"], errors="coerce", format="mixed")
        fits = (written - j["t_local"]).abs() <= pd.Timedelta(minutes=config.SHEET_TIME_TOL_MIN)
        off = j[j["local_time"].notna() & ~fits]
        if len(off):
            problems.append(f"{date}: log-sheet times that do not fit their press ("
                            + "; ".join(f"line {n}: sheet {s}, press {t:%H:%M}" for n, s, t in
                                        off[["marker", "local_time", "t_local"]].values)
                            + "). Are the lines in the order of the presses?")
    out = pd.concat(parts, ignore_index=True) if parts else markers.assign(event=[], notes=[])
    out["event"] = (out["event"].astype("string").str.strip().str.lower()
                    .fillna("").astype(object))
    return out, problems


def _pairs(m, first, second):
    """(start, end) for each `first` marker and the next `second` marker of the same day."""
    out = []
    for _, g in m.groupby("date_local"):
        ends = g[g["event"] == second]["t_local"].tolist()
        for t0 in g[g["event"] == first]["t_local"]:
            later = [t for t in ends if t > t0]
            out.append((t0, later[0] if later else None))
    return out


def excluded_windows(m):
    """Periods left out of spike statistics and detector scoring (docs/paper/03 sec. 4)."""
    pad = pd.Timedelta(minutes=config.CLEANING_EXCLUDE_MIN)
    rows = [(a, (b or a + pd.Timedelta(minutes=15)) + pad, "cleaning")
            for a, b in _pairs(m, "cleaning start", "cleaning end")]
    for a, b in _pairs(m, "gamma shade on", "gamma end"):
        rows.append((a, (b or a + pd.Timedelta(minutes=45)) + pad, "gamma run"))
    rows += [(t, t + pad, "maintenance") for t in m[m["event"] == "maintenance"]["t_local"]]
    return pd.DataFrame(rows, columns=["start", "end", "reason"])


def spray_windows(df, lockout_min=15.0, include_manual=True, arm_zero_ok=True):
    """C3 (outcome censoring): return excluded windows covering active spray events plus
    post-spray lockout so detection validation uses only no-spray periods (first weeks +
    0 % arm). Expects a logger DataFrame with `t_local` and optional `event_id`, `arm`,
    `ctrl_mode`."""
    pad = pd.Timedelta(minutes=float(lockout_min))
    rows = []
    if "event_id" in df.columns:
        active = df["event_id"].notna() & (df["event_id"] != 0)
        if arm_zero_ok and "arm" in df.columns:
            active = active & (df["arm"].fillna(-1) > 0)
        if active.any():
            for _, g in df.loc[active].groupby("event_id", sort=True):
                rows.append((g["t_local"].iloc[0], g["t_local"].iloc[-1] + pad, "spray"))
    if include_manual and "ctrl_mode" in df.columns:
        man = df["ctrl_mode"] == "manual"
        if man.any():
            grp = (man != man.shift()).cumsum()
            for _, g in df.loc[man].groupby(grp, sort=True):
                rows.append((g["t_local"].iloc[0], g["t_local"].iloc[-1] + pad, "manual_spray"))
    return pd.DataFrame(rows, columns=["start", "end", "reason"])


def controlled_tests(m):
    """Controlled spike tests: the rise is expected after `mesh off` and during a windbreak."""
    rows = [(a, b, "ctl_mesh") for a, b in _pairs(m, "mesh on", "mesh off") if b is not None]
    rows += [(a, b, "ctl_windbreak")
             for a, b in _pairs(m, "windbreak on", "windbreak off") if b is not None]
    rows += [(t, t, "negative_control")
             for t in m[m["event"] == "negative control"]["t_local"]]
    return pd.DataFrame(rows, columns=["on", "off", "origin"])

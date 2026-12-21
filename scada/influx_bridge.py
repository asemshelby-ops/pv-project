"""Bridge: copy the SCADA historian (SQLite) into InfluxDB, so Grafana can chart it.

    python -m scada.influx_bridge                         live historian -> bucket "nasim"
    python -m scada.influx_bridge --db out/scada/replay.sqlite   replay -> bucket "nasim_replay"
    python -m scada.influx_bridge --once                  copy what is there now, then stop

Where it sits (docs/scada/grafana.md):

    logger (unchanged) -> SD copy / serial -> scada.run -> historian.sqlite
                                                               |  read-only
                                                  scada.influx_bridge (this file)
                                                               |  HTTP line protocol
                                                     InfluxDB 2.x  ->  Grafana

Rules, the same as for the rest of the SCADA layer:
- It only READS the historian (SQLite opened read-only). It never writes to the
  historian, the logger or its serial port.
- Live and replay never mix: a historian whose meta "mode" is "replay" is written to the
  replay bucket, a live one to the live bucket; the bridge refuses any other pairing.
- Writing a point twice is harmless: InfluxDB keeps one point per measurement, tag set
  and timestamp, so a restart may simply copy everything again.

Connection settings: --url/--org/--token, or the file scada/influx.local.json
({"url": ..., "org": ..., "token": ...}; ignored by git), or the environment variables
INFLUX_URL, INFLUX_ORG, INFLUX_TOKEN. The token is never printed.

What it writes (measurement: fields; tags):
  pv            every historian sample: all analog columns, the integer columns, the
                derived T_module (mean of the good T1..T5, model.t_module) and dT_module_ambient, one 0/1 field per
                on-board detector (alm_NASIM, alm_THRESHOLD, alm_CUSUM), load_mode
                (string); tags mode, time_source.
  alarm_event   alarm_journal RAISED / CLEARED / ACKED; tags mode, code, event.
  marker        markers.csv button presses and LOAD marks; tag mode.
  logger_event  events.csv / "# event:" lines (boot, sensor_fail, ...); tags mode, event.
Times are the DATA times (UTC), as in the historian, never the PC clock, except for an
ACKED journal entry, which has no data time and uses the moment it was acknowledged.
"""
import argparse
import json
import math
import os
import pathlib
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from data.schema import ALARM_BITS
from scada import model

CONFIG_FILE = "scada/influx.local.json"
DEFAULT_DB = "out/scada/historian.sqlite"
BUCKETS = {"live": "nasim", "replay": "nasim_replay"}
BATCH = 5000
BACK_SENSORS = ["T1", "T2", "T3", "T4", "T5"]


# --- line protocol -------------------------------------------------------------------------

def _esc_tag(value):
    """Tag keys and values: escape comma, equals sign and space."""
    return (str(value).replace("\\", "\\\\").replace(",", r"\,")
            .replace("=", r"\=").replace(" ", r"\ "))


def _esc_str(value):
    """String field values: double quotes around, escape backslash and double quote."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _field(key, value):
    """One key=value pair, or None for a value that is missing (None, NaN)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return f"{_esc_tag(key)}={'true' if value else 'false'}"
    if isinstance(value, int):
        return f"{_esc_tag(key)}={value}i"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return f"{_esc_tag(key)}={value!r}"
    return f"{_esc_tag(key)}={_esc_str(value)}"


def line(measurement, tags, fields, t_seconds):
    """One line of line protocol at second precision, or None if no field has a value."""
    parts = [p for p in (_field(k, v) for k, v in fields.items()) if p is not None]
    if not parts or t_seconds is None:
        return None
    tag_txt = "".join(f",{_esc_tag(k)}={_esc_tag(v)}" for k, v in sorted(tags.items())
                      if v not in (None, ""))
    return f"{_esc_tag(measurement)}{tag_txt} {','.join(parts)} {int(t_seconds)}"


# --- historian rows -> lines -----------------------------------------------------------------

def sample_line(row, mode):
    """The pv line of one historian sample (a dict of its columns)."""
    fields = {}
    for c in model.REAL_COLUMNS:
        v = row.get(c)
        fields[c] = None if v is None else float(v)
    for c in model.INT_COLUMNS:
        v = row.get(c)
        fields[c] = None if v is None else int(v)
    tm = model.t_module({s: (None if row.get(s) is None or math.isnan(float(row[s]))
                             else float(row[s])) for s in BACK_SENSORS}
                        | {"probe_flag": row.get("probe_flag")})
    if tm is not None:                     # the good probes only, as the HMI tile
        fields["T_module"] = tm
        amb = row.get("T_ambient")
        if amb is not None and not math.isnan(float(amb)):
            fields["dT_module_ambient"] = fields["T_module"] - float(amb)
    alarm = row.get("alarm")
    if alarm is not None:
        for name, bit in ALARM_BITS.items():
            fields[f"alm_{name}"] = int(alarm) >> bit & 1
    if row.get("load_mode"):
        fields["load_mode"] = row["load_mode"]
    tags = {"mode": mode, "time_source": row.get("time_source")}
    return line("pv", tags, fields, row["t_utc"])


def journal_line(row, mode):
    t = row["t_data"] if row["t_data"] is not None else row["t_wall"]
    fields = {"detail": row["detail"] or "", "alarm_id": int(row["alarm_id"]),
              "priority": None if row.get("priority") is None else int(row["priority"]),
              "text": row.get("text") or ""}
    return line("alarm_event", {"mode": mode, "code": row["code"], "event": row["event"]},
                fields, t)


def marker_line(row, mode):
    if row["t_utc_ms"] is None:
        return None                   # pressed without RTC time: not on the time axis
    return line("marker", {"mode": mode},
                {"note": row["note"] or "button", "millis": int(row["millis"])},
                row["t_utc_ms"] / 1000.0)


def event_line(row, mode):
    if row["t_utc"] is None:
        return None
    return line("logger_event", {"mode": mode, "event": row["event"]},
                {"detail": row["detail"] or "", "uptime_ms": row["uptime_ms"]}, row["t_utc"])


# --- reading the historian -------------------------------------------------------------------

def open_readonly(path):
    path = pathlib.Path(path)
    if not path.exists():
        raise FileNotFoundError(f"{path}: no historian yet (start scada.run first)")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def historian_mode(conn):
    try:
        r = conn.execute("SELECT value FROM meta WHERE key = 'mode'").fetchone()
    except sqlite3.OperationalError:
        return None
    return r["value"] if r else None


class Cursor:
    """How far each table has been copied. samples: by ingested_wall (PC time of arrival,
    so a row that arrives late with an old data time is still copied); the other tables
    by their id. Kept in memory only: after a restart everything is copied again, which
    InfluxDB stores once."""

    def __init__(self):
        self.wall, self.t = -1.0, -1          # last copied sample: (ingested_wall, t_utc)
        self.ids = {"alarm_journal": 0, "markers": 0, "logger_events": 0}

    def reset(self):
        self.__init__()


def read_new(conn, cur, limit=None):
    """(lines, new cursor values, rows read) of rows not copied yet. Lines are built here; the cursor
    moves only after a successful write (see Bridge.step)."""
    limit = limit or BATCH
    lines, nxt = [], {"wall": cur.wall, "t": cur.t, **cur.ids}
    mode = historian_mode(conn) or "live"
    # samples in (ingested_wall, t_utc) order: one ingest batch stores many rows with the
    # same wall time, so the wall time alone cannot say where the last copy stopped
    rows = conn.execute("SELECT * FROM samples WHERE ingested_wall > ? OR "
                        "(ingested_wall = ? AND t_utc > ?) ORDER BY ingested_wall, t_utc "
                        "LIMIT ?", (cur.wall, cur.wall, cur.t, limit)).fetchall()
    for r in rows:
        ln = sample_line(dict(r), mode)
        if ln:
            lines.append(ln)
    if rows:
        nxt["wall"], nxt["t"] = rows[-1]["ingested_wall"], rows[-1]["t_utc"]
    n_rows = len(rows)
    q = {"alarm_journal": "SELECT j.*, a.priority, a.text FROM alarm_journal j "
                          "LEFT JOIN alarms a ON a.id = j.alarm_id WHERE j.id > ? "
                          "ORDER BY j.id LIMIT ?",
         "markers": "SELECT * FROM markers WHERE id > ? ORDER BY id LIMIT ?",
         "logger_events": "SELECT * FROM logger_events WHERE id > ? ORDER BY id LIMIT ?"}
    make = {"alarm_journal": journal_line, "markers": marker_line,
            "logger_events": event_line}
    for table, sql in q.items():
        rows = conn.execute(sql, (cur.ids[table], limit)).fetchall()
        for r in rows:
            ln = make[table](dict(r), mode)
            if ln:
                lines.append(ln)
        if rows:
            nxt[table] = rows[-1]["id"]
        n_rows += len(rows)
    return lines, nxt, n_rows


def shrank(conn, cur):
    """True if the historian was emptied since the last copy (a replay restarts with a
    new file): its newest ids are below the cursor."""
    for table in cur.ids:
        top = conn.execute(f"SELECT ifnull(max(id), 0) FROM {table}").fetchone()[0]
        if top < cur.ids[table]:
            return True
    top = conn.execute("SELECT ifnull(max(ingested_wall), -1) FROM samples").fetchone()[0]
    return cur.wall > 0 and top < cur.wall - 1e-6 and \
        conn.execute("SELECT count(*) FROM samples").fetchone()[0] == 0


# --- InfluxDB --------------------------------------------------------------------------------

class InfluxWriter:
    def __init__(self, url, org, bucket, token, timeout=15):
        self.endpoint = (url.rstrip("/") + "/api/v2/write?" + urllib.parse.urlencode(
            {"org": org, "bucket": bucket, "precision": "s"}))
        self.token, self.timeout = token, timeout

    def write(self, lines):
        if not lines:
            return
        body = ("\n".join(lines) + "\n").encode("utf-8")
        req = urllib.request.Request(self.endpoint, data=body, method="POST", headers={
            "Authorization": f"Token {self.token}",
            "Content-Type": "text/plain; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status not in (200, 204):
                    raise RuntimeError(f"InfluxDB answered {resp.status}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"InfluxDB answered {e.code}: {detail}") from None


# --- the loop --------------------------------------------------------------------------------

class Bridge:
    def __init__(self, db_path, writer_for, expect_bucket=None,
                 log=lambda msg: print(msg, flush=True)):
        self.db_path, self.writer_for, self.log = db_path, writer_for, log
        self.expect_bucket = expect_bucket
        self.cur = Cursor()
        self.copied = 0

    def step(self):
        """Copy one batch. Returns the number of historian rows read (0 = nothing new)."""
        conn = open_readonly(self.db_path)
        try:
            mode = historian_mode(conn) or "live"
            if mode not in BUCKETS:
                raise SystemExit(f"historian mode {mode!r} unknown: nothing copied")
            bucket = BUCKETS[mode]
            if self.expect_bucket and self.expect_bucket != bucket:
                raise SystemExit(f"{self.db_path} is a '{mode}' historian; it goes to bucket "
                                 f"'{bucket}', not '{self.expect_bucket}'. Nothing copied.")
            if shrank(conn, self.cur):
                self.log("historian was emptied (new replay): copying from the start")
                self.cur.reset()
            lines, nxt, n = read_new(conn, self.cur)
        finally:
            conn.close()
        if n:
            self.writer_for(bucket).write(lines)   # lines may be fewer than rows (no time)
            self.cur.wall, self.cur.t = nxt["wall"], nxt["t"]
            for t in self.cur.ids:
                self.cur.ids[t] = nxt[t]
            self.copied += n
        return n

    def run(self, poll=2.0, once=False, stop=None):
        backoff = poll
        while stop is None or not stop.is_set():
            try:
                n = self.step()
                backoff = poll
                if n:
                    self.log(f"copied {n} rows (total {self.copied})")
                    continue                      # more may be waiting: no sleep
                if once:
                    return self.copied
            except (OSError, RuntimeError, sqlite3.Error) as e:
                if once:
                    raise
                self.log(f"not copied, retry in {backoff:.0f} s: {e}")
                backoff = min(backoff * 2, 60)
            time.sleep(backoff)
        return self.copied


def load_settings(args):
    cfg = {}
    p = pathlib.Path(args.config)
    if p.exists():
        cfg = json.loads(p.read_text(encoding="utf-8"))
    get = lambda key, env, default=None: (getattr(args, key) or os.environ.get(env)
                                          or cfg.get(key) or default)
    url = get("url", "INFLUX_URL", "http://127.0.0.1:8086")
    org = get("org", "INFLUX_ORG", "nasim")
    token = get("token", "INFLUX_TOKEN")
    if not token:
        raise SystemExit(f"no InfluxDB token: put it in {args.config} (see "
                         f"docs/scada/grafana.md) or in the environment variable INFLUX_TOKEN")
    return url, org, token


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default=DEFAULT_DB, help="historian file (default: live)")
    ap.add_argument("--url"), ap.add_argument("--org"), ap.add_argument("--token")
    ap.add_argument("--bucket", help="refuse to run unless the historian's mode maps to "
                                     "this bucket (safety check)")
    ap.add_argument("--config", default=CONFIG_FILE)
    ap.add_argument("--poll", type=float, default=2.0, help="seconds between checks")
    ap.add_argument("--once", action="store_true", help="copy what is there, then stop")
    ap.add_argument("--wait", action="store_true",
                    help="wait for the historian file to appear instead of stopping")
    args = ap.parse_args(argv)
    url, org, token = load_settings(args)
    while args.wait and not pathlib.Path(args.db).exists():
        time.sleep(2)
    bridge = Bridge(args.db, lambda b: InfluxWriter(url, org, b, token),
                    expect_bucket=args.bucket)
    print(f"influx_bridge: {args.db} -> {url} (org {org}); Ctrl+C to stop", flush=True)
    try:
        n = bridge.run(poll=args.poll, once=args.once)
    except KeyboardInterrupt:
        n = bridge.copied
    print(f"influx_bridge: {n} rows copied", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

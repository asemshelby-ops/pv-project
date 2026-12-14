# Ignition Gateway Timer Script (Jython 2.7) - NASIM tags from the PV SCADA's JSON API.
# docs/scada/ignition.md, step 4.
#
# Paste the body below into: Designer -> Project -> Gateway Events -> Timer -> Add
#   name: nasim_poll, delay: 10000 ms, fixed rate, dedicated thread.
# It reads GET http://127.0.0.1:8050/api/state from scada.run (start-scada.bat must be
# running) and writes memory tags under [default]NASIM. The first run creates the tags.
# It only READS the PV SCADA; it never writes to it, to the historian or to the logger.

URL = "http://127.0.0.1:8050/api/state"
PROVIDER = "[default]"
FOLDER = "NASIM"
# tag name -> (key in "latest", Ignition data type, engineering unit)
TAGS = {
    "T1": ("T1", "Float8", "degC"), "T2": ("T2", "Float8", "degC"),
    "T3": ("T3", "Float8", "degC"), "T4": ("T4", "Float8", "degC"),
    "T5": ("T5", "Float8", "degC"),
    "T_module": ("T_module", "Float8", "degC"),
    "T_ambient": ("T_ambient", "Float8", "degC"),
    "dT_module_ambient": ("dT_module_ambient", "Float8", "degC"),
    "humidity": ("humidity", "Float8", "%RH"),
    "irradiance": ("irradiance", "Float8", "W/m2"),
    "voltage": ("voltage", "Float8", "V"),
    "current": ("current", "Float8", "A"),
    "power": ("power", "Float8", "W"),
    "nasim_p": ("p", "Float8", ""),
    "alarm_bits": ("alarm", "Int4", ""),
    "status_bits": ("status", "Int4", ""),
    "sens_fail_bits": ("sens_fail", "Int4", ""),
    "t_utc": ("t_utc", "Int8", "s"),
    "load_mode": ("load_mode", "String", ""),
}
EXTRA = {"scada_mode": ("String", ""), "comm_ok": ("Boolean", "")}

logger = system.util.getLogger("nasim_poll")
base = PROVIDER + FOLDER


def ensure_tags():
    if system.tag.exists(base + "/comm_ok"):
        return
    defs = [{"name": n, "tagType": "AtomicTag", "valueSource": "memory",
             "dataType": t, "engUnit": u} for n, (k, t, u) in TAGS.items()]
    defs += [{"name": n, "tagType": "AtomicTag", "valueSource": "memory",
              "dataType": t, "engUnit": u} for n, (t, u) in EXTRA.items()]
    system.tag.configure(PROVIDER, [{"name": FOLDER, "tagType": "Folder", "tags": defs}], "m")
    logger.info("NASIM tags created under " + base)


ensure_tags()
try:
    resp = system.net.httpClient(timeout=5000).get(URL)
    state = resp.json
    latest = state.get("latest") or {}
    paths, values = [], []
    for name, (key, dtype, unit) in TAGS.items():
        paths.append(base + "/" + name)
        values.append(latest.get(key))
    paths += [base + "/scada_mode", base + "/comm_ok"]
    values += [state.get("mode"), True]
    system.tag.writeBlocking(paths, values)
except Exception as e:
    system.tag.writeBlocking([base + "/comm_ok"], [False])
    logger.warn("PV SCADA not reachable at %s: %s" % (URL, e))

"""Part 8 unit tests: Wi-Fi/OTA safety gate, Telegram queue & formatters, sunset summary,
read-only status page, and open-source secrets hygiene (HAS_WIFI = 0 by default)."""
import ctypes
import pathlib
import subprocess

import pytest

from control import clib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = (ROOT / "firmware/libraries/PvDaq/src/pv_config.h").read_text(encoding="utf-8")
WIFI_CPP = (ROOT / "firmware/libraries/PvDaq/src/pv_wifi.cpp").read_text(encoding="utf-8")
LOGGER_INO = (ROOT / "firmware/logger/logger.ino").read_text(encoding="utf-8")
GITIGNORE = (ROOT / ".gitignore").read_text(encoding="utf-8")
SECRETS_EX = (ROOT / "firmware/logger/pv_secrets.example.h").read_text(encoding="utf-8")

pytestmark = pytest.mark.skipif(clib.find_gcc() is None, reason="no gcc")


def test_ota_allowed_only_in_ctrl_off_with_pump_stopped():
    so = clib.lib()
    pw = b"bench-ota-pass"
    assert so.wifi_ota_allowed(clib.OFF, 0, pw) == 1
    assert so.wifi_ota_allowed(clib.OFF, 1, pw) == 0
    assert so.wifi_ota_allowed(clib.MANUAL, 0, pw) == 0
    assert so.wifi_ota_allowed(clib.MANUAL, 1, pw) == 0
    assert so.wifi_ota_allowed(clib.AUTO, 0, pw) == 0
    assert so.wifi_ota_allowed(clib.AUTO, 1, pw) == 0


def test_ota_refused_when_password_empty_or_null():
    so = clib.lib()
    assert so.wifi_ota_password_ok(None) == 0
    assert so.wifi_ota_password_ok(b"") == 0
    assert so.wifi_ota_password_ok(b"p") == 1
    assert so.wifi_ota_allowed(clib.OFF, 0, None) == 0
    assert so.wifi_ota_allowed(clib.OFF, 0, b"") == 0
    assert so.wifi_ota_allowed(clib.OFF, 0, b"non-empty") == 1


def test_telegram_ring_queue_fifo_and_nonblocking_drop_oldest():
    so = clib.lib()
    q = clib.TgQueue()
    so.tg_queue_init(ctypes.byref(q))
    buf = ctypes.create_string_buffer(256)
    assert so.tg_queue_pop(ctypes.byref(q), buf, 256) == 0

    for k in range(clib.TG_QUEUE_CAP + 3):
        assert so.tg_queue_push(ctypes.byref(q), f"msg-{k}".encode()) == 1
    assert q.count == clib.TG_QUEUE_CAP and q.dropped == 3

    got = []
    while so.tg_queue_pop(ctypes.byref(q), buf, 256):
        got.append(buf.value.decode())
    assert got == [f"msg-{k}" for k in range(3, clib.TG_QUEUE_CAP + 3)]
    assert q.count == 0


def test_telegram_formatters_include_all_required_fields():
    so = clib.lib()
    buf = ctypes.create_string_buffer(256)

    ev = clib.Event(id=7, arm=2, pct=50, score=0.987, g=850.0, bat_v=12.75,
                    controlled=0, sprayed_ms=60_000, flow_pulses=1500,
                    pump_wh=0.1, pump_j=360.0, mean_pump_i=0.5, end=1, skip=0)
    assert so.tg_fmt_event(ctypes.byref(ev), b"2026-12-10,08:15:00", 5000.0, buf, 256) > 0
    txt = buf.value.decode()
    for token in ("#7", "2026-12-10,08:15:00 UTC", "p=0.987", "arm=50%", "60.0s", "0.300 L", "360.0 J"):
        assert token in txt, txt

    sk = clib.Event(id=0, arm=-1, score=0.991, g=250.0, bat_v=12.6, controlled=0, skip=6)
    assert so.tg_fmt_skip(ctypes.byref(sk), b"2026-12-10,09:00:00", buf, 256) > 0
    stxt = buf.value.decode()
    assert "reason=g_low" in stxt and "p=0.991" in stxt

    assert so.tg_fmt_fault(b"PUMP_FAULT", b"selftest CLOG", b"2026-12-10,06:00:02", buf, 256) > 0
    assert "PUMP_FAULT" in buf.value.decode() and "selftest CLOG" in buf.value.decode()
    assert so.tg_fmt_fault(b"TANK_LOW", b"GPIO39 low", b"2026-12-10,10:00:00", buf, 256) > 0
    assert "TANK_LOW" in buf.value.decode()

    assert so.tg_fmt_summary(b"2026-12-10", 5, 300, 1.85, 1950.0, 3, 0, 1, buf, 256) > 0
    sumtxt = buf.value.decode()
    for token in ("2026-12-10", "events=5", "skips=3", "spray=300s", "water=1.85L", "pump=1950J", "tank=OK"):
        assert token in sumtxt, sumtxt


def test_sunset_summary_fires_once_per_utc_day_and_json_escape():
    so = clib.lib()
    last_day = ctypes.c_uint32(0)
    # 2026-12-10 14:59 UTC (899 min < 900) -> not due; 15:00 UTC -> due once
    day_base = (1796860800 // 86400) * 86400
    assert so.wifi_sunset_due(ctypes.byref(last_day), 1, day_base + 14 * 3600 + 59 * 60, 15 * 60) == 0
    assert so.wifi_sunset_due(ctypes.byref(last_day), 1, day_base + 15 * 3600, 15 * 60) == 1
    assert so.wifi_sunset_due(ctypes.byref(last_day), 1, day_base + 15 * 3600 + 60, 15 * 60) == 0
    assert so.wifi_sunset_due(ctypes.byref(last_day), 1, day_base + 86400 + 15 * 3600, 15 * 60) == 1

    out = ctypes.create_string_buffer(128)
    assert so.wifi_json_escape(b'say "hi"\nline\\2', out, 128) > 0
    assert out.value.decode() == 'say \\"hi\\"\\nline\\\\2'


def test_read_only_status_html_shows_fields_and_has_zero_pump_controls():
    so = clib.lib()
    st = clib.WifiStatus(t_mod_c=47.25, irradiance_wm2=890.0, bat_v=12.82,
                         last_alarm_unix_s=1795586400, last_alarm_bits=1, tank_low=0,
                         ctrl_mode=clib.AUTO, events_day=4, spray_s_day=240, litres_day=1.45,
                         probe_flag=0, uptime_s=3600, ota_enabled=0)
    buf = ctypes.create_string_buffer(2048)
    n = so.wifi_render_status_html(ctypes.byref(st), buf, 2048)
    assert n > 0
    html = buf.value.decode()
    for expected in ("47.25", "890", "12.82", "2026-11-25 06:00:00 UTC", "OK", "4 events", "240 s", "1.45 L"):
        assert expected in html, html
    low = html.lower()
    for forbidden in ("<form", "<button", "<input", "method=", "post", "/pump"):
        assert forbidden not in low, forbidden


def test_wifi_config_driver_safety_and_secrets_never_committed():
    assert "#define HAS_WIFI 0" in CONFIG
    for name in ("WIFI_CONNECT_TIMEOUT_MS", "WIFI_RETRY_BACKOFF_MS", "WIFI_HTTP_TIMEOUT_MS",
                 "WIFI_SUNSET_UTC_MIN", "WIFI_OTA_CONFIRM_MS"):
        line = next(l for l in CONFIG.splitlines() if f"{name} =" in l)
        assert "[ASSUMPTION]" in line, line

    # Driver runs on core 0, enforces OTA only in CTRL OFF with non-empty password and
    # pvOutputsOff(), keeps rollback active via verifyRollbackLater(), and registers ONLY
    # HTTP_GET read-only handlers
    assert "xTaskCreatePinnedToCore(wifiTask" in WIFI_CPP
    assert "wifi_ota_allowed(mode, pump_on, g_creds.ota_pass)" in WIFI_CPP
    assert "pvOutputsOff();" in WIFI_CPP
    assert "esp_ota_mark_app_valid_cancel_rollback()" in WIFI_CPP
    assert 'extern "C" bool verifyRollbackLater() { return true; }' in LOGGER_INO
    assert "wifi_ota_password_ok(PV_OTA_PASSWORD)" in LOGGER_INO
    assert "HTTP_POST" not in WIFI_CPP and "HTTP_PUT" not in WIFI_CPP

    # Secrets hygiene: pv_secrets.h gitignored, example has empty credentials, not tracked
    assert "firmware/logger/pv_secrets.h" in GITIGNORE
    assert '#define PV_WIFI_PASS      ""' in SECRETS_EX
    assert '#define PV_TG_BOT_TOKEN   ""' in SECRETS_EX
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True)
    assert "pv_secrets.h" not in tracked.splitlines()

"""The task of the Wi-Fi build that sends the messages to the phone (pv_wifi.cpp, HAS_WIFI 1), on the PC: the real
file, with a network that a test can take away and a Telegram that answers what a test says. Nothing is sent."""
import shutil
import subprocess
import sys

import pytest

from firmware.tools import pc_board

pytestmark = pytest.mark.skipif(pc_board.find_gxx() is None, reason="no g++")

HEADERS = ["Arduino.h", "ArduinoOTA.h", "HTTPClient.h", "WebServer.h", "WiFi.h", "WiFiClientSecure.h",
           "esp_ota_ops.h", "PvDaq.h"]
FAKES = r"""
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <string>
using std::isnan;
struct End {};
inline uint32_t now = 0xFFFFFFFFu - 40000u;          // millis() starts again from 0 after 40 s
inline uint64_t passed = 0, stop = 0;                // ms
inline bool network = true;
inline std::deque<int> answers;                      // the HTTP codes of the next messages; then 200. < 0 = no answer
inline void (*task)(void *) = nullptr;
inline void pass(uint32_t ms) { now += ms; passed += ms; }
inline uint32_t millis() { return now; }
inline void vTaskDelay(uint32_t ms) { pass(ms); if (passed >= stop) throw End(); }
inline int xTaskCreatePinnedToCore(void (*f)(void *), const char *, int, void *, int, void *, int) { task = f; return 1; }
#define pdMS_TO_TICKS(ms) (ms)
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
inline void portENTER_CRITICAL(portMUX_TYPE *) {}
inline void portEXIT_CRITICAL(portMUX_TYPE *) {}
struct String {
  std::string s;
  String(const char *t = "") : s(t) {}
  String(double v, int) : s(std::to_string(v)) {}
  const char *c_str() const { return s.c_str(); }
  friend String operator+(String a, const char *t) { a.s += t; return a; }
};
enum { HTTP_GET, WIFI_STA, WL_CONNECTED };
struct WebServer {
  explicit WebServer(int) {}
  template <class... T> void on(T...) {}
  template <class T> void onNotFound(T) {}
  void begin() {}
  void handleClient() {}
  void send(int, const char *, const char *) {}
};
struct {
  template <class T> void onStart(T) {}
  void setHostname(const char *) {}
  void setPassword(const char *) {}
  void setPort(int) {}
  void begin() {}
  void end() {}
  void handle() {}
} inline ArduinoOTA;
struct {
  int status() { return network ? WL_CONNECTED : -1; }
  void mode(int) {}
  void setAutoReconnect(bool) {}
  void begin(const char *, const char *) { printf("%llu connect\n", (unsigned long long)passed); }
  void disconnect(bool) {}
} inline WiFi;
struct WiFiClientSecure {
  void setInsecure() {}
  void setTimeout(int) {}
};
struct HTTPClient {
  void setConnectTimeout(int) {}
  void setTimeout(int) {}
  bool begin(WiFiClientSecure &, const char *) { return true; }
  void addHeader(const char *, const char *) {}
  int POST(const String &body) {
    const int code = answers.empty() ? 200 : answers.front();
    if (!answers.empty()) answers.pop_front();
    printf("%llu %d %s\n", (unsigned long long)passed, code, body.c_str());
    pass(code < 0 ? 5000 : 300);
    return code;
  }
  void end() {}
};
struct esp_partition_t {};
enum esp_ota_img_states_t { ESP_OTA_IMG_UNDEFINED, ESP_OTA_IMG_PENDING_VERIFY };
enum { ESP_OK };
inline const esp_partition_t *esp_ota_get_running_partition() { return nullptr; }
inline int esp_ota_get_state_partition(const esp_partition_t *, esp_ota_img_states_t *) { return -1; }
inline void esp_ota_mark_app_valid_cancel_rollback() {}
inline void pvOutputsOff() {}
"""
MAIN = r"""
#include <iostream>
#include "pv_wifi.cpp"
int main() {
  std::string word;
  while (std::cin >> word) {
    uint64_t ms = 0;
    if (word == "begin") {
      pvWifiBegin({"net", "password", "token", "chat", "", ""});
    } else if (word == "say") {
      std::cin >> word;
      pvWifiEnqueueTelegram(word.c_str());
    } else if (word == "answer") {
      int code = 0;
      std::cin >> code;
      answers.push_back(code);
    } else if (word == "network") {
      std::cin >> network;
    } else if (word == "run") {
      std::cin >> ms;
      stop = passed + ms;
      try { task(nullptr); } catch (End &) {}
    }
  }
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    folder = tmp_path_factory.mktemp("wifi")
    for f in ["pv_wifi.cpp", "pv_wifi.h", "pv_config.h", "pv_status.h"]:
        shutil.copy(pc_board.SRC / f, folder)
    for f in pc_board.SRC.glob("pv_*_logic.[ch]"):
        shutil.copy(f, folder)
    (folder / "fakes.h").write_text(FAKES)
    (folder / "main.cpp").write_text(MAIN)
    for h in HEADERS:
        (folder / h).write_text('#include "fakes.h"\n')
    inc = [f"-I{folder}", f"-I{pc_board.ROOT / 'export/c'}", f"-I{pc_board.ROOT / 'export/c/generated'}"]
    objects = []
    for c in sorted(folder.glob("pv_*_logic.c")):
        objects.append(str(c.with_suffix(".o")))
        pc_board.run([pc_board.find_gxx().replace("g++", "gcc"), "-std=c99", "-DHAS_WIFI=1", *inc, "-c", str(c), "-o", objects[-1]])
    windows = sys.platform == "win32"
    out = folder / ("wifi.exe" if windows else "wifi")
    pc_board.run([pc_board.find_gxx(), "-std=c++17", "-DHAS_WIFI=1", *(["-static"] if windows else []), *inc,
                  str(folder / "main.cpp"), *objects, "-o", str(out)])
    return out


@pytest.fixture
def play(exe):
    """play(command, ...) -> [(ms, HTTP code or None for a try to connect, the message)]"""
    def go(*commands):
        r = subprocess.run([str(exe)], input="\n".join(commands), capture_output=True, text=True, timeout=60, check=True)
        out = []
        for line in r.stdout.splitlines():
            ms, what, *body = line.split(" ", 2)
            out.append((int(ms), None, "") if what == "connect"
                       else (int(ms), int(what), body[0].split('"text":"')[1].split('"')[0]))
        return out
    return go


def test_a_message_is_kept_until_telegram_has_it(play):
    """No answer, a fault of the server or "too many": again half a minute later, and the others wait. A message
    that Telegram refuses is never taken, so it does not hold up the next one."""
    codes = [-1, 502, 429, 200, 400]
    got = play("begin", *[f"answer {c}" for c in codes], "say one", "say two", "say three", "run 200000")
    assert [(code, text) for _, code, text in got] == [
        (-1, "one"), (502, "one"), (429, "one"), (200, "one"), (400, "two"), (200, "three")]
    tries = [ms for ms, _, text in got if text == "one"]
    assert all(30_000 <= b - a < 40_000 for a, b in zip(tries, tries[1:]))


def test_what_setup_has_to_say_is_sent(play):
    """setup() reports a pump that stays stopped, or an empty tank, before it starts this task."""
    assert [text for _, _, text in play("say stopped", "begin", "run 1000")] == ["stopped"]


@pytest.mark.parametrize("days", [0, 1, 26, 40])
def test_it_connects_again_after_any_time(play, days):
    """millis() counts 49.7 days: after 24.9 days a time in the past looks like one in the future."""
    got = play("begin", "network 0", "run 100000", "network 1", f"run {days * 86_400_000 + 1000}",
               "network 0", "say late", "run 100000", "network 1", "run 1000")
    connects = [ms for ms, code, _ in got if code is None]
    lost = days * 86_400_000 + 101_000
    assert sum(ms < 100_000 for ms in connects) in (3, 4)
    assert sum(lost - 1000 <= ms < lost + 100_000 for ms in connects) in (3, 4)
    assert got[-1][1:] == (200, "late")

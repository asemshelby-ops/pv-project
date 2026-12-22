// The fake board: its clock, its sensors, the pump with its tank, and what ends a run.
// Every value a test can change is in Board::set(). Nothing here is a measured property of our
// pump or sensors: these are inputs for tests of the program's logic.
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <map>
#include <sstream>
#include <string>

struct Board {
  // ---- set by the test ----
  double utc0 = 1797670800;      // RTC time at the start of the run (UTC, Unix seconds)
  double rtc_ok = 1, rtc_valid = 1;
  double g = 800, ta = 35, t_mod = 55, bat_v = 12.8;
  double probes = 5;             // back-sheet probes that answer
  double amps = -1;              // pump current; -1 = 0.6 A x duty (a made-up healthy pump)
  double water = 1;              // 1 = the flow sensor counts while the pump runs
  double flow_ok = 1, ina_ok = 1, hub_ok = 1, ledc_ok = 1, sd_ok = 1;
  double float_pin = 0;          // GPIO39: 0 = the tank is full (FLOAT_LOW_LEVEL 1)
  double alarm = 0;              // 1 = NASIM reports a spike at the next row (once)
  double nvs_ok = 1;             // 0 = the flash store does not open
  double nvs_write_ok = 1;       // 0 = it opens, but every write fails; -1 = says OK, stores nothing
  double reset_reason = 1;       // esp_reset_reason(): 1 power-on, 6 task watchdog, 9 brown-out
  double sd_ms = 5;              // time one card write takes
  double seed = 1;

  bool set(const std::string &name, double v) {
    struct { const char *n; double *p; } T[] = {
        {"utc0", &utc0}, {"rtc_ok", &rtc_ok}, {"rtc_valid", &rtc_valid}, {"g", &g}, {"ta", &ta},
        {"t_mod", &t_mod}, {"bat_v", &bat_v}, {"probes", &probes}, {"amps", &amps},
        {"water", &water}, {"flow_ok", &flow_ok}, {"ina_ok", &ina_ok}, {"hub_ok", &hub_ok},
        {"ledc_ok", &ledc_ok}, {"sd_ok", &sd_ok}, {"float_pin", &float_pin}, {"alarm", &alarm},
        {"nvs_ok", &nvs_ok}, {"nvs_write_ok", &nvs_write_ok}, {"reset_reason", &reset_reason},
        {"sd_ms", &sd_ms}, {"seed", &seed}};
    for (auto &t : T)
      if (name == t.n) return *t.p = v, true;
    return false;
  }

  std::string dir = ".";         // the "flash" and the "card" are folders in here
  std::string typed;             // characters waiting on Serial
  uint64_t us = 0;
  uint64_t die_us = UINT64_MAX;  // the power goes at this moment, wherever the program is
  std::multimap<uint64_t, std::string> later;  // "<name> <value>" to set at this moment, likewise
  uint32_t duty = 0;             // counts on the pump pin now
  double pulses = 0;             // flow pulses since boot
  void (*watch)() = nullptr;     // called whenever time passes (main.cpp)

  // ---- time ----
  // Every look at the clock and every driver call takes a little time, so a wait ends, and the
  // power can go in the middle of any function that waits or talks to a device.
  void pass_us(uint64_t d) {
    us += d;
    while (!later.empty() && later.begin()->first <= us) {
      std::istringstream in(later.begin()->second);
      std::string name;
      double v = 0;
      in >> name >> v;
      if (!set(name, v)) end("bad at command", 2);
      say("@", "set " + later.begin()->second);
      later.erase(later.begin());
    }
    if (duty && water) pulses += 60.0 * (double)d / 1e6;  // made up: 60 pulses per second
    if (watch) watch();
    if (us >= die_us) end("power lost", 0);
    if (fed_ && us - fed_ > 30000000ull) end("watchdog reset", 0);  // LOOP_WDT_MS
  }
  uint32_t now_ms() {
    pass_us(20);
    return (uint32_t)(us / 1000);
  }
  void feed() { fed_ = us ? us : 1; }
  uint32_t utc() const { return (uint32_t)(utc0 + (double)us / 1e6); }

  // ---- pins ----
  int pin(int p) const { return p == 39 ? (int)float_pin : 1; }  // 27, the button: not pressed
  void pwm(int p, uint32_t counts) {
    if (p != 32) return;
    if (counts && !duty) say("@", "pump on");
    if (!counts && duty) say("@", "pump off");
    duty = counts;
  }
  double pump_amps() const { return amps >= 0 ? amps : 0.6 * duty / 2048.0; }

  uint32_t random() {
    seed = std::fmod(seed * 48271.0, 2147483647.0);
    return (uint32_t)seed;
  }

  // ---- output: "<ms> @ what happened" from the board, "<ms> | text" from Serial ----
  void say(const char *who, const std::string &text) const {
    std::printf("%llu %s %s\n", (unsigned long long)(us / 1000), who, text.c_str());
  }
  [[noreturn]] void end(const char *why, int code) const {
    say("@", why);
    std::fflush(stdout);
    std::_Exit(code);
  }

 private:
  uint64_t fed_ = 0;
};
inline Board board;

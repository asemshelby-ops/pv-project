// The fake board: its clock, its sensors, the pump with its tank, and what ends a run.
// Every value a test can change is in Board::set(). Nothing here is a measured property of our
// pump or sensors: these are inputs for tests of the program's logic.
#pragma once
#include <algorithm>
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
  double t1 = -999;              // the first one's own temperature; -999 = like the others
  double amps = -1;              // pump current; -1 = 0.6 A x duty (a made-up healthy pump)
  double amps_sign = 1;          // -1 = the two current wires of the pump's sensor are swapped
  double water = 1;              // 1 = the flow sensor counts while the pump runs
  double flow_ok = 1, ina_ok = 1, hub_ok = 1, ledc_ok = 1, sd_ok = 1, pyr_ok = 1, env_ok = 1;
  double sd_write = 1;           // with sd_ok 1: 1 = writes work, 0 = nothing is written, 2 = half of it,
                                 // 3 = all of it; 0, 2 and 3 report a failed write
  double sd_cut = 0;             // 1 = a power cut in a write leaves half of it on the card, 0 = nothing
  double sd_bad = 0;             // one file the card takes nothing for: 1 = /events.csv, 2 = /markers.csv,
                                 // 3 = the pump's /PPYYYYMMDD.csv, YYYYMMDD = that day file; 0 = none
  double ring_ok = 1;            // 0 = the internal flash does not answer
  double ring_write = 1;         // 0 = it can be read, but takes no writes (removing a file is one)
  double ring_kb = 1408;         // its size; the Wi-Fi build has 128
  double ring_format = 0;        // 1 = it is formatted when it is asked for its files (once)
  double button = 0;             // the marker button on GPIO27: 1 = pressed
  double button_irq = 1;         // 0 = its interrupt does not come (the pin still reads right)
  double wave = 0;               // 1 = every sensor value tells the time it was read (value())
  double float_pin = 0;          // GPIO39: 0 = the tank is full (FLOAT_LOW_LEVEL 1)
  double alarm = 0;              // 1 = NASIM reports a spike at the next row (once)
  double nvs_ok = 1;             // 0 = the flash store does not open
  double nvs_write_ok = 1;       // 0 = it opens, but every write fails; -1 = says OK, stores nothing
  double reset_reason = 1;       // esp_reset_reason(): 1 power-on, 6 task watchdog, 9 brown-out
  double sd_ms = 5;              // time one card write takes
  double sd_mount_ms = 0;        // time a mount takes that finds no card
  double seed = 1;

  bool set(const std::string &name, double v) {
    struct { const char *n; double *p; } T[] = {
        {"utc0", &utc0}, {"rtc_ok", &rtc_ok}, {"rtc_valid", &rtc_valid}, {"g", &g}, {"ta", &ta},
        {"t_mod", &t_mod}, {"bat_v", &bat_v}, {"probes", &probes}, {"t1", &t1}, {"amps", &amps},
        {"amps_sign", &amps_sign}, {"sd_mount_ms", &sd_mount_ms},
        {"water", &water}, {"flow_ok", &flow_ok}, {"ina_ok", &ina_ok}, {"hub_ok", &hub_ok},
        {"ledc_ok", &ledc_ok}, {"sd_ok", &sd_ok}, {"float_pin", &float_pin}, {"alarm", &alarm},
        {"nvs_ok", &nvs_ok}, {"nvs_write_ok", &nvs_write_ok}, {"reset_reason", &reset_reason},
        {"sd_ms", &sd_ms}, {"seed", &seed}, {"pyr_ok", &pyr_ok}, {"env_ok", &env_ok},
        {"sd_write", &sd_write}, {"sd_cut", &sd_cut}, {"sd_bad", &sd_bad}, {"ring_write", &ring_write},
        {"ring_ok", &ring_ok}, {"ring_kb", &ring_kb}, {"ring_format", &ring_format},
        {"button", &button}, {"button_irq", &button_irq}, {"wave", &wave}};
    for (auto &t : T) {
      if (name != t.n) continue;
      const bool edge = t.p == &button && button != v;
      *t.p = v;
      if (edge && button_isr && button_irq && (button_both || v)) button_isr();
      return true;
    }
    return false;
  }

  // With wave 1: seconds of the hour (0..3599.999), so a row's values show when they were read. Each
  // sensor scales and shifts it, so a value in the wrong column shows too.
  double value(double fixed, double scale, double shift) const {
    return wave ? shift + scale * std::fmod(utc0 + (double)us / 1e6, 3600.0) : fixed;
  }

  std::string dir = ".";         // the "flash" and the "card" are folders in here
  std::string typed;             // characters waiting on Serial
  uint64_t us = 0;
  uint64_t die_us = UINT64_MAX;  // the power goes at this moment, wherever the program is
  std::multimap<uint64_t, std::string> later;  // "<name> <value>" to set at this moment, likewise
  uint32_t duty = 0;             // counts on the pump pin now
  double pulses = 0;             // flow pulses since boot
  void (*watch)() = nullptr;     // called whenever time passes (main.cpp)
  void (*button_isr)() = nullptr;  // attachInterrupt(GPIO27, ...)
  bool button_both = true;       // CHANGE; false = FALLING (the pin goes to 0 when the button is pressed)

  // ---- time ----
  // Every look at the clock and every driver call takes a little time, so a wait ends, and the
  // power can go in the middle of any function that waits or talks to a device.
  void pass_us(uint64_t d) {
    const uint64_t stop = us + d;
    while (!later.empty() && later.begin()->first <= stop) {
      us = std::max(us, later.begin()->first);  // it happens at its own moment, in the middle of a wait
      const std::string what = later.begin()->second;
      later.erase(later.begin());
      std::istringstream in(what);
      std::string name;
      double v = 0;
      in >> name >> v;
      say("@", "set " + what);
      if (!set(name, v)) end("bad at command", 2);
    }
    us = std::max(us, stop);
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
  int pin(int p) const { return p == 39 ? (int)float_pin : p == 27 ? !button : 1; }
  void pwm(int p, uint32_t counts) {
    if (p != 32) return;
    if (counts && !duty) say("@", "pump on");
    if (!counts && duty) say("@", "pump off");
    duty = counts;
  }
  double pump_amps() const { return amps_sign * (amps >= 0 ? amps : 0.6 * duty / 2048.0); }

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

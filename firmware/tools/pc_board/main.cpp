// One power-on of the logger on the PC: the real firmware/logger/logger.ino, setup() and loop(),
// with fake hardware. The process is the board: when it ends, the RAM is gone; what the sketch
// wrote to flash and to the card stays in the folder given as the first argument, for the next run.
//
// Commands on stdin, one per line:
//   set <name> <value>   a value of the fake board (board.h); before the first `run` = at power-on
//   type <text>          a line typed on Serial
//   run <ms>             the program runs this long
//   skip <ms>            the clock jumps this far, and nothing runs meanwhile
//   at <ms> <name> <value>  the same as set, this long from now, wherever the program is then
//   lose <ms>            the power goes this long from now, wherever the program is then
// The end of the commands also cuts the power.
// Output: "<ms> @ ..." = what the board did ("pump on", "pump off", "latched <which>" ...),
//         "<ms> | ..." = what the sketch printed.
#include <iostream>
#include <sstream>
#include "logger.ino"

// ---- the detectors: NASIM reports a spike when the test says so -----------------------------------
extern "C" {
void nasim_score_nowind(real *, real *out) { out[1] = 0; }
void gbt_init(gbt_detector_t *d, score_fn, int, int, real, int) { d->p = NAN; }
void gbt_reset(gbt_detector_t *) {}
int gbt_update(gbt_detector_t *d, const sample_t *) {
  const int a = board.alarm != 0;
  board.alarm = 0;
  d->p = a ? 0.99 : 0.01;
  return a;
}
void thr_init(thr_detector_t *, real) {}
void thr_reset(thr_detector_t *) {}
int thr_update(thr_detector_t *, const sample_t *) { return 0; }
void cusum_inc_init(cusum_inc_t *, real, real) {}
void cusum_inc_reset(cusum_inc_t *) {}
int cusum_inc_update(cusum_inc_t *, const sample_t *) { return 0; }
}

bool PvDs18b20::begin() {
  count = 5;
  memcpy(rom, T_ROM, sizeof(T_ROM[0]) * 5);
  return answer(1);
}

// Says at once, wherever the program is, when one of the latches that PUMP RESET clears changed.
static void watchLatches() {
  static int trip = 0, flow = 0, self = 0;
  const auto note = [](int &was, int now, const char *what) {
    if (was != now) board.say("@", std::string(now ? "latched " : "cleared ") + what);
    was = now;
  };
  note(trip, pump.P.state == PUMP_TRIP, "trip");
  note(flow, ctrl.flow_fault != 0, "no-flow");
  note(self, selftest.fault != 0, "self-test");
}

int main(int argc, char **argv) {
  if (argc > 1) board.dir = argv[1];
  for (const char *d : {"/nvs", "/sd", "/ring"}) std::filesystem::create_directories(board.dir + d);
  board.watch = watchLatches;
  bool up = false;
  std::string line, word;
  while (std::getline(std::cin, line)) {
    std::istringstream in(line);
    in >> word;
    double v = 0;
    if (word == "set" && in >> word >> v && board.set(word, v)) {
      board.say("@", line);
      continue;
    }
    if (word == "type") {
      board.typed += line.substr(5) + "\n";
      continue;
    }
    if (word == "at" && in >> v >> std::ws && std::getline(in, word)) {
      board.later.emplace(board.us + (uint64_t)(v * 1000), word);
      continue;
    }
    if (word == "lose" && in >> v) {
      board.die_us = board.us + (uint64_t)(v * 1000);
      continue;
    }
    if (word == "skip" && in >> v) {
      board.us += (uint64_t)(v * 1000);
      board.feed();
      continue;
    }
    if (word != "run" || !(in >> v)) {
      std::cerr << "bad command: " << line << "\n";
      return 2;
    }
    if (!up) setup();
    up = true;
    for (const uint64_t stop = board.us + (uint64_t)(v * 1000); board.us < stop;) {
      board.pass_us(500);
      board.feed();
      loop();
    }
  }
  board.end("power lost", 0);
}

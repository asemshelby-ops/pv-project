/* See pv_float_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_float_logic.h"

static int pin_is_low(int pin_level, int32_t low_level) {
  const int lvl = pin_level ? 1 : 0;
  return (lvl == low_level) ? 1 : 0;
}

void float_init(float_guard_t *F, uint32_t debounce_ms, int low_level, int initial_pin_level,
                uint32_t now_ms) {
  F->debounce_ms = debounce_ms;
  F->low_level = low_level ? 1 : 0;
  F->tank_low = pin_is_low(initial_pin_level, F->low_level);
  F->raw_low = F->tank_low;
  F->pending = 0;
  F->since_ms = now_ms;
}

int float_update(float_guard_t *F, int pin_level, uint32_t now_ms) {
  const int is_low = pin_is_low(pin_level, F->low_level);
  F->raw_low = is_low;
  if (is_low == F->tank_low) {
    F->pending = 0;
    return 0;
  }
  if (!F->pending) {
    F->pending = 1;
    F->since_ms = now_ms;
  }
  if ((uint32_t)(now_ms - F->since_ms) >= F->debounce_ms) {
    F->tank_low = is_low;
    F->pending = 0;
    return is_low ? 1 : -1;
  }
  return 0;
}

uint32_t float_sizeof(void) { return (uint32_t)sizeof(float_guard_t); }

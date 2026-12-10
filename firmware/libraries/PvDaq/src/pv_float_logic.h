/* Tank low-level float-switch debounce logic. Plain C99, no Arduino: compiled into the
 * logger and tested on the PC (tests/test_water_guard.py).
 *
 * WIRING (firmware/PINMAP.md): GPIO39 (VN) is input-only with NO internal pull-up. Wire an
 * external pull-up (e.g. 10 kOhm to 3.3 V) and a switch that closes to GND when the tank
 * has water (low_level = 1, FLOAT_LOW_LEVEL in pv_config.h). An open or broken wire then
 * reads HIGH -> tank_low = 1 (fail-safe: pump stays off).
 *
 * Boot state: float_init() adopts the initial reading immediately so a low tank or open
 * wire at boot blocks spraying right away (never assumes OK during the first debounce).
 * Subsequent transitions require the new level to persist for debounce_ms (wrap-around
 * safe millis() arithmetic).
 */
#ifndef PV_FLOAT_LOGIC_H
#define PV_FLOAT_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
  uint32_t debounce_ms;
  int32_t low_level;     /* 0 or 1: pin level that means tank is low */
  int32_t tank_low;      /* debounced state: 1 = tank low, 0 = tank OK */
  int32_t raw_low;       /* last sampled pin mapped to 1 = low, 0 = OK */
  uint32_t pending;      /* 1 = raw differs from tank_low, timer running */
  uint32_t since_ms;     /* millis() when raw first differed from tank_low */
} float_guard_t;

void float_init(float_guard_t *F, uint32_t debounce_ms, int low_level, int initial_pin_level,
                uint32_t now_ms);

/* Feed one digitalRead() sample. Returns:
 *   +1  debounced transition OK -> TANK_LOW (caller logs TANK_LOW and stops pump)
 *   -1  debounced transition TANK_LOW -> OK (caller logs tank_ok)
 *    0  no debounced transition */
int float_update(float_guard_t *F, int pin_level, uint32_t now_ms);

uint32_t float_sizeof(void);

#ifdef __cplusplus
}
#endif
#endif

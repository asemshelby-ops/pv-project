/* See pv_marker_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_marker_logic.h"

#include <string.h>

void marker_init(marker_dec_t *M, const marker_cfg_t *cfg, int initial_pressed, uint32_t now_ms) {
  memset(M, 0, sizeof(*M));
  M->cfg = *cfg;
  M->debounced = initial_pressed ? 1 : 0;
  M->raw_last = M->debounced;
  M->raw_since_ms = now_ms;
  M->press_start_ms = now_ms;
  /* If button is already held down at boot, ignore until released so boot doesn't misfire. */
  M->long_emitted = M->debounced ? 1u : 0u;
}

int marker_update(marker_dec_t *M, int pressed, uint32_t now_ms, uint32_t *out_ms) {
  const int p = pressed ? 1 : 0;
  int prev = M->debounced;

  /* 1. Debounce raw button level. */
  if (p == M->debounced) {
    M->raw_pending = 0u;
  } else {
    if (!M->raw_pending || p != M->raw_last) {
      M->raw_pending = 1u;
      M->raw_since_ms = now_ms;
    }
    if ((uint32_t)(now_ms - M->raw_since_ms) >= M->cfg.debounce_ms) {
      M->debounced = p;
      M->raw_pending = 0u;
    }
  }
  M->raw_last = p;

  /* 2. Rising edge (0 -> 1): button pressed. */
  if (!prev && M->debounced) {
    M->press_start_ms = now_ms;
    M->long_emitted = 0u;
    if (M->short_count == 0u) {
      M->window_start_ms = now_ms;
      M->first_press_ms = now_ms;
    }
  }

  /* 3. Held down: emit long press as soon as hold reaches long_ms. */
  if (M->debounced && !M->long_emitted &&
      (uint32_t)(now_ms - M->press_start_ms) >= M->cfg.long_ms) {
    M->long_emitted = 1u;
    M->short_count = 0u;
    if (out_ms) *out_ms = M->press_start_ms;
    return MARKER_SHADE_OFF;
  }

  /* 4. Falling edge (1 -> 0): button released. */
  if (prev && !M->debounced) {
    if (M->long_emitted) {
      M->long_emitted = 0u;
    } else {
      const uint32_t held = now_ms - M->press_start_ms;
      if (held >= M->cfg.long_ms) {
        M->short_count = 0u;
        if (out_ms) *out_ms = M->press_start_ms;
        return MARKER_SHADE_OFF;
      }
      if (held >= M->cfg.min_press_ms) {
        if (M->short_count < 3u) M->short_count++;
      }
    }
  }

  /* 5. Released with pending short taps: emit once the multi-press window expires. */
  if (!M->debounced && M->short_count > 0u &&
      (uint32_t)(now_ms - M->window_start_ms) >= M->cfg.window_ms) {
    const int code = (int)M->short_count; /* 1, 2, or 3 */
    M->short_count = 0u;
    if (out_ms) *out_ms = M->first_press_ms;
    return code;
  }

  return MARKER_NONE;
}

const char *marker_code_text(int code) {
  static const char *const T[MARKER_N] = {"", "panel_cleaned", "tank_refilled", "shade_cloth_on",
                                          "shade_cloth_off"};
  return code >= 0 && code < MARKER_N ? T[code] : "?";
}

uint32_t marker_sizeof(void) { return (uint32_t)sizeof(marker_dec_t); }
uint32_t marker_cfg_sizeof(void) { return (uint32_t)sizeof(marker_cfg_t); }

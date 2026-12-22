/* See pv_marker_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_marker_logic.h"

#include <string.h>

#ifdef ESP_PLATFORM
#include <esp_attr.h> /* IRAM_ATTR: marker_edge() runs in the interrupt */
#else
#define IRAM_ATTR
#endif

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

void marker_edges_init(marker_edges_t *Q, uint32_t debounce_ms, int pressed) {
  memset(Q, 0, sizeof(*Q));
  Q->debounce_ms = debounce_ms;
  Q->level = pressed ? 1u : 0u;
}

void IRAM_ATTR marker_edge(marker_edges_t *Q, int pressed, uint32_t now_ms) {
  const uint32_t put = Q->put;
  const uint8_t p = pressed ? 1u : 0u;
  if (p == Q->level) return;
  if (put != Q->got && (uint32_t)(now_ms - Q->ms[(put - 1u) % MARKER_EDGES]) < Q->debounce_ms) {
    Q->put = put - 1u;  /* the level before this one did not last: both edges were bounce */
  } else if (put - Q->got < MARKER_EDGES) {
    Q->ms[put % MARKER_EDGES] = now_ms;
    Q->pressed[put % MARKER_EDGES] = p;
    Q->put = put + 1u;
  } else {
    return;  /* full: the loop sees the level when there is room again */
  }
  Q->level = p;
}

int marker_decode(marker_dec_t *M, marker_edges_t *Q, uint32_t now_ms, uint32_t *out_ms) {
  while (Q->got != Q->put) {
    const uint32_t i = Q->got % MARKER_EDGES, t = Q->ms[i];
    /* A younger edge may still be bounce. An older one the interrupt leaves alone. Signed: an edge that
     * came after the caller looked at the clock is the youngest of all, not the oldest. */
    if ((int32_t)(now_ms - t) < (int32_t)Q->debounce_ms) return MARKER_NONE;
    int code = marker_update(M, M->debounced, t, out_ms);  /* what was due before this edge */
    if (code != MARKER_NONE) return code;
    code = marker_update(M, Q->pressed[i], t, out_ms);
    Q->got++;
    if (code != MARKER_NONE) return code;
  }
  return marker_update(M, M->debounced, now_ms, out_ms);
}

const char *marker_code_text(int code) {
  static const char *const T[MARKER_N] = {"", "panel_cleaned", "tank_refilled", "shade_cloth_on",
                                          "shade_cloth_off"};
  return code >= 0 && code < MARKER_N ? T[code] : "?";
}

uint32_t marker_sizeof(void) { return (uint32_t)sizeof(marker_dec_t); }
uint32_t marker_cfg_sizeof(void) { return (uint32_t)sizeof(marker_cfg_t); }

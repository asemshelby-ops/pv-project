/* Multi-press and long-press decoder for the GPIO27 marker button. Plain C99, no Arduino:
 * compiled into the logger and tested on the PC (tests/test_batch_b.py).
 *
 * Codes within a 2 s window (MARKER_WINDOW_MS):
 *   1 short  -> MARKER_PANEL_CLEANED  ("panel_cleaned")
 *   2 short  -> MARKER_TANK_REFILLED  ("tank_refilled")   resets Part 1 daily litre counter
 *   3 short  -> MARKER_SHADE_ON       ("shade_cloth_on")  tags next AUTO alarm as controlled
 *   1 long (>= MARKER_LONG_MS) -> MARKER_SHADE_OFF ("shade_cloth_off")
 *
 * Contact bounce (< debounce_ms) and very short taps (< min_press_ms) are ignored.
 * Wrap-around safe millis() arithmetic throughout.
 */
#ifndef PV_MARKER_LOGIC_H
#define PV_MARKER_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
  MARKER_NONE = 0,
  MARKER_PANEL_CLEANED = 1,
  MARKER_TANK_REFILLED = 2,
  MARKER_SHADE_ON = 3,
  MARKER_SHADE_OFF = 4,
  MARKER_N = 5
};

typedef struct {
  uint32_t debounce_ms;
  uint32_t min_press_ms;
  uint32_t window_ms;
  uint32_t long_ms;
} marker_cfg_t;

typedef struct {
  marker_cfg_t cfg;
  int32_t debounced;        /* 0 = released, 1 = pressed */
  int32_t raw_last;
  uint32_t raw_pending;
  uint32_t raw_since_ms;
  uint32_t press_start_ms;
  uint32_t first_press_ms;
  uint32_t window_start_ms;
  uint32_t short_count;     /* short presses accumulated inside current window */
  uint32_t long_emitted;    /* 1 = long press already emitted for current hold */
} marker_dec_t;

void marker_init(marker_dec_t *M, const marker_cfg_t *cfg, int initial_pressed, uint32_t now_ms);

/* Poll with raw button state (pressed = 1 when button is held down, 0 when released).
 * Returns MARKER_NONE (0) or one of MARKER_PANEL_CLEANED..MARKER_SHADE_OFF; when non-zero
 * and out_ms != NULL, writes the press timestamp (ms) into *out_ms. */
int marker_update(marker_dec_t *M, int pressed, uint32_t now_ms, uint32_t *out_ms);

/* The button's edges wait here from the moment they happen until the logger has time for them. It is
 * busy for about a second in every row (a DS18B20 conversion, the card), and a press in that second
 * used to be lost or to become another code. An edge stays only if the level then lasts debounce_ms:
 * contact bounce takes no room. */
#define MARKER_EDGES 32   /* 16 presses in one busy spell */
typedef struct {
  uint32_t debounce_ms;
  volatile uint32_t ms[MARKER_EDGES];
  volatile uint8_t pressed[MARKER_EDGES];
  volatile uint32_t put, got;    /* edges stored / decoded since boot; put - got wait */
  volatile uint8_t level;        /* the button after the newest edge */
} marker_edges_t;

void marker_edges_init(marker_edges_t *Q, uint32_t debounce_ms, int pressed);

/* The level now, from the pin's interrupt or from the loop (then with interrupts off). */
void marker_edge(marker_edges_t *Q, int pressed, uint32_t now_ms);

/* Decodes what waits, each edge at its own time. Returns one code at most, like marker_update();
 * call it again for the next. The decoder's own debounce_ms is 0 here: the edges are clean. */
int marker_decode(marker_dec_t *M, marker_edges_t *Q, uint32_t now_ms, uint32_t *out_ms);

const char *marker_code_text(int code);
uint32_t marker_sizeof(void);
uint32_t marker_cfg_sizeof(void);

#ifdef __cplusplus
}
#endif
#endif

/* Return-to-trend lockout logic (Part 6, behind ENABLE_WASHOUT = 0). Plain C99, no Arduino:
 * compiled into the logger and tested on the PC (tests/test_batch_b.py).
 *
 * Thermal model (simplest model already in the repo: twin/thermal.py steady_state() & CLAUDE.md):
 *   T_exp = T_a + G / U_eff
 * where U_eff = u0 + u1 * v_ref (no anemometer yet; WASHOUT_U_EFF in pv_config.h [ASSUMPTION]).
 *
 * Lockout rules after an event's spray ends at spray_end_s:
 *   1. elapsed < min_lockout_s                 -> LOCKED (hard floor guard)
 *   2. elapsed >= max_lockout_s                -> UNLOCKED (hard ceiling guard)
 *   3. any sensor missing (t_mod/ta/g NaN) or u_eff <= 0
 *                                              -> fall back to fixed lockout (elapsed < fixed_s)
 *   4. t_mod >= T_exp - dt_c                   -> UNLOCKED (module recovered to/above trend)
 *   5. otherwise (still cooled below T_exp - dt_c) -> LOCKED
 */
#ifndef PV_WASHOUT_LOGIC_H
#define PV_WASHOUT_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
  WASHOUT_UNLOCKED_NONE = 0,     /* no previous spray to wash out from */
  WASHOUT_LOCKED_MIN = 1,        /* hard minimum lockout still active */
  WASHOUT_LOCKED_COOLING = 2,    /* T_mod still below T_exp - dt_c */
  WASHOUT_UNLOCKED_RECOVERED = 3,/* T_mod recovered to within dt_c of (or above) T_exp */
  WASHOUT_UNLOCKED_MAX = 4,      /* hard maximum lockout guard reached */
  WASHOUT_LOCKED_FALLBACK = 5,   /* sensor missing -> fixed lockout still active */
  WASHOUT_UNLOCKED_FALLBACK = 6  /* sensor missing -> fixed lockout expired */
};

typedef struct {
  uint32_t min_lockout_s;
  uint32_t max_lockout_s;
  uint32_t fixed_lockout_s;
  float dt_c;                    /* WASHOUT_DT_C */
  float u_eff;                   /* WASHOUT_U_EFF, W/(m2 K) */
} washout_cfg_t;

/* Expected steady-state module temperature from Faiman model: T_a + G / U_eff. NaN if invalid. */
float washout_expected_t(float ta, float g, float u_eff);

/* Evaluate washout state. Returns one of WASHOUT_*. */
int washout_eval(const washout_cfg_t *cfg, uint32_t now_s, uint32_t spray_end_s,
                 float t_mod, float ta, float g);

/* Convenience: 1 if locked out, 0 if allowed to start a new event. */
int washout_is_locked(const washout_cfg_t *cfg, uint32_t now_s, uint32_t spray_end_s,
                      float t_mod, float ta, float g);

#ifdef __cplusplus
}
#endif
#endif

/* See pv_washout_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_washout_logic.h"

#include <math.h>

float washout_expected_t(float ta, float g, float u_eff) {
  if (isnan(ta) || isnan(g) || isnan(u_eff) || !(u_eff > 0.0f) || g < 0.0f) return NAN;
  return ta + g / u_eff;
}

int washout_eval(const washout_cfg_t *cfg, uint32_t now_s, uint32_t spray_end_s,
                 float t_mod, float ta, float g) {
  if (spray_end_s == 0u) return WASHOUT_UNLOCKED_NONE;
  if (now_s < spray_end_s) return WASHOUT_LOCKED_MIN;
  const uint32_t elapsed = now_s - spray_end_s;
  if (elapsed < cfg->min_lockout_s) return WASHOUT_LOCKED_MIN;
  if (elapsed >= cfg->max_lockout_s) return WASHOUT_UNLOCKED_MAX;

  const float t_exp = washout_expected_t(ta, g, cfg->u_eff);
  if (isnan(t_mod) || isinf(t_mod) || isnan(t_exp)) {
    return elapsed < cfg->fixed_lockout_s ? WASHOUT_LOCKED_FALLBACK : WASHOUT_UNLOCKED_FALLBACK;
  }
  if (t_mod >= t_exp - cfg->dt_c) return WASHOUT_UNLOCKED_RECOVERED;
  return WASHOUT_LOCKED_COOLING;
}

int washout_is_locked(const washout_cfg_t *cfg, uint32_t now_s, uint32_t spray_end_s,
                      float t_mod, float ta, float g) {
  const int st = washout_eval(cfg, now_s, spray_end_s, t_mod, ta, g);
  return (st == WASHOUT_LOCKED_MIN || st == WASHOUT_LOCKED_COOLING ||
          st == WASHOUT_LOCKED_FALLBACK)
             ? 1
             : 0;
}

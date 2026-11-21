/* See pv_ctrl_logic.h. Plain C99: no Arduino, no heap, no waiting. */
#include "pv_ctrl_logic.h"

#include <string.h>

static const char *const MODE_TEXT[CTRL_N_MODES] = {"off", "manual", "auto"};
static const char *const MODE_WORD[CTRL_N_MODES] = {"OFF", "MANUAL", "AUTO"};

const char *ctrl_mode_text(int mode) {
  return mode >= 0 && mode < CTRL_N_MODES ? MODE_TEXT[mode] : "?";
}

int ctrl_mode_parse(const char *s) {
  while (*s == ' ') s++;
  size_t n = strlen(s);
  while (n && s[n - 1] == ' ') n--;
  for (int m = 0; m < CTRL_N_MODES; m++)
    if (n == strlen(MODE_WORD[m]) && !strncmp(s, MODE_WORD[m], n)) return m;
  return -1;
}

const char *ctrl_mode_refusal(int mode, int enable_pump, int bucket_test) {
  if (mode == CTRL_OFF) return 0;
  if (mode != CTRL_MANUAL && mode != CTRL_AUTO) return "no such mode";
  if (!enable_pump) return "this build has no pump (ENABLE_PUMP 0)";
  if (mode == CTRL_AUTO && bucket_test)
    return "the bucket-test build has lowered pump protections: AUTO only in logger_pump";
  return 0;
}

int ctrl_boot_mode(int saved, int enable_pump, int bucket_test) {
  if (saved < 0 || saved >= CTRL_N_MODES) return CTRL_OFF;
  return ctrl_mode_refusal(saved, enable_pump, bucket_test) ? CTRL_OFF : saved;
}

int ctrl_manual_pump_allowed(int mode) { return mode == CTRL_MANUAL; }

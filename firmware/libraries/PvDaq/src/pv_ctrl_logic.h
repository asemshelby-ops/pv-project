/* The control loop's "decide" step: NASIM alarm -> spray decision. PROPOSAL, pending the
 * supervisor's OK (docs/STATUS.md): everything is OFF by default. Plain C99, no Arduino:
 * the same file is compiled into the logger and, on the PC, into tests/test_ctrl_logic.py
 * and the twin simulation (control/sim.py).
 *
 * MODES (serial command CTRL <mode>, kept in NVS, an event per change and per boot, the
 * mode in the ctrl_mode column of every row):
 *   OFF     (default) the pump never runs: PUMP <percent> is refused, nothing decides
 *   MANUAL  only the typed PUMP commands drive the pump (the bucket test)
 *   AUTO    the controller decides (later steps); typed PUMP <percent> is refused
 * Which modes a build can run (ctrl_mode_refusal):
 *   ENABLE_PUMP 0 (the normal logger as flashed): OFF only; the pump stays off
 *   ENABLE_PUMP 1:                                OFF, MANUAL, AUTO
 *   BUCKET_TEST 1 (bench only, lowered pump protections): OFF, MANUAL; never AUTO
 * Every change of mode stops the pump: the new mode starts from a pump at rest.
 */
#ifndef PV_CTRL_LOGIC_H
#define PV_CTRL_LOGIC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { CTRL_OFF = 0, CTRL_MANUAL = 1, CTRL_AUTO = 2, CTRL_N_MODES = 3 };

/* "off" / "manual" / "auto" (the ctrl_mode column), "?" for anything else. */
const char *ctrl_mode_text(int mode);
/* "OFF" / "MANUAL" / "AUTO" (upper case, as the command reader passes it) -> mode;
 * -1 for anything else. Leading and trailing spaces are ignored. */
int ctrl_mode_parse(const char *s);
/* NULL if this build may run `mode`, else the reason, for the Serial reply and the event. */
const char *ctrl_mode_refusal(int mode, int enable_pump, int bucket_test);
/* The mode a boot starts in: the saved one if this build may run it, else OFF. A saved
 * value that is no mode at all (NVS empty or damaged) is OFF too. */
int ctrl_boot_mode(int saved, int enable_pump, int bucket_test);
/* May a typed PUMP <percent> (a duty above 0) run the pump in this mode? Only in MANUAL.
 * PUMP OFF, PUMP RESET and PUMP (print) are accepted in every mode. */
int ctrl_manual_pump_allowed(int mode);

#ifdef __cplusplus
}
#endif
#endif

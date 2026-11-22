# Control-loop analysis - SYNTHETIC

56 events (56 with data in both windows), 28 skipped alarms (lockout 23, pump_fault 3, g_low 1, bat_low 1).
Windows: PRE 180 s before the trigger, POST 60-180 s after it; energy over 15 min. Arm 0 = the counterfactual. Ends: done 54, pump_fault 1, reboot 1.

| load mode | duty % | n | done | drop degC (mean +/- SD) | vs arm 0 degC | gain J | gain by gamma J (range) | pump J | net J (mean +/- SD) | litres |
|---|---|---|---|---|---|---|---|---|---|---|
| resistor | 0 | 11 | 11 | -1.92 +/- 0.36 | 0.00 | 0 | -10..-16 | 0 | 0 +/- 822 | 0.000 |
| resistor | 30 | 12 | 11 | 1.12 +/- 0.84 | 3.04 | 68 | 357..595 | 119 | -50 +/- 1100 | 0.525 |
| resistor | 50 | 11 | 10 | 3.05 +/- 1.69 | 4.98 | -36 | 529..882 | 199 | -235 +/- 1131 | 0.806 |
| resistor | 70 | 11 | 11 | 3.80 +/- 0.95 | 5.73 | 4 | 635..1059 | 302 | -298 +/- 633 | 1.225 |
| resistor | 100 | 11 | 11 | 3.92 +/- 1.06 | 5.85 | 79 | 654..1090 | 432 | -353 +/- 956 | 1.750 |

Net energy method: measured power (R; irradiance exponent b = 1.94 fitted).
Every number above is SIMULATION (control/sim.py), not a measurement.

![SYNTHETIC per-arm figure](per-arm-synthetic.png)

Regenerate: `python -m control.analyze` (runs `control/sim.py`, 16 synthetic days, then this analysis).

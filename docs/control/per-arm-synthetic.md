# Control-loop analysis - SYNTHETIC

56 events (56 with data in both windows), 28 skipped alarms (lockout 23, pump_fault 3, g_low 1, bat_low 1).
Windows: PRE 180 s before the trigger, POST 60-180 s after it; energy over 15 min. Arm 0 = the counterfactual. Ends: done 54, pump_fault 1, reboot 1.

| load mode | duty % | n | done | drop degC (mean +/- SD) | vs arm 0 degC | gain J (gamma) | gamma range J | pump J | net J (mean +/- SD) | litres |
|---|---|---|---|---|---|---|---|---|---|---|
| controller | 0 | 11 | 11 | -1.92 +/- 0.36 | 0.00 | -13 | -10..-16 | 0 | -13 +/- 180 | 0.000 |
| controller | 30 | 12 | 11 | 1.12 +/- 0.84 | 3.04 | 476 | 357..595 | 119 | 357 +/- 209 | 0.525 |
| controller | 50 | 11 | 10 | 3.05 +/- 1.69 | 4.98 | 705 | 529..882 | 199 | 506 +/- 331 | 0.806 |
| controller | 70 | 11 | 11 | 3.80 +/- 0.95 | 5.73 | 847 | 635..1059 | 302 | 545 +/- 397 | 1.225 |
| controller | 100 | 11 | 11 | 3.92 +/- 1.06 | 5.85 | 872 | 654..1090 | 432 | 440 +/- 304 | 1.750 |

Net energy method: gamma -0.40 %/degC (central), range -0.30 to -0.50 %/degC; P_ref = 100 W x G / 1000 [EST].
Every number above is SIMULATION (control/sim.py), not a measurement.

![SYNTHETIC per-arm figure](per-arm-synthetic.png)

Regenerate: `python -m control.analyze` (runs `control/sim.py`, 16 synthetic days in daily mode, then this analysis).

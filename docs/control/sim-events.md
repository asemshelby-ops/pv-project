# Control loop — simulated events (SYNTHETIC)

Output of `python -m control.sim` (16 synthetic days). **Simulation, not measured**: the twin's
one module is the plant (all twin parameters [LIT-PLACEHOLDER]); the NASIM detector, the pump
protection and the controller are the firmware's C code compiled on the PC. Spikes and faults are
injected on purpose (pump over-current in event 14, low battery on day 6 11:00–13:30 local, a
reboot 20 s into event 24). Times are UTC, as in the firmware's `/ctrl_events.csv`. Three
pump values are [SIM ASSUMPTION] so that the 30 % arm can run (see `control/sim.py`). First 25 lines of the events file:

```
# SYNTHETIC (control/sim.py: twin plant + firmware C code; not measured)
# design: arms [0, 30, 50, 70, 100] %, seed 20261201; 56 events, 28 skipped alarms, 112 injected spikes over 16 days
# events per arm (duty %): 0: 11, 30: 12, 50: 11, 70: 11, 100: 11
# skipped alarms by reason: lockout: 23, pump_fault: 3, g_low: 1, bat_low: 1
event_id       date     time     origin duty_pct block pos  score   G  bat_V sprayed_s litres pump_Wh        end       skip
       1 2026-12-01 06:37:20    natural        0     0   0 0.9910 657 12.800       0.0  0.000  0.0000       done           
       2 2026-12-01 07:48:00 controlled       70     0   1 0.9928 842 12.800      60.0  1.225  0.0840       done           
         2026-12-01 07:58:00    natural                    0.9958 843 12.800                                        lockout
       3 2026-12-01 09:00:20    natural       30     0   2 0.9802 904 12.800      60.0  0.525  0.0360       done           
       4 2026-12-01 10:14:10    natural       50     0   3 0.9811 861 12.800      60.0  0.875  0.0600       done           
       5 2026-12-02 05:57:00    natural      100     0   4 0.9806 516 12.800      60.0  1.750  0.1200       done           
         2026-12-02 06:07:30    natural                    0.9843 555 12.800                                        lockout
       6 2026-12-02 07:27:50    natural       70     1   0 0.9849 793 12.800      60.0  1.225  0.0840       done           
         2026-12-02 07:37:50    natural                    0.9839 810 12.800                                        lockout
       7 2026-12-02 09:04:50 controlled       50     1   1 0.9903 910 12.800      60.0  0.875  0.0600       done           
         2026-12-02 09:14:50    natural                    0.9958 902 12.800                                        lockout
       8 2026-12-02 10:06:50    natural       30     1   2 0.9839 878 12.800      60.0  0.525  0.0360       done           
       9 2026-12-02 11:00:50    natural      100     1   3 0.9811 768 12.800      60.0  1.750  0.1200       done           
      10 2026-12-03 06:02:00    natural        0     1   4 0.9843 531 12.800       0.0  0.000  0.0000       done           
      11 2026-12-03 07:29:30 controlled       30     2   0 0.9928 792 12.800      60.0  0.525  0.0360       done           
         2026-12-03 07:39:30    natural                    0.9895 812 12.800                                        lockout
      12 2026-12-03 08:43:10    natural       70     2   1 0.9878 896 12.800      60.0  1.225  0.0840       done           
      13 2026-12-04 05:34:40    natural      100     2   2 0.9837 415 12.800      60.0  1.750  0.1200       done           
         2026-12-04 05:45:20    natural                    0.9871 466 12.800                                        lockout
      14 2026-12-04 06:33:10    natural       50     2   3 0.9909 635 12.800       8.0  0.117  0.0080 pump_fault           
         2026-12-04 07:32:10    natural                    0.9878 797 12.800                                     pump_fault
         2026-12-04 08:45:30    natural                    0.9878 899 12.800                                     pump_fault
         2026-12-04 09:45:30    natural                    0.9848 898 12.800                                     pump_fault
         2026-12-05 05:01:30    natural                    0.9804 269 12.800                                          g_low
      15 2026-12-05 05:57:10    natural        0     2   4 0.9844 507 12.800       0.0  0.000  0.0000       done           
```

# Decisions

Index only. Full text and reasons are in docs/STATUS.md §2, which wins if the two differ.
Format: date — decision (who) — source.

- 2026-11-04 — Front-surface spray over a water film (Asim) — CLAUDE.md "Cooling".
- 2026-11-21 — Spray from a capped hose with drilled holes; misting-nozzle kit rejected (supervisor) — STATUS §2.
- 2026-11-21 — γ = literature value, central −0.40 %/°C, sensitivity −0.30..−0.50; no measured γ, because the I-V tracer loan was declined (MAIN) — STATUS §2.
- 2026-11-22 — Daily mode is the only load (PWM charge controller + 12 V 9 Ah AGM battery + lamp); resistor mode dropped (MAIN) — STATUS §2, §12.
- 2026-11-22 — Main outcome = temperature drop; power gain is γ-based everywhere (MAIN) — STATUS §2.
- 2026-11-22 — Control-loop arms 0/30/50/70/100 % kept until the bucket test; limits stay [ASSUMPTION] until the first real week (MAIN) — STATUS §2.
- Model choice: gradient-boosted trees, no DL/LSTM on the ESP32 — CLAUDE.md "TinyML". Whether the dl-readiness results change this: **to confirm**.

## Pending (supervisor)
- Paper focus (detection + flow-rate control) — STATUS §2.
- Randomized spray experiment on branch control-loop — STATUS §2.
- Working interpretation of "degradation" and "spike" — CLAUDE.md.

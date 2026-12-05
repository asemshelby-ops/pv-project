# Progress

Short log, newest first. Update at the end of every session. Details live in handover/.

## 2026-12-06 — branches merged into local main (not pushed)
- Backup tag `backup/main-pre-merge-2026-12-06` on the old main (51d18aa).
- main fast-forwarded to dl-readiness, then merged neon-audit-dl, twin-makkah, bench-v1,
  hybrid-v2. Tests after each step: 705/1, 705/1, 713/1, 713/1, 726/1 (passed/skipped), 0 failed.
- One conflict: docs/PREREGISTRATION.md (both branches added §13). Hybrid v2 → §14,
  numbering erratum in the file, note in docs/HYBRID_V2_SANDIA.md.
- Not done: push (to confirm); ESP32 build of the new rs485_diag sketch not run.

## Where we were (2026-12-05, branch dl-readiness)
- DL-readiness work: handover 01–06 done. Last: wording fixes from the Neon audit,
  full suite 705 passed, 1 skipped (handover/06-neon-fixes.md).
- Report docs/DL_READINESS_REPORT.md ready for the PDF (made outside the repo).
- Hardware/firmware state: docs/STATUS.md §4, §6 (last updated 2026-11-22).
- Whether dl-readiness is merged to main: **to confirm**.

## Next
- Part B (MED-2, MED-3, MED-5) waits for the supervisor's data; each item starts with
  its own committed deviation (handover/06 "Exact next step").
- "Before H4" LOW items (LOW-1, -2, -3.1, -3.2, -3.4, -5): now or after the data — **to confirm**.

## Log
| Date | Step | Result | Handover |
|---|---|---|---|
| 2026-12-05 | STATUS.md §13: branch work since 22 Nov | docs only | none |
| 2026-12-05 | Light setup: progress/decisions/known-issues docs + "Done when" rules in CLAUDE.md | 4 files, docs only | none (small step) |
| 2026-12 | 06 Neon audit fixes | wording fixes, 705 passed / 1 skipped | handover/06-neon-fixes.md |
| — | 01–05 | see each handover | handover/01…05 |

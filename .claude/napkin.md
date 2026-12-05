# Napkin Runbook

## Curation Rules
- Re-prioritize on every read.
- Keep recurring, high-value notes only.
- Max 10 items per category.
- Each item includes date + "Do instead".

## Execution & Validation (Highest Priority)
1. **[2026-12-05] Training targets and the scorer must treat the same events the same way**
   Do instead: when an event class is a false alarm in scoring (e.g. minor rises), make it a negative in training too; check before pre-registering a new arm.
2. **[2026-12-05] A model that gets worse with more data is a bug signal, not a result**
   Do instead: debug before reporting; keep the pre-registered run, document the fix as a deviation BEFORE running it, report both.
3. **[2026-12-05] The bare `python` on this laptop is NOT the project env (no h5py, lightgbm)**
   Do instead: run everything with `.venv/Scripts/python.exe` (Bash) and `pip install` into it; pin new packages in requirements.txt AND requirements-lock.txt.
4. **[2026-12-05] Check a new loader against known counts before trusting it**
   Do instead: compare spike totals with `docs/JEDDAH_TRANSFER_REPORT.md` §2 (villa 1 = 2,704; Sandia 5-min = 918).

5. **[2026-12-05] Report each comparison once (A − B), never also B − A**
   Do instead: with an asymmetric decision rule, mirrored rows contradict each other; show one row per pair plus both FA/day values.
6. **[2026-12-05] New scoring code must reproduce the earlier numbers exactly before it is trusted**
   Do instead: give it the old folds via `--split` and diff every detector/seed against the saved JSON (deterministic seeds -> exact).

7. **[2026-12-05] A default split on the full Jeddah/Sandia files would score days inside their locked TEST periods**
   Do instead: for dry runs, cut a copy of the parquet before the TEST start (`*_preTEST.parquet`) and run the default split on that.
8. **[2026-12-05] A point estimate is the observed difference (bootstrap row 0), never the bootstrap mean (D4)**
   Do instead: report "observed X pp (bootstrap mean Y, CI a to b)"; `dl/diagnostics.ci` already does; `dl.baselines.mean_diff` has `observed` since D4.
9. **[2026-12-05] Audit findings: re-check each one against file:line before acting**
   Do instead: verify, then fix only what holds; corrected numbers go NEXT TO the pre-registered ones, re-runs into new folders (`*_D4`), never over committed results.

## Shell & Command Reliability
4. **[2026-12-05] Python `write_text` on Windows writes CRLF**
   Do instead: ignore git's "CRLF will be replaced" warning but check `git show --stat` that only changed lines went in.
1. **[2026-12-05] Windows code page (cp1252) breaks on κ, §, en dash in console prints and heredoc scripts**
   Do instead: set `PYTHONIOENCODING=utf-8` for runs that print reports; edit files with § or Greek letters via the Edit tool, not a Python heredoc.
2. **[2026-12-05] Long runs: smoke-test the full pipeline first**
   Do instead: monkeypatch trials/epochs down in a scratchpad script, write to scratch, then run the real job in the background with a log in `out/dl_readiness/logs/`.
3. **[2026-12-05] Reading `JeddahPV.xlsx` takes ~45 s per sheet**
   Do instead: use the cached `data/external/jeddah_kau/met_villa{1,2}_5min.csv` unless the test is about the Excel path.

## Domain Behavior Guardrails
1. **[2026-12-05] Pre-registration before any new TEST score**
   Do instead: commit the prereg doc first; diagnostics (resolution, learning curve) score validation folds only.
2. **[2026-12-05] "GRU 14.6 %" is wind-lull recall on the Jeddah TEST year (trained on 9 months); all-spike recall was 37.4 %**
   Do instead: always name the metric (all-spike vs wind-lull recall) and the fold when quoting a number.
3. **[2026-12-05] The threshold rule is a copy of the spike label at 5 AND 1 min (1 min: endpoint vs window-minimum, same 10 min)**
   Do instead: never present rule-vs-model recall as detection skill; say "partly by construction".
4. **[2026-12-05] An untuned baseline is not held to the tune-fold FA budget; tuned models are**
   Do instead: tune every detector (rules included) with the same trial budget and selection rule before comparing.
5. **[2026-12-05] Tune-fold thresholds often miss the FA budget on the report fold (season shift)**
   Do instead: always report report-fold FA/day next to recall, plus the matched-FA secondary.
6. **[2026-12-05] Verdict rule is asymmetric: "A beats NASIM" needs FA ≤ 0.20, "NASIM/rule beats A" has no FA condition**
   Do instead: whenever "beats" is written, show both sides' FA/day in the same row or sentence.
7. **[2026-12-05] NASIM-GBT also has the label quantity `rise_10m` as an input**
   Do instead: never call NASIM's recall on temperature-rule labels "physics learned"; independent labels (`--labels`) are needed for NASIM too.
8. **[2026-12-05] LightGBM 4.7 `early_stopping` rolls back to `best_iteration`**
   Do instead: size proxies count only the kept trees; check `trees == best_iteration` before claiming otherwise.
9. **[2026-12-05] Fix prereg wording with an appended erratum, never by editing the original text**
   Do instead: add "Erratum En" under §6b (wording only, cites file:line); keep generated results files as committed, put notes in the report.
10. **[2026-12-05] Never commit raw data or parquet outputs**
   Do instead: write to `out/` or `data/external/` (both git-ignored); commit only code, docs, small tables/figures.

## User Directives
1. **[2026-12-05] Step mode: one step per session, handover doc in `handover/`, ask before the next step**
   Do instead: end each step with `handover/NN-topic.md` and a question; never run ahead.
2. **[2026-12-05] Branch rules for DL work: `dl-readiness` from `jeddah-transfer`, never merge into main**
   Do instead: commit and push only that branch; finish with a "For MAIN" summary.

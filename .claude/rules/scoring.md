---
paths:
  - "dl/**"
  - "eval/**"
  - "detect/**"
  - "analysis/sandia*"
  - "analysis/jeddah*"
  - "docs/PREREGISTRATION.md"
  - "docs/DL_*"
---

# Scoring and models

Read "Execution & Validation" and "Domain Behavior Guardrails" in `.claude/napkin.md` before you change scoring
code or quote a result. The ones that cost the most when missed:

- Commit the pre-registration before any new TEST score. Fix its wording with a dated erratum, never in place.
- Split by whole days in time order, and tune every detector, rules included, with the same budget.
- New scoring code must reproduce the committed numbers exactly before its new numbers count.
- Quote recall together with false alarms per day, and name the metric and the fold.
- The threshold rule copies the label definition, so its recall is partly by construction. Say so.
- A model that gets worse with more data is a bug until shown otherwise.

# Rules for every agent in this repository

Claude Code reads `CLAUDE.md`. Antigravity and other tools read this file. The rules are the same ones:

@[NASIM working rules](CLAUDE.md)

- If the rules did not appear above, open `CLAUDE.md` and follow it before you do anything else.
- Before you touch `firmware/`, `export/c/` or `control/`, read `.claude/rules/firmware.md`. Before you touch
  `dl/`, `eval/`, `detect/` or any scored result, read `.claude/rules/scoring.md`.
- Where `CLAUDE.md` names the `fresh-eyes` agent, start a new agent that has not seen the work and give it the
  text of `.claude/agents/fresh-eyes.md`, the file, who it is for, and what it is judged on.

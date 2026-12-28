# Rules for every agent in this repository

Claude Code reads `CLAUDE.md`. Antigravity and other tools read this file. The rules are the same ones:

@[NASIM working rules](CLAUDE.md)

- If the rules did not appear above, open `CLAUDE.md` and follow it before you do anything else.
- Where `CLAUDE.md` names the `fresh-eyes` agent, start a new agent that has not seen the work and give it the
  text of `.claude/agents/fresh-eyes.md`, the file, who it is for, what it is judged on, and the file its
  numbers come from.
- After every code change, run /verify. If you edit the skill, change both copies: .claude/skills/verify and .agents/skills/verify.

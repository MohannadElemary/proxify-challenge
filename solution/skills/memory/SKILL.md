---
name: memory
description: Review and tidy what Accord remembers for this project - list kept decisions, explain why one applies, re-scope, replace or forget stale and ended ones. Use when the user asks what Accord knows, what was agreed, or to clean up project memory.
---

# Managing Accord's project memory

Accord keeps decisions in a private ledger for this checkout. You curate it with four tools from the `accord` MCP server: `remember`, `recall`, `retire` and `forget`.

## Show what is kept

1. Call `recall` with `include_inactive: true` and no query.
2. Report the decisions grouped by status, one line each: summary, scope, who decided it, when and why.
   - ACTIVE: in force. Accord surfaces it when a message or file touches its scope or cues.
   - STALE: the file or folder it was tied to moved or disappeared. It is paused, not deleted.
   - RETIRED: its end condition was met (a file appeared, a date passed or a branch was merged).
3. If the user asks where it is stored, tell them they can see it from a terminal:
   `python3 -B <plugin>/scripts/inspect_memory.py --location` prints the ledger path and `--all` lists everything. Here `<plugin>` is two folders above this skill.

## Tidy up, with the user's agreement

- **Stale**: ask whether the decision still holds. If it does, call `remember` with `replaces` set to its id and the new scope. If it does not, call `forget`.
- **Completed milestone**: when the user reports the agreed event has happened, use `retire` on its decision id.
- **Retired**: offer to `forget` it. Keep it if the user wants the history.
- **Duplicates or contradictions**: keep the newest wording with `remember` and `replaces`, then `forget` the other one.
- **A CLAUDE.md line that a kept decision supersedes**: edit that line in place, without appending a second line.

Change nothing without the user's agreement. Never put secrets, `.env` values or personal data into a decision.

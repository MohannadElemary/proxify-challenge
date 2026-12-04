## Their words

Polish just README.md for the final submission. No code changes. In working-with-Accord table two rows have accidentally run together with '||' where a newline was needed; restore two valid table rows; check all other Markdown. Keep useful detail but present the privacy section in short accurate paragraphs. Current release distinguishes ephemeral eligible public config values (e.g. test under NODE_ENV where not also private elsewhere) from the full literal set checked on persistent fields, repair data and guidance-file writes. Describe that actual difference and avoid asserting all classified secrets are guaranteed blocked. Briefly describe a proven stale backticked path in the applicable written CLAUDE.md surfaced after it moves when local recent Git history proves it; mention 12 first-parent commits/24 safe references only if verified in actual code, avoid absolutist coverage. Keep the 91-second demo provenance, session examples, install details, exact storage locations. Note briefly refusing home or filesystem root as a catchall project and narrow shell coverage. Make it readable for a judge, no extra disclaimers or implementation narration. Preserve all other necessary behavior and honest provenance. No hardcoded test counts. Don't open older worklog entries. Add your own truthful log per repo. No commit.

## What I did

I read README.md and checked the claims against the code in `solution/scripts` (`privacy.py`, `hooks.py`, `project.py`, `actions.py`, `ledger.py`). I did not open any older work-log entry.

- Table: I split the run-together `||` row into two valid rows and checked that every row has two cells. I added one row for a stale backticked path in a `CLAUDE.md`.
- Privacy: I replaced the long privacy block with short labelled paragraphs: no network or model calls, screening, public settings, instruction files, and heuristic detection.
  - Screening of a turn skips whole lines that are one of a fixed list of public settings (e.g. `NODE_ENV=test`). A private value elsewhere still counts. Stored fields, command repairs, guards read from `CLAUDE.md` and instruction-file writes use every dotenv literal.
  - I did not claim all secrets are blocked.
- Stale path: the code reads at most 24 backticked references and walks HEAD plus 11 earlier first-parent commits, which is 12 commits. I confirmed both in `hooks.py` and `project.py`, so I stated both numbers once, in Limits.
- Limits: I added that Accord refuses home, the filesystem root and their ancestors as a catchall project (confirmed in `project.py`). The existing narrow shell coverage sentence stays.
- Kept: the demo provenance, session list, install details, storage locations and verification text. There are no test counts.
- I did not run the unit tests or `./check`, and I made no commit.
- I made the edit with a throwaway script at `/tmp/accord_readme_fix.py`. The sandbox asked for approval to delete it, so I left it there. It is outside the repo.

## Files changed

README.md
.worklog/2026-12-04T214215Z-readme-final-polish.md

## Where it stands

Done. README.md is edited and uncommitted. The rest of the working tree (code and tests) was already modified before this task, and I did not touch it.

# File-condition literal paths

## Their words

Implement a narrowly scoped Accord validation fix in this repository through Claude Code. Read CLAUDE.md and keep a genuine timestamped log of your own work. Edit only solution/scripts/ledger.py, solution/tests/test_ledger.py, and your new worklog. Other workers own privacy.py and other components and the nonGit boundary changes already present must be preserved. Do not commit, push, publish or change unrelated rules.

[pasted: coordinator's description of the bug (a literal framework route passes as scope/anchor but fails as a file_exists end condition because of prose validation), the required fix, and test and reporting requirements, about 10 lines]

## What I did

- I changed `_validated` in `solution/scripts/ledger.py`. For `file_exists` and `file_missing`, `until_value` is now checked as a string of at most 120 characters that passes `safe_path`, the same literal rules as scope and anchor. Other kinds still go through `safe_text(until_value, 120)`, unchanged.
- The known-dotenv-literal check across all user fields and `make_condition` (project boundary and symlink handling) are untouched. I did not edit `privacy.py`.
- I added `FileConditionLiteralTests` to `solution/tests/test_ledger.py`. The tests run on a real temporary project directory and cover:
  - the literal Svelte route as scope with an edit guard, and as `file_exists` and `file_missing` conditions;
  - retirement: `file_exists` retires once the file is present, `file_missing` only after the file is removed, and the scope-only rule stays active;
  - rejection of `../outside`, an absolute path, `.env`, a 121-character value, a long nested path and a non-string value;
  - a known `.env` literal used as a condition value;
  - a symlink that escapes the project;
  - a milestone condition still rejecting the path-like value.
- I did not add an optional catch-all test, because that support is another worker's unfinished patch.
- I first ran the new test with identical summaries on the same scope. `remember` treated them as the same rule and replaced one with the other. That is existing behavior, so I gave each rule its own summary in the test.
- I ran `test_ledger`: 18 tests, OK. I ran the full `solution/tests` suite twice. The first run had 1 failure in a different suite (the diff showed a command and scope mapping), from 206 tests, while other workers were editing files. I did not investigate it. The second run was 207 tests, OK, 4 skipped.
- I called `remember` directly on a fresh temporary project with the exact synthetic Svelte filename as scope and `guard=edit`. It stored the scope verbatim and kept the edit guard.
- I did not commit or push.

## Files changed

- solution/scripts/ledger.py
- solution/tests/test_ledger.py
- .worklog/2026-12-04T213718Z-file-condition-literal-paths.md

## Where it stands

Done. The one transient failure in the first full-suite run is unexplained. It did not recur, and I did not trace its cause.

# Non-Git storage boundary fix

## Their words

Fix a confirmed non-Git privacy and isolation defect in the Accord challenge checkout. You are the main Claude Code builder for this fix; maintain your real work log from CLAUDE.md. A separate Codex reviewer reproduced the issue using a temporary fake home: sibling project directories both resolved to a ledger directly under the fake HOME even with CLAUDE_PROJECT_DIR explicitly set to the first project. The fix must be written by you, Claude Code, and tested here with no bespoke credentials, commits or publishing.

[pasted: the rest of the task brief, about 6 lines. It lists the files I own (project.py, ledger.py, their two test files, this entry), the rules for an exported project directory, home/root refusal, the required regression tests, and the test commands to run.]

## What I did

- I read project.py, ledger.py and how hooks, the MCP server and the inspect script call them.
- In project.py I added a short, path-free `StorageDisabled` error. I also added a check that treats the filesystem root, any home directory (the HOME variable and the account's own) and any ancestor of a home as too broad.
- `project_root` now refuses a too-broad cwd before it runs Git or reads any marker. It also refuses a Git top-level that is too broad.
- For non-Git projects it now accepts CLAUDE_PROJECT_DIR as the boundary only when the value is absolute, exists, is not too broad and encloses the cwd.
  - Inside that boundary, a populated nested `.accord` wins. Otherwise the exported directory is the root.
  - Without a usable hint it keeps the old nested-marker walk, but stops before it checks home or root.
- `storage_dir` refuses too-broad roots and a Git directory that belongs to home.
- In ledger.py, `transaction` turns that refusal into a `LedgerError` before it creates anything.
- I added `ProjectBoundaryTests` and `LedgerBoundaryTests`. They use temp dirs with a fake HOME and mocking, and never touch the real home or root.
  - They cover siblings and isolation, nested cwds with and without an empty marker, invalid or unrelated hints, refusal of home/root/ancestors with no writes, Git precedence, and linked worktrees.
  - They also run the hook and MCP server as subprocesses against a fake home.
- I ran the project and ledger test files. All pass, 26 and 13 tests. The full suite, including the wire tests, also passes: 134 tests.
- I did not run the new tests against the old code to confirm they fail there. I skipped it because stashing could disturb other people's edits.
- I made no commits and did not publish. I changed no other agent's files.

## Files changed

- solution/scripts/project.py
- solution/scripts/ledger.py
- solution/tests/test_project.py
- solution/tests/test_ledger.py
- .worklog/2026-12-04T212542Z-non-git-storage-boundary.md

## Where it stands

Done. The tests pass. I have not committed.

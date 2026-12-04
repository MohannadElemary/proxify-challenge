# Historical files helper

## Their words

Add this read-only Git history helper to the Accord plugin. Work in solution/scripts/project.py and solution/tests/test_project.py only, plus your real new Claude worklog. Do not modify hooks or docs. Hooks will call the helper from another in-progress task. Preserve the new non-Git boundary protection and all concurrent edits. No commits/push/publications.

Exact contract: project.missing_historical_files(root, paths) returns a set of original safe canonical project-relative path strings whose directory entries are now genuinely absent and which Git can prove were tracked files. It is used for stale backticked file references in the relevant human CLAUDE.md. Nonexistent future artifacts, directories, currently existing paths, unsafe/private paths or symlinks escaping the checkout and ambiguous filesystem errors must yield no claim. If no safe missing candidates, use zero Git calls. Never accept root/home/ancestor-of-home as a scan root. Be portable to Python 3.9. Strictly bound candidates and past history; no raw file contents, persisted data, network, repo-wide path/history traversal or shell execution. Avoid one Git subprocess per candidate. Use only local metadata. Recommended simple implementation: screen and dedup paths via safe_path/_project_path, require physical absence (lstat; ignore uncertain errors), inspect HEAD plus e.g. 11 earlier first-parent commits using one rev-list --first-parent --max-count=12 HEAD; group exact <oid>:<relative_path> queries in a single git cat-file --batch-check=%(objecttype) invocation via _git(input_data=...). Only a 'blob' for that exact revision/path proves historical file existence, without guessing a destination. Locally tested that cat-file accepts canonical filenames with spaces. Optionally cover index-only tracked-but-missing pre-first-commit files if still bounded and straightforward. Raise no user-visible exceptions on malformed inputs/Git failure, just return no matches. Limit which input items are consumed even for an unbounded iterable; e.g. first 24 references. Keep the result empty for an older deletion outside the bounded history; use fixed caps so calling tests can confirm it. Add targeted tests for old file removed but tracked in HEAD, staged/committed rename/deletion, real future file missing always, directory/future artifact never labeled, current and after restore, nonGit, safe path with spaces, serialized subprocess count constant for several refs, no cross-project data, no output leakage. Run the new tests and full project tests. Do NOT edit other files, except your genuine worklog. No personal path names in worklog. Report exact bounds, test results and design choices.

The prior Claude implementation has finished its edits to project.py and is presently adding boundary regressions to the existing ProjectTests class via Edit. Add your Git helper as a new standalone function (e.g. next to capture_anchor). For tests add a separate HistoricalFilesTests class above the existing ProjectTests declaration; use Edit on that narrow declaration and do not overwrite the whole file. This avoids crossing its in-progress test change. Its module-level imports are shared, use existing imports or a narrow addition.

## What I did

- I added `missing_historical_files(root, paths)` to `solution/scripts/project.py` as a standalone function, with two fixed caps and a small screening helper. I used narrow Edits only, plus one new import (`from itertools import islice`).
- I added a `HistoricalFilesTests` class with 20 tests above `ProjectTests` in `solution/tests/test_project.py`, using one narrow Edit on that declaration.
- One of my new tests was wrong at first: it treated a missing directory name as a non-candidate. I fixed the test, not the helper.
- I ran the new tests (20 pass) and the whole test folder (154 pass). That run includes the other task's in-progress edits as they were on disk at that moment.
- I did not touch hooks or docs, and I made no commits, pushes or publications.

## Files changed

- solution/scripts/project.py
- solution/tests/test_project.py

## Where it stands

Done. The helper and its tests are in the working tree, uncommitted. I did not check Python 3.9 directly because only 3.10 is installed here. I used no 3.10-only syntax.

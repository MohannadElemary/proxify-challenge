# Review and finish the batched Git evidence patch

## Their words

Review and finish this checkout's performance patch for Accord, the Never Say It Twice entry. Codex had already independently drafted the current project.py and ledger.py changes before locating the organizer's more explicit FAQ asking developers to build and test in Claude Code. Do not erase or misattribute that history. You are the main Claude Code conversation for this task. Keep a genuine timestamped worklog according to CLAUDE.md for YOUR actions and attribution.

Sole edit ownership: solution/scripts/project.py, solution/scripts/ledger.py, their tests test_project.py and test_ledger.py, plus your fresh worklog. Other people/processes are concurrently working on the other files. No commits, public posts, external network, or other changes. Review and refine the actual draft for correctness and maintainability. It confines batched index/ref and Git ancestry evidence to one locked transaction. Preserve local repository/worktree isolation, all anchor and condition semantics, tri-state missing/unprovable baseline vs negative ancestry, subfolder scopes, no stored sensitive content or stale cross-request Git caches, and Python 3.9 compatibility. Ordinary Git CLI is the sole external dependency. Repeated hook events should remain fast, particularly 100 filename anchors and 100 concurrent branch-merge conditions sharing a target.

Please implement actual targeted regression tests (using temporary Git checkouts and mocked git invocation count if useful). Include: many tracked file status checks use one limited ls-files call and the next transaction sees index removal; distinct branch tip ancestry with one shared target is batched rather than launching O(rules) subprocesses; a later transaction with a merged + deleted branch retires only the merged rule, not another deleted unmerged branch; unavailable base object must never prove expiry; consider relevant mixed merge/rename cases and minimize extra setup. Examine the predicates and add a refinement if warranted. Run the project and ledger suites with python3 -B. Optionally inspect other owning code read-only to validate this interface; do not edit it. Keep straightforward maintainable code, no arbitrary shell or network execution. Report exactly what you did. Codex is separately timing the real hook subprocess and stressing concurrent actions on disposable fixtures. Use no names of private projects or personal absolute paths in the worklog.

## What I did

- The person told me Codex drafted the existing `project.py` and `ledger.py` changes before this session. I did not verify that and did not touch any history. The batching design (one `ls-files`, one `cat-file --batch-check`, `for-each-ref --merged/--no-merged`, per-transaction `git_evidence`, tri-state ancestry) is Codex's draft. What follows is what I did on top of it.
- I read the draft diff, both modules and both test files. I read `hooks.py`, `actions.py` and `accord_mcp.py` read-only. Every caller runs `refresh` before `recall`, and all use the same `root` object for `transaction` and `status`. The lazy `status()` in `recall` therefore changes no outcome.
- I found the draft correct on the points you listed. Evidence is created per transaction under the lock and never kept afterwards. An unavailable baseline gives `None` and cannot retire a rule. A missing baseline is initialised to the current target and cannot retire a rule either.
- I refined `project.py`:
  - Replaced the magic `base_tips >= 3 and len(tips) > 3` with a named `_BATCH_MIN_RULES` and a precomputed set of tip IDs. Renamed `base_tips` to `demand`.
  - Compared roots with `Path(...)` through `covers()`, so a `str` root and a `Path` root are treated alike.
  - `_check_ancestor` and the batch path now return `None` for anything that is not a full object ID, so no option-like text can reach Git.
  - Added comments on why a failed listing is cached and why batch answers are safe against moving refs.
- I made no edits to `ledger.py`. I only reviewed it.
- I added regression tests, using temporary Git checkouts and a spy on `project._git`:
  - `test_project.py`: 61 tracked anchors, including a subfolder, share one limited `ls-files`, and a fresh evidence block sees an index removal. 100 distinct live branch tips with a shared target make at most 5 Git calls and no `merge-base`, and agree with unbatched answers. An absent or malformed baseline never retires a rule, singly or batched, and a missing baseline is initialised to the current target. A mixed set (merged, renamed then merged, reused name, pending) gives the same answers batched and unbatched, and the reused name adds no evidence.
  - `test_ledger.py` (new `GitLedgerTests`): 30 tracked-file rules cost one `ls-files` per transaction, the next transaction sees `git rm --cached`, and no file body is stored. In a later transaction, a merged-then-deleted branch rule retires and a deleted unmerged one stays active, across two further transactions.
- I mutation-checked the new tests on a scratch copy outside the repo. Each of these fails a test: base ancestry treated as negative on failure, batching disabled, per-path tracked checks, a reused name counted as evidence, and no evidence in `transaction`. One mutation initially survived because my reused-name setup was weak. I fixed the test setup, not the code.
- Results with `python3 -B -m unittest`: `test_project.py` 14 tests OK, `test_ledger.py` 10 tests OK, and the whole `tests/` directory 73 tests OK. Python 3.9 is not installed here, so I only parsed the four files with `ast` at `feature_version=(3, 9)` and grepped for newer APIs. That is not a run on 3.9.
- I tried a wall-clock timing script, but the permission check blocked it, so I took no timings. Codex is doing the real hook timing, and I did not use its results.
- Known limit, left as is: tips of deleted or renamed branches are not live refs, so each still costs one `merge-base` check per event until the rule retires.
- I did not commit, push or use the network.

## Files changed

- solution/scripts/project.py
- solution/tests/test_project.py
- solution/tests/test_ledger.py
- .worklog/2026-12-04T205831Z-batched-git-evidence-review.md (this entry)

## Where it stands

Done for my part. The suites pass, nothing is committed, and the other files were not edited. Still open: Codex's real-hook timing and concurrency stress, a run on a real Python 3.9, and the per-event `merge-base` cost for deleted-branch rules.

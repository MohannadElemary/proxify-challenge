# Unborn gitlink fix

## Their words

A new focused real-Git QA probe found one defect in your optional unborn-HEAD fallback. In a new git repo, create an empty tree via git mktree, a commit object via git commit-tree (no ref points at it), and stage it with git update-index --add --cacheinfo 160000 <oid> submodule. No physical submodule exists. missing_historical_files(root, ["submodule"]) currently returns {"submodule"}. Gitlinks are directories, so that is a false stale-file claim. Please fix only the index fallback in project.py by requesting git ls-files --stage -z --cached -- <candidates>, parsing the actual mode, stage and exact path without loading any file contents (normal files and symlinks represent blobs, gitlinks and trees do not). Retain bounds and privacy checks; a missing/unparseable result must produce no claim, and mixed index stages should not make unsupported claims. Add one concise real-git regression to test_project.py for both a staged file and a staged gitlink in an unborn project. Update relevant mock expectations only if necessary. Maintain an honest fresh worklog per CLAUDE.md. Run the targeted and full project tests. No commits or publications or edits to other files. The preceding bug report comes from a separate reviewer; report what you verified.

## What I did

- I first wrote a real-Git regression (staged gitlink plus a staged file, unborn repo). It failed on the old code with the reported false claim of `submodule`, so I reproduced the reviewer's defect myself.
- I changed only the index fallback in `solution/scripts/project.py`. It now runs `ls-files --stage -z --cached -- <candidates>` and a new `_staged_files` helper parses mode, stage and exact path. A path counts only when every entry for it is stage 0 with mode 100644, 100755 or 120000.
- Gitlinks, trees, unmerged stages and unparseable or missing output give no claim. The bounds, root checks and the 3-call limit are unchanged.
- I added a second test that uses mocked Git output (none, empty, garbage, a bad stage, mixed stages 0 and 2). It was not requested; it is small.
- The targeted tests pass (22). The full run has 1 failure, `test_wire.ManifestTests.test_manifests_and_hook_wiring_match`. It expects the PostToolUse matcher to be Bash, Read and Grep only, but the matcher now includes Edit, Write, MultiEdit and NotebookEdit. That is hook wiring, not my files. It passed in my earlier run, so I believe the other in-progress task changed it, but I did not check who did. I did not touch it.
- I made no commits or publications.

## Files changed

- solution/scripts/project.py
- solution/tests/test_project.py

## Where it stands

My part is done. The full suite is not green because of the hook-wiring test described above, which I did not touch.

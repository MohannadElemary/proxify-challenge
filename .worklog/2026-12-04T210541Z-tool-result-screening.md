# Tool-result screening, capture gate, nested-console recall

## Their words

Mohannad asked for project-wide stress testing and adjustments, then an independent Opus review. Work from this repository in Claude Code, using CLAUDE.md for your honest work log. The Codex coordinator and helper agents reproduced issues independently. Other live Claude processes own changes to privacy/turns, actions, and project/ledger. You own only solution/scripts/hooks.py, solution/hooks/hooks.json, solution/tests/test_wire.py and your worklog entry. Do not commit or publish. Implement and test the following evidence-driven changes.
The earlier pre-tool hook silently assumes there are no secrets when a dotenv scan fails in a turn that began clean. On scan error pass None to taint_tool so it revokes the existing clean flag. A sensitive item can also be presented in read/grep/bash output from an ordinary file; nothing in the tool path necessarily looks private. Analyze safe, bounded PostToolUse and PostToolUseFailure responses locally and ephemerally BEFORE any subsequent remember or failure learning; never persist/echo raw outputs, paths, session ids, secret values or any derived hashes of output. Skip scanning phantom fields/file names that cause obvious false positives; avoid triggering on unrelated tool protocol metadata. Don't let interrupted or tainted commands create or later resurrect a pending failure; handle unsupported/background results such that they can't bridge unrelated command pairs. Coordinate with existing turns.py taint_tool + state's failures session hash, avoid unnecessary repeated IO. Cover normal non-secret tool use, known literal in ordinary tool result, newly unreadable dotenv, conversation and command history free of canary. Make failure-denial on the MCP remember path dependable if an inspection is unavailable. Keep ordinary Bash success behavior on the installed CLI.
Additional tests from inspection: a previous session scoped rule can disappear from the hook when starting in a nested console. Existing cwd_scope and per-worktree logic should keep working. UserPromptSubmit and PreToolUse should avoid scanning/keeping unrelated evidence when possible.
Apply focused practical changes, no wholesale new system. Wire suite and work log. When you are finished report exact changed behavior and tests. Only write what happened during this conversation.

## What I did

I read hooks.py, turns.py, actions.py, privacy.py, ledger.py, project.py and test_wire.py. The Codex coordinator and helper agents reproduced the issues before I started; I did not see their work and did not use helper agents myself.

I reproduced the nested-console problem myself with a probe script. A rule scoped to `web/checkout` was found from the project root and from inside `web/checkout`, but not when a prompt like "tweak the checkout button" came from `web` or `docs`. The cwd hint was passed to `recall` as an explicit path, which rules out any rule outside it.

I changed `hooks.py`:
- PreToolUse: the dotenv scan only runs when the turn is still clean. A failed scan now passes `None` to `taint_tool`, which revokes the clean flag. An exception inside the scan or `taint_tool` also revokes it. Guard and recall errors after that no longer discard the verdict, because the verdict is saved first. `_refresh` only runs for Bash and edit tools.
- PostToolUse (Bash, Read, Grep) and PostToolUseFailure (Bash): the result is screened before anything is learned. Only content fields are read: `stdout`, `stderr`, `content`, `file.content` and the failure `error`. File names, `filePath`, `filenames` and protocol fields are skipped. A result is unsafe if it contains a known dotenv value (`contains_known_secret`), a provider-shaped credential, a private-key header or a credentialed URL. It is also unsafe if it is over 512 KiB or the dotenv scan fails. Generic hex and digit runs are not treated as secrets, so commit ids and timestamps stay ordinary. Unsafe results only clear the turn's clean flag through `taint_tool(..., None)`. Nothing from the result is stored, printed or hashed. Read and Grep results with no text do not open the ledger.
- Pending failures: a turn that is not clean drops the session's pending failure (key is the same sha256[:20] as `actions._digest`). So do interrupted failures and background, interrupted, `is_error` or non-object Bash results. An `observe_command` error revokes the turn and drops the pending failure. This stops a tainted or unsupported command from creating a failure, or from resurrecting one in a later clean prompt.
- UserPromptSubmit: if the new prompt is not clean, the pending failure is dropped. `mark_turn` errors revoke the turn. If recall fails, the verdict is still saved. When the folder is a hint, a second unhinted `recall` is merged in (capped at 4), so rules below or beside the folder are not lost.
- Capture gate for `remember`: it now runs before any other input check, so a non-dict `tool_input` no longer skips it. A SIGALRM deadline (6s, lowered with `ACCORD_GATE_SECONDS` for tests) turns a stuck ledger lock into a denial before Claude Code's 10s hook timeout. Input that cannot be parsed (including deeply nested JSON that raised `RecursionError`) is denied if it mentions the tool name. Output encoding errors fall back to ASCII JSON and the process always exits 0.

I changed `hooks.json`: PostToolUse matcher is now `Bash|Read|Grep`. PostToolUseFailure stays `Bash`.

I changed `test_wire.py`:
- Harness: `hook()` can take `script` and `env`; `Project` records everything the hook printed.
- `ToolResultWireTests`: ordinary use stays clean and still learns a repair; a known literal in Bash, stderr, Read, Grep or a failure error revokes capture; credential-shaped output with no dotenv file revokes while commit ids do not; a dotenv that becomes unreadable revokes before and after a tool runs; a tainted failure is not resurrected by a later clean prompt; a failure whose own output leaks is not remembered; background, interrupted, error and non-object results cannot bridge; nothing derived from results is persisted; other sessions are unaffected.
- `RecallScopeWireTests`: a nested console still recalls scoped rules; linked worktrees keep separate ledgers.
- `CaptureGateWireTests`: malformed events, unreadable ledger, unparseable input, hooks.py without its siblings, and a stuck lock all deny.
- Manifest test: PostToolUse and PostToolUseFailure matchers.

Results: the full suite (`python3 -B -m unittest discover -s solution/tests`) ran 115 tests, all passing. Against the committed `hooks.py` in a throwaway copy, the new wire tests give 21 failures and 2 errors. The ones that still pass on the old file are regression guards.

I could not run `./check` or `claude` (both needed approval). I ran `./check`'s secret pattern with Grep over `solution/` instead: no matches. I have not tried the live CLI, so its real `tool_response` shapes for Bash, Read and Grep are unverified; `hooks.py` still requires `interrupted` to be exactly `false` for a Bash success, as before.

Side effect worth knowing: a dotenv value that is a common word (for example `true` or `local`) counts as a known literal. A result containing it as a whole word revokes the turn, as prompts and tool input already do.

## Files changed

- solution/scripts/hooks.py
- solution/hooks/hooks.json
- solution/tests/test_wire.py
- .worklog/2026-12-04T210541Z-tool-result-screening.md

## Where it stands

Done and tested as described above. Not committed or published, as asked. Not done: the independent Opus review, a run of `./check`, and a trial on the installed CLI. Other owners' files (privacy/turns, actions, project/ledger) were only read.

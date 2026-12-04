**Their words:**

Complete the code review follow-up for structured command-family rules. You are the installed Claude Code builder working in the challenge repo. Only edit solution/scripts/actions.py and solution/tests/test_actions.py plus the normal truthful CLAUDE.md work log. No commits or publishing. The earlier Claude pass changed the same module for human-authored Markdown rules and command observations. Reuse its implementation. A peer owns the new privacy.safe_command fixed vocabulary for the whole manager families (npm, yarn, bun, pnpm) and for specific migration holds: php artisan migrate, python manage.py migrate, python3 manage.py migrate and rails db:migrate. You must NOT edit privacy.py or the manifest.

When the user's conversational agreement has a structured ledger rule guard="command" with command equal to just one of those manager names, it must match an actual invocation of that manager including ordinary install/add and any arguments the written broad ban can detect, even when another specific dev command is recognized. Never use or store raw operands to make that decision, never use a family-only name for repair learning, and never broaden a structured `npm test` rule into a ban on npm install. A command guard for one of those literal migration commands must recognize simple real invocations, including a conventional --force/--no-interaction/--database= argument, without ever storing or echoing the argument. Do not treat help/status/pretend as applied migrations, do not turn these actions into observations, and do not run real migrations. Preserve current scope handling and all safeguards. Prove these with narrowly scoped tests (including adjacent folder/command and private operand negatives). Use python3 -B unittest locally, and report verified results. If peer edits in progress briefly break unrelated tests, mention that accurately.
One independent QA probe identified an uncovered write: bare `tee file` truncates on EOF, and `tee -a file` opens a literal write target even without an echo/printf pipeline. Extend the existing tee target helper for a direct tee call without accidentally treating an arbitrary producer/pipeline, dynamic path or stdin data as a filename. Add a negative quoted/readonly example, and a focused direct tee regression, alongside the requested structured manager/migration guards. Privacy owner confirms bare npm may be accepted as a literal only for an explicit family ban; ensure an unrecognized npm invocation never learns or pollutes command signatures or broadens an npm test-only rule.
The real host showed `Do not use npm in .. See CLAUDE.md.` for the root folder. Make the root message readable (e.g. "in this project") and keep nested relative folder names. No need for names/paths from the invocation.
One defensive robustness note: _restriction uses NUL-delimited indexes internally, and presently runs before safe_text(line). Skip any input line containing that sentinel before masking, or admit safe_text first, so a malformed file cannot throw and disable other normal guards.

**What I did:**

- I changed `preflight` in `actions.py`: a structured command rule whose command is exactly npm, pnpm, yarn or bun now matches when the existing `_managers` detector finds that manager in the rule's scope. Every other hold still needs an exact match.
- In `_runner_command`, a bare manager name never serves as the base of a longer command. As a result, `npm install x` or `npm src/a.test.js` gets no signature.
- I added literal migration arguments, accepted for guards only: `--force`, `--no-interaction`, `-n`, `--noinput`/`--no-input`, and `--database=<plain>`. `rails db:migrate` takes no arguments. The guard returns only the base command. `--pretend`, `--plan`, `--check`, `--help`, `:status`, `../` values and other operands do not match.
- `observe_command` now drops family names and migration commands, so they are never learned.
- I split the tee check into a new `_tee_files` function, used for both direct `tee [-a] file` calls and the existing constant echo/printf pipelines. Input redirects, `$`, backticks, other options and non-plain names are rejected.
- `_written_rules` now skips any line containing a NUL. I confirmed that `_restriction` throws IndexError on such input without this check.
- The root message already said "in this project" in the current uncommitted code from the earlier pass. I added tests for the root and nested ("ui/web") messages.
- In `test_actions.py` I moved `tee ui/banner.txt` from the non-write list to the writes, and added 6 tests: direct tee, structured family ban, family names never teach or broaden, structured migration holds, written migration ban and root message, and the NUL line.
- Results: `python3 -B -m unittest tests.test_actions` gave 39 OK. Of three full discover runs, the first had 8 failures (the names weren't printed in that run). The second showed one test_wire error, which passed when I ran it alone. The final run gave 217 OK. A peer was editing and committing hooks.py, test_wire.py, ledger.py and project.py in the meantime, so I believe those were transient, but I did not prove it. I did not run any real migration.

**Files changed:**

- solution/scripts/actions.py
- solution/tests/test_actions.py

**Where it stands:**

Done for my two files. I made no commits. Limitations:

- `tee file <<EOF` heredocs and arbitrary producers piped into tee are still not recognized as writes.
- Migration positional arguments (for example a Django app label) are not matched.

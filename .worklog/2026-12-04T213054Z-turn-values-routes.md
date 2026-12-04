# Turn values, route paths and command fingerprints

## Their words

Address three related privacy-module/turn-admission review items in this isolated checkout. The project owner is coordinating other workers on hooks.py, actions.py, ledger.py, project.py and docs: do not edit those files. Your edits are limited to solution/scripts/privacy.py, solution/scripts/turns.py, tests/test_privacy.py, tests/test_turns.py under solution, and the truthful root Claude worklog. No commits, staging or network calls by the plugin.
1. known_secret_values(root) remains exhaustive and unchanged for persistence/derived action validation. Expose known_turn_values(root), same scan bounds and errors, used by mark_turn and by the hooks owner for transient tool/input/output screening. For turn taint only, allow a SMALL fixed set of entirely public common literals when every occurrence came from an explicit recognized non-secret config key and expected enum e.g. APP_ENV or NODE_ENV=local/test/development/production/staging, APP_DEBUG/DEBUG=true/false/0/1, and optional exact APP_NAME=Laravel as a public named framework default. No special treatment for neutral-looking or unknown keys or any secret-bearing key, even if weak value is 0, true, test, or uses different case. Never exclude literal values at persistence. Keep parser readable and dependency-free: a simple approach uses the existing assignment parser plus a full-line, exact known-key / public-value eligibility check, skipping ONLY that simple assignment during the turn-only pass. Preserve multiline quote state and treat unsupported or compound assignments conservatively, with private literals taking precedence across duplicate assignments/files. No cache, dotenv omission or shell evaluation. Avoid broad exemptions for arbitrary words or prefixes. Add negative tests for mirrored values under private/unknown keys (including different-case with common-value matching), malformed compound assignment and quoted/multiline values, as well as true/0/test in ordinary prompts and outputs. Use real synthetic temporary dotenv files. Verify a complete persistence scan still rejects weak literals via real ledger writes and, with current code, an automatic pending command candidate containing e.g. test is rejected. Do not edit the checker. The other worker owns hook call-site integration.
2. Support commonly named literal route components +page.svelte, (group), [id], and @scope/packages in safe_path without executing glob/shell patterns. Use a narrow component grammar; preserve containment and rejection for glob syntax (*, ?, bracket ranges/negation, ambiguous partial bracket names), absolute/escaping paths, protected/sensitive names and control characters. Verify ordinary modern routed paths, safe real project anchor capture, and traversal/credential controls. [ab] as a complete identifier in brackets is a legitimate literal parameter indistinguishable from [id]; earlier wildcard tests can use a true bracket range/negation instead if needed. No speculative optional extensions required.
3. Admit these exact new fixed safe command fingerprints in safe_command: uv run pytest, npx vitest run, go test ./..., bare npm/pnpm/yarn/bun for guards, php artisan migrate, python manage.py migrate, python3 manage.py migrate, rails db:migrate. No arbitrary operands, flags, mutations, expansion, or shell compounds for storage. These are only compared/validated, never executed. Add short positive/negative table-driven tests including appended options and arguments. Preserve prior cases.
Run targeted regressions and report their results. Keep your log filename short using plain nouns, no long slug containing the substring sk-. No user passwords, personal paths or client data.

## What I did

I read privacy.py, turns.py, their tests and the call sites in actions.py, ledger.py and project.py (read only).

1. In privacy.py I added `known_turn_values(root)`. It shares one scan helper with `known_secret_values(root)`, so bounds and errors are identical, and the exhaustive function still returns every literal. During the turn pass only, a complete line of exactly `[export ]KEY=value` (optionally quoted on one line) is skipped. The key and value must both be in a small fixed table: APP_ENV/NODE_ENV with local, test, development, production or staging; APP_DEBUG/DEBUG with true, false, 0 or 1; APP_NAME with Laravel. Keys and values are case-sensitive. Any other line is parsed as before, including continuation lines of quoted values, so private literals win across duplicates and files. In turns.py, `mark_turn` now uses `known_turn_values`.
2. I rewrote `safe_path` to accept four whole-component forms: `+name`, `(group)`, `[identifier]` and `@scope`. The decoration is stripped and the name is checked with `safe_text`, so protected and sensitive names stay rejected. Ranges, negation, partial bracket names such as `file[ab].txt` and `[id].tsx`, `[[x]]`, `[...x]` and dotted or spaced forms are rejected. `[ab]` is now accepted, as you said.
3. I added the eleven fixed fingerprints to the `_STANDALONE` set in `safe_command`. Anything appended to them is rejected.

I added tests in tests/test_privacy.py and tests/test_turns.py, and changed two old tests: `src/[ab]` became `src/[a-z]` in the rejection list, and the nested-dotenv turn test uses a private key `SITE_MODE=local` instead of `APP_ENV=local`, because `APP_ENV=local` is now public for turns. The new tests cover temporary dotenv files, real ledger writes that reject test/true/local/0/Laravel, an observed failing `npm test` that is not kept as a pending candidate when `.env` has `APP_ENV=test`, and anchor capture of a real routed path with a Git literal-match check. As a sanity check I made the exemption over-broad in a scratch script outside the repo, and 83 tests failed. I deleted the script.

I ran `python3 -m unittest discover -s tests` in solution/: 139 tests, all passing. I did not run `./check` because the run was not approved, and I did not edit it. No commit, no staging, no network.

Two things for the owners of the other files. `_runner_command` in actions.py now treats bare `npm`, `pnpm`, `yarn` and `bun` as base commands, so an input like `npm src/x.js` can map to a bare `npm` guard command. Hooks should switch its transient screening to `known_turn_values`.

## Files changed

- solution/scripts/privacy.py
- solution/scripts/turns.py
- solution/tests/test_privacy.py
- solution/tests/test_turns.py
- this work log entry

## Where it stands

Done for my part. Hook call-site integration, which belongs to the other worker, is not started. `./check` has not been run by me.

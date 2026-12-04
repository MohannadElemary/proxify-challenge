# Memory privacy and turn admission: regression tests and fixes

## Their words

Implement and run targeted regression tests for memory privacy and turn admission in solution/tests/test_privacy.py and solution/tests/test_turns.py. The current nested dotenv scan and admission changes already landed through Codex before this Claude Code pass; review them carefully and directly fix remaining bugs in solution/scripts/privacy.py and solution/scripts/turns.py as needed. Other workers own hooks, ledger, docs and other tests; do not edit them. Use only synthetic data in temporary local fixtures, no external calls or API keys from this plugin. From this root checkout maintain your normal starter work log, describing your own contribution accurately. No commits or staging. Cover nested root + packages/web/.env.local closures (.env values may be ordinary short words), real project-relative paths and no symlinks outside, two separate project/session ledgers, non-Git fixtures, skipped vendor/metadata vs source, forced scan budget overflow failing closed. Exercise short-word boundary behavior (localization when APP_ENV=local versus literal local), technical terms like primary key/foreign key, design tokens, generic no-literal 'Never log credentials.' vs adjacent actual disclosures; detect short natural credentials in both the final write validator and raw prompts, e.g. 'The shared login code is thyme', 'Use mint to log in', and ordinary config. Test read tool/prompt taint, no raw persisted values, None scan outage revoking until a fresh clean turn. In privacy.py check low-entropy dotenv parsing edge cases like quoted variable identifiers, common export/delimiters, and avoid silent losses on malformed quoted/unsupported assignments without executing shell. If appropriate improve structural sensitive tool argument JSON labels: auth/password/privateKey etc. Ensure permit reasonable non-sensitive code and reject raw secrets. All synthetic token examples must remain split in source to satisfy ./check. Local stdlib only. Report what you independently changed and which tests passed. No unrelated edits.

## What I did

I read privacy.py, turns.py and their tests, then probed the existing behaviour with throwaway scripts in a temp folder outside the repo. I fixed the gaps I found myself in privacy.py and turns.py, then wrote the new tests.

Fixes in `solution/scripts/privacy.py`:
- Dotenv parsing no longer drops values. Double-quoted identifiers (`"KEY"=v`), `v;`, text after a closing quote, a second assignment on the same line, `${X:-default}` defaults, and unsupported forms (`declare -x`, `set`, `export A B=v`, stray prefixes) are now kept as literals. Nothing is evaluated. An unterminated quote still raises, so the scan fails closed.
- A directory named `.env` or `.env.*` (for example a virtualenv) is skipped. Before, it made the whole scan raise.
- Known-value matching is now NFKC- and case-insensitive. The short-word boundary rule covers any alphabetic word of six characters or fewer, not only ASCII. `None` values are accepted.
- Natural-credential patterns now also catch `to sign-in`, `to login`, `to log-in`, `log into`, `log on`, `authenticate`, `unlock`, up to two filler words (`Use the shared X to log in`), `type`, and `login word/key/secret`.
- The "Never log credentials." exemption now works per sentence. A policy sentence followed by a real disclosure is still rejected, and two policy sentences in a row are allowed.

Fix in `solution/scripts/turns.py`:
- Tool-argument JSON field names are now checked structurally: `auth`, `password`, `pwd`, `passcode`, `privateKey`/`private_key`, `x-api-key`, `clientSecret`, `credentials`, `pin` and similar, plus camelCase and snake_case variants. A non-empty value under such a name taints the turn, even a plain word. `author`, `max_tokens`, `token_usage` and empty values stay allowed.

Tests I added:
- `test_privacy.py`: nested dotenv closure, short-word boundaries, skipped vendor and metadata directories, directory and file symlinks, five forced budget overflows, dotenv parsing edge cases, short natural credentials in both `safe_text` and `sensitive_input`, ordinary language, and project-relative paths.
- `test_turns.py`: nested admission in a non-Git folder, two separate project and session ledgers saved through the real ledger transaction (no raw values or session ids on disk), scan-outage recovery on a fresh clean prompt, read-tool taint, structural field names, and non-sensitive code.

Test runs, all from my own shell:
- `test_privacy` and `test_turns`: 29 tests, OK.
- `test_privacy test_turns test_ledger test_project test_wire`: 72 tests, OK.
- The full discover run showed 2 failures in `test_actions.py`. They come from `_UNKNOWN` being undefined in `actions.py`, which another worker is editing. I did not touch either file.
- I did not run `./check` because it needs approval here. I ran its secret regexes over `solution/` with Grep and got no matches.

No helper agents were used. I did not commit or stage anything.

## Files changed

- solution/scripts/privacy.py
- solution/scripts/turns.py
- solution/tests/test_privacy.py
- solution/tests/test_turns.py
- .worklog/2026-12-04T210013Z-privacy-turn-regression-tests.md

## Where it stands

Done for my files. One open point belongs to the hooks owner: `hooks.py` line 204 still passes `()` to `taint_tool` when the dotenv scan fails. The `None` outage path in `taint_tool` is tested, but the hook does not use it yet.

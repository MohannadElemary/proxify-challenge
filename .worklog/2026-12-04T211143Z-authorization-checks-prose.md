# Permit "authorization checks in policies" prose

## Their words

Implement one narrowly verified false positive in Accord privacy admission. The public programming statement “Keep authorization checks in policies when editing a training plan.” is rejected by both safe_text and sensitive_input. Permit this benign vocabulary in context. Keep literal matching, generic standalone Authorization, short raw Authorization: value, Authorization value, and structural sensitive header logic rejecting exactly as before, including the header Authorization: checks in policies and the space-delimited Authorization checks header/value form by itself. Prefer permitting only the demonstrated plain prose construction with sufficient unambiguous context; do not accept general auth-related phrases. Tests must cover both admission layers, non-empty known literal still blocking, and a separate raw header adjacent to valid wording. Use only synthetic public examples. Make the minimal isolated code plus targeted regression test in the appropriate files. Run targeted tests, and write your truthful normal starter worklog for this root Claude Code session per CLAUDE.md. No commit/push; those steps will be handled after independent checks.

## What I did

I added one regex, `_AUTHZ_PROSE`, to `solution/scripts/privacy.py`. `_credential_text` now drops a whole sentence only when it matches "keep authorization checks in policies when editing/changing/updating a/an/the <one or two lowercase words>" and nothing else. Both `safe_text` and `sensitive_input` use `_credential_text`, so both layers get the fix. Known-literal matching runs on the raw text and is untouched. Other patterns still run on the original text where they apply.

I added `AuthorizationProseTests` to `solution/tests/test_privacy.py`:
- The prose passes both layers.
- Ten near-misses are rejected by both layers. They include bare "Authorization", "Authorization: abc", "Authorization abc", "Authorization: checks in policies", "Authorization checks header", the prose without its context clause, and the prose next to a raw header on the same line or on a separate line.
- A non-empty known literal ("policies" or "training") still blocks the prose in `sensitive_input`.

I ran `python3 -m unittest discover -s tests -p test_privacy.py` from `solution/`: 25 tests, OK. I did not run the other suites or `./check`. No helper agents, no commit or push.

## Files changed

- solution/scripts/privacy.py
- solution/tests/test_privacy.py
- .worklog/2026-12-04T211143Z-authorization-checks-prose.md

## Where it stands

Done and unstaged, pending independent checks. The exception is narrow by design: reworded versions such as "Keep authorization checks in policy classes" are still rejected. The last words of the sentence are any one or two lowercase words, so a literal placed there is caught only by known-literal matching.

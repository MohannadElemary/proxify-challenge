# Apply the authorization mask per sentence, before joining

## Their words

One independent control shows that sensitive_input("Authorization\\nchecks") with a real newline is incorrectly allowed: _credential_text splits the original then rejoins retained sections with a space before the noun-pair match. Apply the authorization noun masking per original sentence/line before joining them so no association can ever be synthesized across a removed clause or newline. Add a direct regression on both layers for the true newline between the two words with no colon, and verify all existing controls and paraphrases. Hold the scope there; truthful worklog. No commit.

## What I did

In `solution/scripts/privacy.py` I changed `_credential_text` so that `_AUTHZ_NOUN` is applied to each sentence or line right after the split and the policy-clause removal. The retained pieces are joined with a space only after that, and `_TECHNICAL_TERM` still runs on the joined text. A pair can no longer form across a line break or across a clause that was removed.

In `solution/tests/test_privacy.py` I added four cases to `STILL_BLOCKED` in `AuthorizationProseTests`. That list is run through both `safe_text` and `sensitive_input`, and each must be rejected by both:
- "Authorization\nchecks"
- "Authorization\nchecks in policies"
- "Authorization\r\ncheck"
- "Never log credentials. Authorization\nchecks"

Before the test run I also called both functions by hand on four texts. "Authorization\nchecks", "Authorization\n checks" and "Authorization. checks" are rejected by both layers. The plain "Authorization checks" is accepted by both.

I ran `test_privacy.py` (26 tests, OK) and `test_turns.py` (9 tests, OK). The existing controls and paraphrases are in that file and they pass. I did not run the other suites or `./check`. I did not run the new cases against the old code, so I have not seen them fail before the fix. `safe_text` rejects any control character, including a newline, so on that layer the new cases would fail regardless of the fix. `sensitive_input` is the layer that depends on the change. No helper agents, no staging, no commit or push.

## Files changed

- solution/scripts/privacy.py
- solution/tests/test_privacy.py
- .worklog/2026-12-04T211634Z-mask-per-sentence-not-after-join.md

## Where it stands

Done and unstaged, pending independent checks. The gap from my previous entry is unchanged: a short raw value after the space-delimited compound, such as "Authorization check thyme", is still treated as prose.

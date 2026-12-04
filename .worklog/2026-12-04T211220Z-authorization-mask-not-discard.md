# Mask only the word "authorization" instead of discarding the sentence

## Their words

Independent review found a real regression: “Keep authorization checks in policies when editing the password thyme.” presently passes both paths because _AUTHZ_PROSE discards an entire sentence containing arbitrary nouns. Repair this before commit. Replace/mask only the public term “authorization” (or the fixed public prefix) in this precisely identified idiom and retain all other words for the original detectors. Keep it simple; do not discard arbitrary verb/object text or hardcode “training plan”. Add the confirmed same-sentence credential case to the regression. Keep previous controls and scope. Update the starter worklog truthfully and rerun privacy plus turns tests.

## What I did

I changed `_AUTHZ_PROSE` in `solution/scripts/privacy.py`. It no longer discards a sentence. It now matches only the word "authorization", and only when "keep " comes right before it and " checks in policies when editing/changing/updating a/an/the " follows. `_credential_text` replaces that one word with "identifier" and leaves every other word for the existing detectors. I rewrote the file with a small Python script, then read the diff to check it.

In `solution/tests/test_privacy.py` I added two cases to the must-block list: "Keep authorization checks in policies when editing the password thyme." and the same sentence with "token" in place of "password". Earlier controls are unchanged: the plain prose passes both layers, the raw-header cases block, and known literals block.

I ran `test_privacy.py` (25 tests, OK) and `test_turns.py` (9 tests, OK) from `solution/`. I did not run the other suites or `./check`. The Claude Docs MCP tools came and went during this turn, and I did not use them. No helper agents, no commit or push. This is a new entry because earlier entries are never edited.

## Files changed

- solution/scripts/privacy.py
- solution/tests/test_privacy.py
- .worklog/2026-12-04T211220Z-authorization-mask-not-discard.md

## Where it stands

Done and unstaged, pending independent checks. The idiom no longer hides other words, so a credential word in the same sentence is caught. A bare unlabelled literal such as "editing the plan thyme" is not covered by the existing detectors in this phrase. Only known-literal matching would catch it.

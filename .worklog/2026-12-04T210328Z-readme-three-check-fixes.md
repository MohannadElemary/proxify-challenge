# README: three check fixes

## Their words

Edit README.md to fix three checks on the draft. The full suite is still growing, so remove the hardcoded number of tests and runtime. Remove the unsolicited endorsement disclaimer. Credit how the video appears: a terminal rendering live tool events and answers from real Claude Code sessions with model waits shortened. Keep this simple and clear, with no claim of a stock interactive UI. Compress the privacy section so the source-based guarantees and limitations fit in two short paragraphs; distinguish known dotenv literals from credential-shaped material detected elsewhere; the output limit uses Python string length rather than encoded byte length, so avoiding sizes there is fine. Preserve the precise installation and verification instructions and the rest of the solution. No commit. Keep the worklog truthful and succinct.

## What I did

- I removed the test count and runtime from the Verification section. It now says the unit tests use only the standard library. The commands are unchanged.
- I removed the endorsement disclaimer.
- I reworded the demo credit as a terminal rendering of live tool events and answers from five real Claude Code sessions, with model waits shortened. It makes no claim about the interface. This wording comes from your message. I did not watch the video.
- I compressed "Privacy and limits" into two paragraphs, checked against `privacy.py`, `hooks.py` and `turns.py`. The first covers guarantees and separates known `.env` literals from pattern-detected credential-shaped material (broader for prompts and inputs, narrower for results). The second covers the limits: heuristic detection, the bounded scan failing closed, folders skipped by name, `.gitignore` not consulted, and results over a character limit counting as unsafe. I dropped the numeric bounds, including the 512 KiB figure.
- I moved the recall and guard limits paragraph under its own "Limits" heading so the privacy section stays at two paragraphs. Its text is unchanged.
- I did not run the tests this time. I did not commit.

## Files changed

- README.md
- .worklog/2026-12-04T210328Z-readme-three-check-fixes.md (this entry)

## Where it stands

Done and uncommitted.

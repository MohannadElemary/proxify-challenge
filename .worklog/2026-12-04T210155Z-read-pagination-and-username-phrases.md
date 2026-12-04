# Read pagination false positive and username-style disclosures

## Their words

One more reproducible false positive to fix directly with a focused test: if a dotenv fixture contains FLAG=0, taint_tool on Claude Read arguments {"file_path":"docs/formatter.md","offset":0,"limit":200} suppresses an otherwise clean turn. Recognize numeric-only Read pagination metadata in the file_path/offset/limit tool shape, leaving marker detection on paths, texts, custom numeric arguments and credentials such as numeric pin intact. Also check "Connect with username mint" or a natural staging-login example for both raw and persisted privacy classification; add narrowly if needed. Keep all edits in the same four privacy/test files or the normal accurate worklog, no commits, and run the tests.

## What I did

I reproduced the report, then fixed it myself in `turns.py`: when the tool input is exactly the Read shape (`file_path` plus optional `offset` and `limit`), non-negative integer `offset` and `limit` are no longer checked against dotenv values. The path is still checked. Any extra field, a string, float or negative number, or a numeric `pin` still counts.

I probed username-style phrasings with `safe_text` and `sensitive_input`. "Connect with username mint", "Staging login: ann / mint", "Log in to staging as ann with mint", "Sign in as mint" and "Username: mint" passed both checks. I added narrow patterns in `privacy.py` for them. "Connect with the formatter" and "The staging login is mint" behave as before. "Use the staging login mint" is still not caught, and neither is "The staging username is mint".

I added tests in `test_privacy.py` and `test_turns.py`. While doing so, two of my own test expectations were wrong and I corrected them. A sample I had added, "Log in with SSO", was already flagged by an older pattern, so I removed it. Bool and negative offsets carry no marker, so I dropped those cases.

The suites test_privacy, test_turns, test_ledger, test_project, test_wire and test_actions pass in my own run: 98 tests, OK. I did not run `./check`. No helper agents, no commits.

## Files changed

- solution/scripts/privacy.py
- solution/scripts/turns.py
- solution/tests/test_privacy.py
- solution/tests/test_turns.py
- .worklog/2026-12-04T210155Z-read-pagination-and-username-phrases.md

## Where it stands

Done. Two gaps remain, both left unfixed because a broader pattern would flag ordinary prose: "Use the staging login mint" and "The staging username is mint".

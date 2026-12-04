# Close two natural-language false negatives

## Their words

Close the two specific natural-language false negatives you reported, with small changes and focused cases: The staging username is mint; Use the staging login mint. A literal-bearing username copula/assignment is structurally distinct from login page layout. For the imperative staging-login shape preserve ordinary login page/flow/layout/form language via a narrow exception only where needed. Exercise both admission functions and confirm each associated legitimate phrase still passes. Do not attempt general arbitrary-secret classification. Use the normal truthful Claude log, same owned files only.

## What I did

I added two narrow patterns to the natural-credential regex in `solution/scripts/privacy.py`:
- `username is/was/will be <word>`, with an exception for common ordinary continuations such as required, optional, unique, case, not, stored, shown, empty and invalid.
- `use/enter/try [the/our/shared/team] [one word] login <word>`, with an exception when the next word is page, flow, layout, form, screen, button, link, route, handler, view, template, component, logic, test, redirect, error, copy, text or style.

I added focused cases to `solution/tests/test_privacy.py`. They run through both `safe_text` and `sensitive_input`, because the existing test classes call both functions. These must be rejected: "The staging username is mint", "The shared user name was thyme", "Use the staging login mint" and "Try our shared login thyme". These must still pass: "The username is required", "The username is case insensitive", "Use the login page layout", "Use the staging login flow", "Use the login form component" and "Use the login".

My first full run of the six suites showed one failure and one error in `test_wire`. I re-ran `test_privacy` and `test_turns` alone (31 tests, OK) and then all six suites again (115 tests, OK). I did not find what caused the transient failures. Other workers were editing files at the same time. I did not run `./check`. No helper agents, no commits.

## Files changed

- solution/scripts/privacy.py
- solution/tests/test_privacy.py
- .worklog/2026-12-04T210347Z-username-and-staging-login-phrases.md

## Where it stands

Done. Both phrases are now rejected in both checks, and the legitimate phrases above still pass. The exception lists are finite, so an unlisted continuation like "Use the staging login mint" with a different ordinary word would still be flagged. The transient `test_wire` failure is unexplained.

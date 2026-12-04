# Word boundary on "keep", narrow to "editing", move test class to the end

## Their words

Final small cleanup from independent review. The negative lookbehind immediately before authorization is redundant because the previous character must be a space; “upkeep authorization checks in policies when editing a …” currently matches the suffix keep. Put the word boundary on keep itself, e.g. Python fixed-width (?<=\\bkeep ) where the regex contains one backslash before b. Preserve the narrow originally demonstrated editing idiom (avoid adding changing/updating variants unless they were independently requested). Move the new AuthorizationProseTests class to the end of test_privacy.py so existing test methods retain their original NaturalCredentialTests class. Confirm positive, header and same-sentence credential cases and new upkeep boundary. Same truthful worklog process, no commit.

## What I did

In `solution/scripts/privacy.py` I changed `_AUTHZ_PROSE` to `(?<=\bkeep )authorization(?= checks in policies when editing (?:a|an|the) )`. I removed the redundant `(?<![\w:])`. I also removed the changing/updating variants that I had added earlier on my own. Only the demonstrated "editing" idiom is left.

In `solution/tests/test_privacy.py` I found a mistake from my earlier edit. I had inserted `AuthorizationProseTests` in the middle of `NaturalCredentialTests`, so three existing test methods had ended up inside my new class. I moved my class to the end of the file, just before `if __name__`. Those three methods are back under `NaturalCredentialTests`: `test_policy_and_technical_term_carve_outs_are_exact`, `test_raw_code_is_not_a_credential_but_secret_shapes_are` and `test_real_project_relative_paths`. I checked the class and method layout with a grep. I could not run `git diff` here because the sandbox asked for approval, so I did not compare against the original with git.

I added "Upkeep authorization checks in policies when editing a training plan." to the must-block list.

I ran `test_privacy.py` (25 tests, OK) and `test_turns.py` (9 tests, OK). Those runs cover the positive prose case, the header cases, the same-sentence `password` and `token` cases, and the new upkeep case. I did not run the other suites or `./check`. No helper agents, no commit or push. This is a new entry because earlier entries are not edited.

## Files changed

- solution/scripts/privacy.py
- solution/tests/test_privacy.py
- .worklog/2026-12-04T211305Z-keep-boundary-and-test-class-move.md

## Where it stands

Done and unstaged, pending independent checks. I did not diff the test file against git, so the claim that nothing else moved rests on the grep of class and method layout and the unchanged test count.

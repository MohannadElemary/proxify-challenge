# MCP remember: keep speaker across retries

## Their words
Use Claude Code to address a focused host-tool interface issue in the Accord project. Read the real CLAUDE.md, maintain a genuine new Claude worklog. Do not commit, publish, or edit other people's files. You own solution/scripts/accord_mcp.py only, plus at most a small dedicated MCP attribution contract test file if a real missing regression needs it. Do not edit the existing test_wire.py, hooks.py or ledger.py. There are concurrent changes to those.

[pasted: the rest of the task brief, about 6 lines: a live conversation lost the relayed role (store lead) on a retry and saved speaker=user; improve the remember tool description and schemas to keep speaker, reason, exact scope and conditions across retries; keep privacy rejections non-retryable; verify through real stdio; report changes and unrelated failures; credit the first observation to the coordinator]

## What I did
- I read CLAUDE.md and `accord_mcp.py`. The coordinator, not me, made the original live observation of speaker=user being saved after a rejected first capture.
- In `accord_mcp.py` I reworded the remember tool and field descriptions: speaker is the explicit decision maker, including a role relayed through the user, and is kept on every retry. It is not who uses a product or a role named only in the reason. If nobody is identified, omit it and it is user. Source=user is the channel. Scope is copied literally and never widened. Reason is kept. Tricky routes stay in the typed path fields.
- I added a `ShapeError` subclass for ordinary shape errors. For remember, those errors now say to fix only that field and keep speaker, reason, exact scope and conditions.
- I changed `_safe_message`. Private or unsupported rejections now say not to retry or reword around the check. Topic, speaker and cue errors get the retry hint. The generic "Check the fields and try again" fallback is now just "Accord did not keep this." Path errors and other ledger messages pass through unchanged.
- I added `tests/test_mcp_attribution.py`. It runs stdio with temporary fixtures and covers three things: a shape-error retry keeps the store lead, the reason and the `app/(shop)/[id]/page.tsx` scope; an omitted speaker is still user; a secret rejection echoes nothing and offers no retry.
- I ran the full suite with `-B`: 219 tests, all OK. I did not commit.
- One observation, not changed because it is outside my files: recall with only a query did not match a rule scoped to a specific file. Recall with `paths` or an empty query did.

## Files changed
- solution/scripts/accord_mcp.py
- solution/tests/test_mcp_attribution.py (new)

## Where it stands
Done and verified. Nothing committed. I saw no unrelated failures. Other files had concurrent changes in git status and I did not touch them.

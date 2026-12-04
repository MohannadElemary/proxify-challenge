# Accord

Accord gives Claude Code a memory for project decisions. Tell Claude, “Leave the spring card alone until print review approves it. The printer is working from that copy.” In a fresh session, opening the card brings back the decision, who made it, and why. Once you report approval, the hold ends.

[Watch the 65-second Orchard demo](demo/accord.mp4). Two real Claude sessions agree and recall a print hold. The recording shows the saved record, replays edit attempts through the actual guard, releases the hold, and captures a working replacement for a failed test command.

## Try it

From this checkout, start Claude in a different project. The starter launcher turns off Claude's built-in auto-memory and leaves out personal plugins and settings. Accord needs Claude Code and Python 3.9 or later on macOS or Linux. It uses the Python standard library.

```bash
./try-plugin ~/some-project
```

To install from disk, run `/plugin marketplace add /absolute/path/to/proxify-challenge` followed by `/plugin install accord@accord` inside Claude Code. Once the repository is published under the name below, the one-step install is:

```
/plugin install accord --marketplace MohannadElemary/proxify-challenge
```

## Working with Accord

| While you work | What happens |
|---|---|
| You agree to a convention in passing, including “yes, let's do that.” | The Claude already in the conversation distills the decision, speaker, rationale, and scope. Accord timestamps it. |
| You ask about a task or open a file. | Local hooks select up to four decisions using task cues, the current folder, and file paths. Opening an unrelated folder leaves its rules out of the conversation. |
| A condition changes. | A date, the presence or absence of a named file, or a locally verifiable Git merge can end a rule. A named human milestone closes when you confirm it. If a file moves, Accord pauses the rule until its anchor returns or you re-scope it. |
| A command fails and a replacement succeeds. | For recognized commands with the same purpose, in the same session and folder, Accord records the working command and the evidence. A later success with the original command retires the workaround. |
| You correct a decision. | Accord replaces the existing record. If the old instruction lives in your project's `CLAUDE.md`, Claude can replace that line through its normal Edit permission. |
| The same prohibited action keeps being attempted. | The first two attempts receive warnings. The third and subsequent attempts are denied before execution. Guards cover explicit command or path holds and straightforward prohibitions already written in applicable `CLAUDE.md` files. |

Use `/accord:memory` to inspect or tidy the ledger. Claude has four tools available through a local stdio MCP server: `remember`, `recall`, `retire`, and `forget`. Retiring preserves the decision's history. Forgetting removes the record.

## What is stored

In Git, the ledger lives in `<worktree git directory>/accord/memory.json`. Linked worktrees have separate memories. Outside Git it lives in `<project>/.accord/memory.json`. Each directory contains a lock file. Accord creates the directory with mode `0700`, creates owner-only files, and replaces the ledger atomically. The human instruction files change only when the host Claude performs an edit.

The ledger holds up to 100 decisions, including their provenance, retrieval cues, conditions and guard counters. File anchors record existence, type and tracking status. Session bookkeeping uses digests. A recognized failed command can be paired with a successful replacement for 15 minutes. Use the inspector from this checkout to see the exact path and all active, stale and retired decisions.

```bash
python3 -B solution/scripts/inspect_memory.py --project ~/some-project --location
python3 -B solution/scripts/inspect_memory.py --project ~/some-project --all
```

## Privacy and limits

**The plugin initiates zero network or model calls.** Claude Code uses its usual model for the conversation. Accord processes hook events locally and stores short, validated fields. It never copies transcripts, raw prompts, command output, or error messages into memory.

Before a write, Accord checks for credential patterns, sensitive filenames, private paths, email addresses, and literal values from root-level `.env` and `.env.*` files. It reads those literals in memory only. A sensitive prompt or tool input closes capture for the turn. An unlabelled secret absent from those files can evade heuristic detection.

Recall depends on the host choosing good task cues. Guards recognize the supported edit tools, common literal shell writes, and a fixed vocabulary of development commands. Arbitrary shell scripts and complex pipelines fall outside their scope. Merge expiry requires proof from local Git ancestry. Squash merges may need human confirmation.

## Verification

With Claude Code 2.1.335, a control session answered “Unknown” about a release nickname. After one agreement, a fresh Accord session recalled both the name and the rationale. In separate live checks a fresh session selected the working test command, a third prohibited write left the file at its second value, and a repeated correction preserved the adjacent line in `CLAUDE.md`.

```bash
python3 -B -m unittest discover -s solution/tests
./check
```

# Accord

Accord gives Claude Code a memory for project decisions. In the demo, a packing lead asks Claude to hold the order heading and says why. A fresh session, asked about that heading, brings back the hold, who set it, and the reason. Repeated attempts to edit it draw warnings and then a denial. When approval arrives, the hold ends and the edit goes through.

[Watch the 91-second demo](demo/accord.mp4). It is a terminal rendering of live tool events and answers from five real Claude Code sessions on an original, working Orchard order-fulfillment project. Waits for model responses were shortened. The sessions show:

1. A packing lead places a hold on the order heading.
2. A fresh session recalls the hold and why.
3. Two warned edits actually run, because a warning does not block. The third Edit is denied before it runs, which preserves order 104's output.
4. Approval arrives through a marker. The edit then succeeds and the packing slip changes.
5. `make test` fails, then a working `./scripts/test` is found.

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
| A command fails and a replacement succeeds. | For recognized commands with the same purpose, in the same session and folder, Accord records the working command and the evidence. A later success with the original command retires the workaround. A successful Edit, Write, MultiEdit or NotebookEdit in between ends the pending pairing, because a code fix is not evidence that the other command is better. Reads and searches do not. |
| A failure teaches something else. | Claude is told to save a lesson from a resolved failure only when it is verified, relevant to the project and recorded with source `observed`, never an assumed cause. |
| Claude is about to write a credential into `CLAUDE.md`, `CLAUDE.local.md` or a markdown file under `.claude`. | The Edit, Write or MultiEdit is denied before it runs, even in a turn that already touched sensitive material. Only new text is screened, so corrections, lines left as they were, and removals of an existing secret go through. |
| A `CLAUDE.md` names a file that has since moved or been deleted. | When you open that `CLAUDE.md`, or work in the folder the path points into, Accord notes the stale reference if recent local Git history shows the file was tracked. It checks the backticked file names of the applicable `CLAUDE.md` files and tells each session once. |
| You correct a decision. | Accord replaces the existing record. If the old instruction lives in your project's `CLAUDE.md`, Claude can replace that line through its normal Edit permission. |
| The same prohibited action keeps being attempted. | The first two attempts receive warnings. The third and subsequent attempts are denied before execution. Guards cover explicit command or path holds and straightforward prohibitions already written in applicable `CLAUDE.md` files. |

At the start of a session Accord says how many decisions are active and lists the ids of any that just ended or whose anchor moved, with the scope shown only when you are working in or near it. It never lists their summaries. Use `/accord:memory` to see the details of a named one.

Use `/accord:memory` to inspect or tidy the ledger. Claude has four tools available through a local stdio MCP server: `remember`, `recall`, `retire`, and `forget`. Retiring preserves the decision's history. Forgetting removes the record.

## What is stored

In Git, the ledger lives in `<worktree git directory>/accord/memory.json`. Linked worktrees have separate memories. Outside Git it lives in `<project>/.accord/memory.json`. Each directory contains a lock file. Accord creates the directory with mode `0700`, creates owner-only files, and replaces the ledger atomically. The human instruction files change only when the host Claude performs an edit.

The ledger holds up to 100 decisions, including their provenance, retrieval cues, conditions and guard counters. File anchors record existence, type and tracking status. Session bookkeeping uses digests. A recognized failed command can be paired with a successful replacement for 15 minutes. Use the inspector from this checkout to see the exact path and all active, stale and retired decisions.

```bash
python3 -B solution/scripts/inspect_memory.py --project ~/some-project --location
python3 -B solution/scripts/inspect_memory.py --project ~/some-project --all
```

## Privacy

**The plugin initiates zero network or model calls.** Accord processes hook events locally and stores only short, validated fields. It never copies transcripts, raw prompts, command output or error messages into memory. Stored fields are also rejected for sensitive filenames, private paths and email addresses.

**Screening.** Prompts, tool inputs (Bash, Read, Edit, Write, MultiEdit, NotebookEdit, Grep, Glob) and tool results (Bash, Read, Grep, failed Bash errors) are checked in memory, and nothing is kept from them. Two kinds of material are screened. Known literals are the values in `.env` and `.env.*` files, found in the project root and nested folders without following symbolic links, and matched as literal text, ignoring case. Patterns catch credential-shaped text elsewhere: labelled secrets, provider key formats, assignments, URLs with credentials and opaque strings. Prompts and inputs get the broader patterns. Results get a narrower set of provider-shaped keys, private keys and credentialed URLs. A hit closes capture for that turn, and Accord's `remember` tool is denied.

**Public settings.** Two literal sets are in use. Screening of a turn's prompts, tool inputs and results skips a short fixed list of public configuration lines, such as `NODE_ENV=test` or `APP_DEBUG=true`, so those ordinary words do not close capture. A line is skipped only when the whole line is one of those settings. A private value elsewhere in the dotenv files still counts. Persistent stored fields, recorded command repairs, guards read from `CLAUDE.md` and instruction-file writes use every dotenv literal, public settings included.

**Instruction files.** Before an Edit, Write or MultiEdit reaches `CLAUDE.md`, `CLAUDE.local.md` or markdown under a `.claude` folder, the new text is checked in memory. It is denied if it holds a dotenv literal, a provider key, a credentialed URL, a bearer token, a credential-named `NAME=value`, or a labelled value such as “the staging password is hunter2”. The check ignores the state of the turn. Placeholders (`$TOKEN`, `<your token>`), code that reads a variable, sentences that name a credential without a value, text already in the file, and deletions pass. The denial does not repeat the text or the path. If the new text cannot be inspected (over 256 KB, malformed edit fields, an unreadable `.env`), the change is refused unless it only removes text. Because every dotenv literal counts, an ordinary word that is also a `.env` value, such as `production` in a project with `NODE_ENV=production`, is refused in these files. Only Claude's file-edit tools are checked: shell commands that write a file, other plugins, editors and other instruction locations are not.

**Heuristic detection.** Detection can miss secrets. An unlabelled secret that is absent from the dotenv files can pass the patterns, and so can a labelled value that is a plain word with no digit or symbol. The dotenv scan is bounded by time, entry count, depth and size. If a bound is hit or a dotenv file cannot be read, capture fails closed: the turn stops learning and a pending failed command is dropped, while recall and guards keep running. The scan skips dependency, build and cache folders by name (such as `node_modules`, `vendor`, `build`, `dist`, `target`), so a `.env` inside one is never read. It does not consult `.gitignore`, so an ignored `.env` elsewhere is still read. Tool results beyond a character limit are not inspected and count as unsafe.

## Limits

Recall depends on the host choosing good task cues. Guards recognize the supported edit tools, common literal shell writes and a fixed vocabulary of development commands. Arbitrary shell scripts and complex pipelines fall outside their scope. Merge expiry requires proof from local Git ancestry, so squash merges may need human confirmation. The stale-path note reads at most 24 backticked references per event and searches the last 12 first-parent commits. Accord refuses your home directory, the filesystem root and their ancestors as a catchall project, and stores nothing there.

## Verification

The unit tests use only the standard library. Wire-level tests drive the real hook process and MCP server. Tests cover separate Git worktree storage and concurrent ledger writes.

Live checks used Claude Code 2.1.335, in Git and non-Git projects. They covered an Arabic prompt where the host supplied the recall cues, and two worktrees of one repository. A control session answered “Unknown” about a release nickname. After one agreement, a fresh Accord session recalled both the name and the rationale. A third prohibited write left the file at its second value, and a repeated correction preserved the adjacent line in `CLAUDE.md`. The demo above shows the Orchard project in real sessions.

```bash
python3 -B -m unittest discover -s solution/tests
./check
```

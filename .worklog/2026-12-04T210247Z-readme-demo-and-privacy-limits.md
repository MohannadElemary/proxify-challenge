# README: new demo story, privacy scan limits

## Their words

Please update only README.md in this checkout, plus your normal truthful worklog. The README should accurately describe the shipped plugin in plain, economical language for a hackathon judge. Preserve helpful installation, limits, and storage details. Inspect the current source before making factual claims. Changes to describe: the relative demo link now contains a 91-second real recording on an original working Orchard order fulfillment project. Five real Claude Code sessions cover a packing lead placing a hold on the order heading and a fresh session recalling why, actual warnings and a denied Edit preserving order 104's output, approval via a marker leading to a successful edit and a changed packing slip, and a failed make test followed by a working ./scripts/test. No replay; waits between model responses were shortened. Match the opening example to this story (avoid guessing exact words). Claim no endorsement. Nested nonignored dot-env files and ephemeral tool inputs/results are screened, with bounded scans that fail closed for attempted capture. Avoid overclaiming perfect secrecy; explain limitations of heuristic detection and dependency/build/ignored scan conditions in a way consistent with code. Mention realistic verification concisely, including git and nonGit, Arabic host-assisted recall, two worktree concurrency if useful. No changes to other code, public links or versions. No absolute personal paths in the worklog. Don't open previous worklogs. No commit.

## What I did

- I read the current README and the source for privacy screening, the hooks, the turn gate, project root and storage, and the guard attempt counts.
- I rewrote the opening and demo paragraph in README.md to follow the story you gave, as five sessions. I did not quote any exact words from the recording. I added a line that no endorsement is claimed.
- I rewrote "Privacy and limits" to match the code. The dotenv scan covers nested `.env` and `.env.*` files, skips folders by a fixed name list, does not read `.gitignore`, and is bounded by time, counts, depth and size. When a bound is hit or a file is unreadable, capture is refused, while recall and guards still run. Tool inputs (Bash, Read, Edit, Write, MultiEdit, NotebookEdit, Grep, Glob) and results (Bash, Read, Grep, Bash errors) are screened. I listed the heuristic limits.
- Your wording said "nonignored" dotenv files. The code does not consult `.gitignore`. It skips named dependency, build and cache folders and reads other `.env` files, ignored or not. The README says that.
- I rewrote "Verification" in short form. I ran the unit tests myself: 98 passed in about five seconds. I did not run the live checks. The git and non-Git, Arabic host-assisted recall, and two-worktree statements come from your brief and the older README, not from a run in this chat. The unit tests do cover separate worktree storage and threaded concurrent ledger writes.
- I did not watch or measure the video. The 91-second length and the content of the five sessions come from your brief. I could not run ffprobe here.
- I kept the install steps, the storage section, the public link and the version as they were. I did not commit.
- I did not open earlier worklog entries.

## Files changed

- README.md
- .worklog/2026-12-04T210247Z-readme-demo-and-privacy-limits.md (this entry)

## Where it stands

Done. The README is updated and uncommitted. The demo, live-check and approval-marker details are as you described them. I did not verify them against the recording.

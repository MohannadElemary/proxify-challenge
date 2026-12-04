#!/usr/bin/env python3
"""Accord's Claude Code hooks. One process per event: JSON on stdin, JSON on stdout.

Every event exits 0 and prints nothing when it has nothing to add. Errors stay
silent (no traceback, no payload echo), with one exception: when the check that
gates Accord's own capture tool cannot run, the capture is denied (fail closed).

Events handled (see ../hooks/hooks.json):
  SessionStart        curator instructions, ended or stale decisions. No rule dump.
  UserPromptSubmit    flag sensitive turns, recall decisions relevant to the prompt.
  PreToolUse          gate Accord captures, flag sensitive tool inputs, warn or deny
                      guarded actions, recall decisions scoped to the file in play.
  PostToolUse         a Bash success may complete a learned command repair.
  PostToolUseFailure  a Bash failure is remembered briefly to pair with the fix.
"""
import hashlib
import json
import os
from pathlib import Path
import sys

try:
    from actions import observe_command, preflight
    from ledger import display, recall, refresh, status, transaction
    from privacy import known_secret_values
    from project import project_root
    from turns import capture_allowed, mark_turn, taint_tool
    READY = True
except Exception:  # A broken install must not break the session, only Accord.
    READY = False


SERVER = "mcp__plugin_accord_accord__"
REMEMBER = SERVER + "remember"
PATH_FIELDS = {"Read": "file_path", "Edit": "file_path", "Write": "file_path",
               "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
MAX_CONTEXT = 4000

CURATOR = f"""Accord project memory is on. You are its curator; the user should never need special syntax.
Before you reply to each user message, check whether it settles something worth keeping beyond this session:
- a decision, convention or preference the user states or agrees to, even casually and without saying "remember" (agreeing to your proposal counts: work out what was agreed from the conversation);
- a conditional hold ("leave X alone until the redesign is merged", "until Friday");
- a correction or revocation of an earlier decision or of a CLAUDE.md line.
If so, call {REMEMBER} once, before replying, with:
- summary in your own plain words (no code blocks, no "=", "$", "<>", braces or backslashes), and the reason the user gave (leave it empty rather than invent one);
- speaker: who said it ("user" unless you know a name or role); source "user";
- scope: the narrowest project-relative folder or file it applies to, "." only for project-wide;
- until_kind/until_value only when an end was stated: file_exists or file_missing (relative path), date (YYYY-MM-DD), branch_merged (branch name), or milestone (a named human event with no local signal);
- guard "edit" only for hold-offs on a specific path; 2 to 6 short cues (words a later request would use).
To change a decision, call {SERVER}recall first and pass replaces=<id>; same topic and scope also replaces. Never keep two contradicting notes. When the user explicitly reports a milestone completed, recall its pending decision and call {SERVER}retire with the id. Use {SERVER}forget when the user asks to erase a decision.
If the user supersedes a line in a CLAUDE.md file, also Edit that line in place (replace it, do not append a second one), keeping the file short.
Do not keep: one-off task steps, your own guesses, things already in CLAUDE.md or obvious from code, secrets, credentials, .env values, personal data, pasted output.
After saving, tell the user in one short sentence what was kept. Relevant decisions are added as "Accord" context when a message or file touches them; call {SERVER}recall when the user asks what was agreed."""

NUDGE = (f"Accord: before replying, if this message states, agrees to, corrects or revokes a project "
         f"decision or a hold-off, keep it with {REMEMBER} (narrow scope, speaker, reason, end condition). "
         "Skip one-off requests and anything secret.")
SENSITIVE = ("Accord: this turn may contain sensitive material, so nothing from it will be kept. "
             "Keep this content out of all persistent instruction files as well.")
CAPTURE_DENIED = ("Accord keeps nothing from a turn that touched sensitive material. If a decision was made, "
                  "ask the user to restate it, without any secret, in a new message.")


def _session(event):
    value = event.get("session_id")
    return value if isinstance(value, str) and value else ""


def _cwd(event):
    """The event's directory. Falls back to the project directory Claude Code exports."""
    for value in (event.get("cwd"), os.environ.get("CLAUDE_PROJECT_DIR")):
        if isinstance(value, str) and os.path.isabs(value) and os.path.isdir(value):
            return value
    return None


def _relative(root, cwd, target):
    """A project-relative path, or None for anything outside this worktree."""
    if not isinstance(target, str) or not target.strip():
        return None
    try:
        return (Path(cwd) / target).resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        return None


def _key(session):
    return hashlib.sha256(session.encode("utf-8")).hexdigest()[:20]


def _refresh(root, state):
    """Retire satisfied conditions and return the rules that ended just now."""
    ended = {rule["id"] for rule in state["rules"] if rule.get("retired_at")}
    refresh(root, state)
    return [rule for rule in state["rules"] if rule.get("retired_at") and rule["id"] not in ended]


def _first_time(state, session, rules):
    """Record rules as shown in this session; return those not shown before."""
    if not session or not rules:
        return list(rules)
    shown = state.get("shown", {})
    key = _key(session)
    seen = shown.pop(key, [])
    fresh = [rule for rule in rules if rule["id"] not in seen]
    shown[key] = (seen + [rule["id"] for rule in fresh])[-64:]
    state["shown"] = dict(list(shown.items())[-16:])
    return fresh


def _lines(title, rules, limit=4):
    return [title] + ["- " + display(rule) for rule in rules[:limit]] if rules else []


def _output(event_name, context="", deny=""):
    body = {"hookEventName": event_name}
    if deny:
        body["permissionDecision"] = "deny"
        body["permissionDecisionReason"] = deny
    if context:
        body["additionalContext"] = context[:MAX_CONTEXT]
    return {"hookSpecificOutput": body} if deny or context else None


def session_start(event):
    cwd = _cwd(event)
    if not cwd:
        return None
    root = project_root(cwd)
    with transaction(root) as state:
        ended = _refresh(root, state)
        if event.get("source") in ("clear", "compact") and _session(event):
            state.get("shown", {}).pop(_key(_session(event)), None)
        lives = [(status(root, rule), rule) for rule in state["rules"] if not rule.get("retired_at")]
    active = sum(1 for life, _ in lives if life == "active")
    stale = [rule for life, rule in lives if life == "stale"]
    lines = [CURATOR]
    if active:
        lines.append(f"{active} active decision(s) are kept for this checkout. They are not listed here; "
                     "the relevant ones appear when a message or file touches them.")
    if ended:
        lines.append(f"{len(ended)} decision(s) reached their end condition.")
    if stale:
        lines.append(f"{len(stale)} decision(s) have a missing or changed anchor. Use /accord:memory to review them.")
    return _output("SessionStart", "\n".join(lines))


def user_prompt_submit(event):
    cwd, session = _cwd(event), _session(event)
    prompt = event.get("prompt")
    if not cwd or not isinstance(prompt, str):
        return None
    root = project_root(cwd)
    with transaction(root) as state:
        mark_turn(root, state, session, prompt)
        allowed = capture_allowed(state, session)
        ended = _refresh(root, state)
        relevant = recall(root, state, prompt, cwd_scope=_relative(root, cwd, "."))
        _first_time(state, session, relevant)
    lines = [NUDGE if allowed else SENSITIVE]
    lines += _lines("Accord decisions that apply to this message (follow them, and say so if one "
                    "conflicts with the request):", relevant)
    if ended:
        lines.append(f"{len(ended)} decision(s) reached their end condition.")
    return _output("UserPromptSubmit", "\n".join(lines))


def pre_tool_use(event):
    tool, tool_input = event.get("tool_name"), event.get("tool_input")
    session, cwd = _session(event), _cwd(event)
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        return None
    if tool.startswith(SERVER):
        # Accord's own tools get no guidance back, so nothing loops. Only captures are gated.
        return _gate_capture(cwd, session) if tool == REMEMBER else None
    if not cwd:
        return None
    root = project_root(cwd)
    event_id = event.get("tool_use_id") if isinstance(event.get("tool_use_id"), str) else ""
    try:
        secrets = known_secret_values(root)
    except ValueError:
        secrets = ()  # The prompt-time check already failed closed on unreadable dotenv files.
    with transaction(root) as state:
        taint_tool(state, session, tool_input, secrets)
        _refresh(root, state)
        decision, detail = preflight(root, state, tool, tool_input, cwd, event_id=event_id)
        notes = []
        path = _relative(root, cwd, tool_input.get(PATH_FIELDS.get(tool, "")))
        if path:
            scoped = [rule for rule in recall(root, state, paths=[path])
                      if rule["scope"] != "." and not (tool in EDIT_TOOLS and rule.get("guard") == "edit")]
            notes = _first_time(state, session, scoped)
    if decision == "deny":
        return _output("PreToolUse", deny=detail)
    lines = [detail] if decision == "warn" else []
    lines += _lines("Accord decisions for this path:", notes)
    return _output("PreToolUse", "\n".join(lines))


def _gate_capture(cwd, session):
    try:
        root = project_root(cwd)
        with transaction(root) as state:
            if capture_allowed(state, session):
                return None
    except Exception:
        pass
    return _output("PreToolUse", deny=CAPTURE_DENIED)


def _observe(event, success):
    tool_input, session, cwd = event.get("tool_input"), _session(event), _cwd(event)
    if event.get("tool_name") != "Bash" or not isinstance(tool_input, dict) or not session or not cwd:
        return ""
    root = project_root(cwd)
    with transaction(root) as state:
        if not capture_allowed(state, session):
            return ""
        return observe_command(root, state, "Bash", tool_input, cwd, session, success)


def post_tool_use(event):
    result = event.get("tool_response")
    # Only a finished, uninterrupted foreground command counts as a success.
    if (not isinstance(result, dict) or result.get("interrupted") is not False
            or result.get("backgroundTaskId") or result.get("is_error")):
        return None
    return _output("PostToolUse", _observe(event, True))


def post_tool_use_failure(event):
    if event.get("is_interrupt") is True or not isinstance(event.get("error"), str):
        return None
    _observe(event, False)
    return None


HANDLERS = {
    "SessionStart": session_start,
    "UserPromptSubmit": user_prompt_submit,
    "PreToolUse": pre_tool_use,
    "PostToolUse": post_tool_use,
    "PostToolUseFailure": post_tool_use_failure,
}


def handle(event):
    if not isinstance(event, dict):
        return None
    name = event.get("hook_event_name")
    remember_call = name == "PreToolUse" and event.get("tool_name") == REMEMBER
    if not READY:
        return _output("PreToolUse", deny=CAPTURE_DENIED) if remember_call else None
    try:
        handler = HANDLERS.get(name)
        return handler(event) if handler else None
    except Exception:
        return _output("PreToolUse", deny=CAPTURE_DENIED) if remember_call else None


def main():
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (ValueError, OSError, MemoryError):
        return
    result = handle(event)
    if result:
        sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
    sys.exit(0)

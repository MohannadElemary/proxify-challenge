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
  PostToolUse         screen what Bash, Read and Grep returned for sensitive material,
                      then a Bash success may complete a learned command repair.
  PostToolUseFailure  screen a Bash failure the same way, then remember it briefly to
                      pair with the fix.

Tool results are inspected in memory only. The one thing that can change is the
turn's clean flag (and a pending failure is dropped with it): no output, path,
session id, secret or hash of any of them is written or printed.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys

try:
    from actions import observe_command, preflight
    from ledger import display, recall, refresh, status, transaction
    from privacy import contains_known_secret, known_secret_values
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
RESULT_TOOLS = {"Bash", "Read", "Grep"}  # Tools whose results carry file or command content.
MAX_CONTEXT = 4000
RESULT_LIMIT = 512 * 1024  # More result text than this is not inspected, so it counts as unsafe.
# Provider-shaped credentials and credentialed URLs. Plain hex or digit runs are left out
# on purpose: commit ids and timestamps are everywhere in ordinary command output.
CREDENTIAL_SHAPE = re.compile(
    r"(?<![A-Za-z0-9])sk[-_](?:ant[-_])?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|npm_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{30,}|glpat-[A-Za-z0-9_-]{16,}|"
    r"[rps]k_(?:live|test)_[A-Za-z0-9]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY|"
    r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}|\b[A-Za-z][A-Za-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@")
# The capture gate must answer before Claude Code's hook timeout (10s), or the capture proceeds.
GATE_SECONDS = 6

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


def _drop_failure(state, session):
    """Forget this session's pending failed command so it cannot pair with a later success."""
    if session:
        state.get("failures", {}).pop(_key(session), None)


def _revoke(state, session):
    """Mark the turn unsafe to learn from. Needs no inspection, so it cannot itself fail."""
    taint_tool(state, session, {}, None)


def _close(state, session):
    """A turn that cannot capture must not leave a failure behind that a later turn could finish."""
    if not capture_allowed(state, session):
        _drop_failure(state, session)


def _screen_input(root, state, session, tool_input):
    """Revoke capture for sensitive tool input. An unreadable dotenv file revokes it too."""
    if capture_allowed(state, session):  # An already unsafe turn needs no scan.
        try:
            values = known_secret_values(root)
        except Exception:
            values = None
        try:
            taint_tool(state, session, tool_input, values)
        except Exception:
            _revoke(state, session)
    _close(state, session)


def _result_texts(response):
    """Text a tool returned. Only content fields: names, paths and protocol fields are skipped."""
    if isinstance(response, str):
        return [response]
    if not isinstance(response, dict):
        return []
    found = [response.get(key) for key in ("stdout", "stderr", "content")]
    file = response.get("file")
    found.append(file.get("content") if isinstance(file, dict) else None)
    return [text for text in found if isinstance(text, str) and text]


def _screen_result(root, state, session, texts):
    """Revoke capture when returned text shows a known dotenv value or a credential shape.

    Nothing is kept from the text. Too much text or an unreadable dotenv file revokes too.
    """
    if not texts or not capture_allowed(state, session):
        return
    try:
        unsafe = sum(len(text) for text in texts) > RESULT_LIMIT or any(CREDENTIAL_SHAPE.search(t) for t in texts)
        if not unsafe:
            values = known_secret_values(root)
            unsafe = any(contains_known_secret(text, values) for text in texts)
    except Exception:
        unsafe = True
    if unsafe:
        _revoke(state, session)


def user_prompt_submit(event):
    cwd, session = _cwd(event), _session(event)
    prompt = event.get("prompt")
    if not cwd or not isinstance(prompt, str):
        return None
    root = project_root(cwd)
    ended, relevant = [], []
    with transaction(root) as state:
        try:
            allowed = mark_turn(root, state, session, prompt)
        except Exception:
            allowed = False
            _revoke(state, session)
        _close(state, session)
        # A failure while recalling must not lose the verdict above: it is saved regardless.
        try:
            ended = _refresh(root, state)
            scope = _relative(root, cwd, ".")
            relevant = recall(root, state, prompt, cwd_scope=scope)
            if scope not in (None, "."):
                # The folder is only a hint about the task. It must not hide a rule the
                # message itself matches, such as one scoped below or beside this folder.
                seen = {rule["id"] for rule in relevant}
                relevant = (relevant + [rule for rule in recall(root, state, prompt) if rule["id"] not in seen])[:4]
            _first_time(state, session, relevant)
        except Exception:
            ended, relevant = [], []
    lines = [NUDGE if allowed else SENSITIVE]
    lines += _lines("Accord decisions that apply to this message (follow them, and say so if one "
                    "conflicts with the request):", relevant)
    if ended:
        lines.append(f"{len(ended)} decision(s) reached their end condition.")
    return _output("UserPromptSubmit", "\n".join(lines))


def pre_tool_use(event):
    tool, tool_input = event.get("tool_name"), event.get("tool_input")
    session, cwd = _session(event), _cwd(event)
    if tool == REMEMBER:
        # Gate first, whatever else is malformed: a capture must never pass unchecked.
        return _gate_capture(cwd, session)
    if not isinstance(tool, str) or not isinstance(tool_input, dict) or tool.startswith(SERVER):
        return None  # Accord's other tools get no guidance back, so nothing loops.
    if not cwd:
        return None
    root = project_root(cwd)
    event_id = event.get("tool_use_id") if isinstance(event.get("tool_use_id"), str) else ""
    decision, detail, notes = "", "", []
    with transaction(root) as state:
        _screen_input(root, state, session, tool_input)
        # The verdict above is saved even if the guards below fail.
        try:
            if tool == "Bash" or tool in EDIT_TOOLS:
                _refresh(root, state)  # Reads and searches have nothing to retire or enforce.
            decision, detail = preflight(root, state, tool, tool_input, cwd, event_id=event_id)
            path = _relative(root, cwd, tool_input.get(PATH_FIELDS.get(tool, "")))
            if path:
                scoped = [rule for rule in recall(root, state, paths=[path])
                          if rule["scope"] != "." and not (tool in EDIT_TOOLS and rule.get("guard") == "edit")]
                notes = _first_time(state, session, scoped)
        except Exception:
            decision, detail, notes = "", "", []
    if decision == "deny":
        return _output("PreToolUse", deny=detail)
    lines = [detail] if decision == "warn" else []
    lines += _lines("Accord decisions for this path:", notes)
    return _output("PreToolUse", "\n".join(lines))


def _gate_seconds():
    try:
        return min(max(int(os.environ.get("ACCORD_GATE_SECONDS", GATE_SECONDS)), 1), GATE_SECONDS)
    except ValueError:
        return GATE_SECONDS


def _gate_capture(cwd, session):
    """None to allow a capture; a denial otherwise, including whenever the check cannot finish."""
    def expired(signum, frame):
        raise TimeoutError("capture check timed out")

    armed = hasattr(signal, "SIGALRM")
    try:
        if armed:
            signal.signal(signal.SIGALRM, expired)
            signal.alarm(_gate_seconds())  # A stuck lock must not outlast the hook timeout.
        root = project_root(cwd)
        with transaction(root) as state:
            allowed = capture_allowed(state, session)
        if allowed:
            return None
    except Exception:
        pass
    finally:
        if armed:
            signal.alarm(0)
    return _output("PreToolUse", deny=CAPTURE_DENIED)


def _observe(root, state, event, success):
    """Pair a command result with its failed predecessor. A check that cannot run revokes the turn."""
    tool_input, session, cwd = event.get("tool_input"), _session(event), _cwd(event)
    if event.get("tool_name") != "Bash" or not isinstance(tool_input, dict) or not session or not cwd:
        _drop_failure(state, session)
        return ""
    try:
        return observe_command(root, state, "Bash", tool_input, cwd, session, success)
    except Exception:  # Typically an unreadable dotenv file: the command cannot be vetted.
        _revoke(state, session)
        _drop_failure(state, session)
        return ""


def post_tool_use(event):
    tool, session, cwd = event.get("tool_name"), _session(event), _cwd(event)
    if tool not in RESULT_TOOLS or not cwd:
        return None
    result = event.get("tool_response")
    texts = _result_texts(result)
    if tool != "Bash" and not texts:
        return None  # Nothing to screen and nothing to learn: leave the ledger alone.
    root = project_root(cwd)
    with transaction(root) as state:
        # Look at what came back before anything can be learned from it.
        _screen_result(root, state, session, texts)
        _close(state, session)
        if tool != "Bash":
            return None
        # Only a finished, uninterrupted foreground command counts as a success. Any other
        # result ends the pending failure so it cannot bridge to an unrelated command.
        if (not isinstance(result, dict) or result.get("interrupted") is not False
                or result.get("backgroundTaskId") or result.get("is_error")):
            _drop_failure(state, session)
            return None
        if not capture_allowed(state, session):
            return None
        return _output("PostToolUse", _observe(root, state, event, True))


def post_tool_use_failure(event):
    tool, session, cwd = event.get("tool_name"), _session(event), _cwd(event)
    if tool != "Bash" or not cwd:
        return None
    error = event.get("error")
    root = project_root(cwd)
    with transaction(root) as state:
        _screen_result(root, state, session, [error] if isinstance(error, str) and error else [])
        _close(state, session)
        if event.get("is_interrupt") is True or not isinstance(error, str):
            _drop_failure(state, session)
        elif capture_allowed(state, session):
            _observe(root, state, event, False)
    return None


HANDLERS = {
    "SessionStart": session_start,
    "UserPromptSubmit": user_prompt_submit,
    "PreToolUse": pre_tool_use,
    "PostToolUse": post_tool_use,
    "PostToolUseFailure": post_tool_use_failure,
}


def _denies_capture(event):
    """True for any event that is, or might be, a call to Accord's capture tool."""
    return (event.get("tool_name") == REMEMBER
            and event.get("hook_event_name") not in ("PostToolUse", "PostToolUseFailure"))


def handle(event):
    if not isinstance(event, dict):
        return None
    if not READY:
        return _output("PreToolUse", deny=CAPTURE_DENIED) if _denies_capture(event) else None
    try:
        handler = HANDLERS.get(event.get("hook_event_name"))
        return handler(event) if handler else None
    except Exception:
        return _output("PreToolUse", deny=CAPTURE_DENIED) if _denies_capture(event) else None


def _emit(result):
    try:
        data = json.dumps(result, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # A lone surrogate cannot be written as UTF-8.
        data = json.dumps(result).encode("ascii")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def main():
    raw = b""
    try:
        raw = sys.stdin.buffer.read()
        event = json.loads(raw.decode("utf-8"))
        result = handle(event)
    except Exception:  # Unreadable input, even absurdly nested JSON, must never crash the hook.
        # If it was probably a capture, deny: silence would let the capture proceed.
        result = _output("PreToolUse", deny=CAPTURE_DENIED) if REMEMBER.encode() in raw else None
    if result:
        _emit(result)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)

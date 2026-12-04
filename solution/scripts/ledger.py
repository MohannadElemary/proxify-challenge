"""Accord's private, worktree-local decision ledger. All writers use the same lock."""
import contextlib
import copy
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import tempfile

from privacy import contains_known_secret, known_secret_values, safe_command, safe_path, safe_text
from project import (
    StorageDisabled, anchor_stale, capture_anchor, condition_met, git_evidence, make_condition, storage_dir,
)


class LedgerError(ValueError):
    """A short diagnostic safe to display through a tool or hook."""


def utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _read(directory):
    path = directory / "memory.json"
    if path.is_symlink():
        raise LedgerError("Refusing a symlinked Accord ledger.")
    if not path.exists():
        return {"version": 1, "rules": [], "failures": {}}
    if not path.is_file() or path.stat().st_size > 1_000_000:
        raise LedgerError("Accord ledger is unreadable or too large.")
    with path.open(encoding="utf-8") as stream:
        state = json.load(stream)
    if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("rules"), list) or not isinstance(state.get("failures"), dict):
        raise LedgerError("Unsupported Accord ledger. The existing file was preserved.")
    return state


@contextlib.contextmanager
def transaction(root):
    try:
        directory = storage_dir(root)  # Refuses home, root and ancestors before anything is created.
    except StorageDisabled as exc:
        raise LedgerError(str(exc)) from None
    if directory.is_symlink():
        raise LedgerError("Refusing a symlinked Accord directory.")
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = _read(directory)
        before = copy.deepcopy(state)
        with git_evidence(root, state["rules"]):
            yield state
        if state != before:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as tmp:
                filename = tmp.name
                try:
                    json.dump(state, tmp, ensure_ascii=False, indent=2)
                    tmp.write("\n")
                    tmp.flush()
                    os.fsync(tmp.fileno())
                except BaseException:
                    os.unlink(filename)
                    raise
            try:
                os.replace(filename, directory / "memory.json")
            finally:
                if os.path.exists(filename):
                    os.unlink(filename)


_STOP_WORDS = {
        "the", "and", "this", "that", "what", "when", "with", "for", "from", "can",
        "please", "use", "our", "should", "project", "files", "file", "are", "was",
        "because", "would", "have", "about", "only", "your", "work", "does", "which",
        "a", "an", "as", "by", "do", "has", "how", "in", "is", "it", "of", "on",
        "or", "so", "to", "we", "were", "will", "you", "here", "i", "me", "my",
}
_FORMS = {"tests": "test", "testing": "test", "checks": "check", "checking": "check",
          "edits": "edit", "editing": "edit", "builds": "build", "building": "build",
          "changes": "change", "rules": "rule", "decisions": "decision", "notes": "note"}


def normalize_words(text):
    words = set(re.findall(r"[^\W_]+", text.casefold())) - _STOP_WORDS
    return {_FORMS.get(word, word) for word in words}


def within(path, scope):
    return scope == "." or path == scope or path.startswith(scope.rstrip("/") + "/")


def status(root, rule):
    if rule.get("retired_at"):
        return "retired"
    if rule.get("until") and condition_met(root, rule["until"]):
        return "retired"
    if rule.get("anchor") and anchor_stale(root, rule["anchor"]):
        return "stale"
    return "active"


def refresh(root, state):
    for rule in state["rules"]:
        if not rule.get("retired_at") and rule.get("until") and condition_met(root, rule["until"]):
            rule["retired_at"] = utcnow()


def _validated(root, data):
    topic = data.get("topic", "")
    summary, reason = data.get("summary", ""), data.get("reason", "")
    scope = data.get("scope") or "."
    speaker = data.get("speaker") or "user"
    source = data.get("source") or "user"
    cues = data.get("cues") or []
    guard, command = data.get("guard") or "", data.get("command") or ""
    anchor = data.get("anchor") or ""
    until_kind, until_value = data.get("until_kind") or "", data.get("until_value") or ""
    if not isinstance(topic, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,59}", topic):
        raise LedgerError("Use a short lowercase topic slug.")
    if not safe_text(summary, 240) or (reason and not safe_text(reason, 180)):
        raise LedgerError("The note was too long or included private or unsupported material.")
    if not safe_path(scope) or (anchor and not safe_path(anchor)):
        raise LedgerError("Use a safe project-relative path.")
    if source not in ("user", "observed", "written") or not safe_text(speaker, 48):
        raise LedgerError("Use a short speaker name or role and a recognized source.")
    if not isinstance(cues, list) or len(cues) > 8 or any(not safe_text(c, 40) for c in cues):
        raise LedgerError("Use up to eight short topic cues.")
    if guard not in ("", "edit", "command") or (guard == "edit" and scope == "."):
        raise LedgerError("An edit guard needs a specific file or folder.")
    if guard == "command" and not (command and safe_command(command) == command):
        raise LedgerError("The command guard needs a recognized, literal development command.")
    if guard != "command" and command:
        raise LedgerError("Only command guards accept a command.")
    if until_kind in ("file_exists", "file_missing"):
        # File conditions are paths, not prose: use the same literal rules as scope and anchor.
        if until_value and not (isinstance(until_value, str) and len(until_value) <= 120 and safe_path(until_value)):
            raise LedgerError("The end condition contains unsupported material.")
    elif until_value and not safe_text(until_value, 120):
        raise LedgerError("The end condition contains unsupported material.")
    values = known_secret_values(root)
    strings = [topic, summary, reason, scope, speaker, *cues, anchor, command, until_value]
    if any(contains_known_secret(s, values) for s in strings if s) or not safe_text(topic, 60):
        raise LedgerError("The note contains private material and was discarded.")
    until = make_condition(root, until_kind, until_value)
    # A captured base ref is project-sourced too. Keep derived git IDs, never unsafe branch names.
    for key, value in until.items():
        if isinstance(value, str) and not re.fullmatch(r"[0-9a-f]{40,64}", value):
            if contains_known_secret(value, values):
                raise LedgerError("The condition includes private project metadata.")
    return {"topic": topic, "scope": scope, "summary": summary.strip(), "reason": reason.strip(),
            "source": source, "speaker": speaker.strip(), "cues": sorted(set(cues)),
            "anchor": capture_anchor(root, anchor or (scope if scope != "." else "")) if anchor or scope != "." else {},
            "until": until, "guard": guard, "command": command}


def remember(root, state, data):
    """Replace at the same semantic address; callers may supply replaces=<existing id>."""
    note = _validated(root, data)
    rules = state["rules"]
    replaces = data.get("replaces") or ""
    found = next((r for r in rules if r["id"] == replaces), None) if replaces else None
    if replaces and found is None:
        raise LedgerError("The rule to replace was not found.")
    same = next((r for r in rules if r["scope"] == note["scope"] and (
        r["topic"] == note["topic"] or r["summary"].casefold() == note["summary"].casefold())), None)
    if found and same and found is not same:
        raise LedgerError("A second rule already has that topic and scope.")
    old = found or same
    if old:
        # Repeating yesterday's agreement after a rename must not make the now-missing
        # path look as though it never existed. Likewise, a merge target is evidence
        # from the time of agreement, independent of today's checked-out branch.
        if old["anchor"].get("path") == note["anchor"].get("path"):
            note["anchor"] = old["anchor"]
        if all(old["until"].get(k) == note["until"].get(k) for k in ("kind", "value")):
            note["until"] = old["until"]
    if old and all(old.get(k) == v for k, v in note.items()):
        return old
    if not old and len(rules) >= 100:
        retired = next((r for r in rules if r.get("retired_at")), None)
        if retired:
            rules.remove(retired)
        else:
            raise LedgerError("The ledger is full. Forget an obsolete decision first.")
    now = utcnow()
    ident = old["id"] if old else secrets.token_hex(6)
    rule = dict(note, id=ident, created_at=old["created_at"] if old else now, updated_at=now, attempts=0)
    if old:
        if all(old.get(k) == note[k] for k in ("scope", "guard", "command", "until")):
            rule["attempts"] = old["attempts"]
            if "event_attempts" in old:
                rule["event_attempts"] = old["event_attempts"]
        if old.get("retired_at") and old["until"] == note["until"]:
            rule["retired_at"] = old["retired_at"]
        rules[rules.index(old)] = rule
    else:
        rules.append(rule)
    return rule


def forget(state, ident):
    for index, rule in enumerate(state["rules"]):
        if rule["id"] == ident:
            del state["rules"][index]
            return True
    return False


def retire(state, ident):
    """Close on explicit human confirmation. Repeated confirmations are idempotent."""
    for rule in state["rules"]:
        if rule["id"] == ident:
            rule.setdefault("retired_at", utcnow())
            return True
    return False


def recall(root, state, prompt="", paths=(), limit=4, cwd_scope=None):
    """Rank a bounded subset. An explicit path outside a rule's scope rules it out."""
    words = normalize_words(prompt)
    ranked = []
    prompt_lower = prompt.lower()
    paths = list(paths)
    if not paths:
        # Recognize a named file or directory even when callers only have prose.
        for token in re.findall(r"[\w.-]+(?:/[\w.-]+)*", prompt)[:160]:
            candidate = token.rstrip(".")
            if candidate and candidate != "." and safe_path(candidate) and (
                "/" in candidate or (Path(root) / candidate).exists()
            ):
                paths.append(candidate)
    named_paths = bool(paths)
    if not paths and cwd_scope and cwd_scope != "." and safe_path(cwd_scope):
        paths.append(cwd_scope)
    for rule in state["rules"]:
        if rule.get("retired_at"):
            continue
        scope = rule["scope"]
        hit_path = scope != "." and any(within(p, scope) for p in paths)
        named_scope = scope != "." and bool(re.search(r"(?<![\w./-])" + re.escape(scope.lower()) + r"(?=$|[/\s.,!?:)`])", prompt_lower))
        condition = rule.get("until", {})
        condition_words = normalize_words(condition.get("value", ""))
        topic_words = normalize_words(rule["topic"])
        cues = normalize_words(" ".join(rule["cues"])) | topic_words | condition_words
        cue_hits = len(cues & words)
        if scope == "." and named_paths and rule["source"] != "observed" and cue_hits < 2:
            # Shared vocabulary ("plot" in two unrelated tasks) is weak evidence
            # when a message already identifies a concrete file it wants to change.
            if not (topic_words and topic_words <= words):
                continue
        if scope != "." and not (hit_path or named_scope):
            if paths or not cue_hits:
                continue
            path_words = normalize_words(scope)
            # A task may be clearly named even when the affected file isn't.
            task_phrase = any(len(normalize_words(cue)) >= 2 and cue.casefold() in prompt_lower for cue in rule["cues"])
            if not ((path_words & words) or task_phrase or len(condition_words & words) >= 2):
                continue
        content_hits = len(normalize_words(rule["summary"] + " " + rule["reason"]) & words)
        score = 12 * hit_path + 10 * named_scope + 4 * cue_hits + min(content_hits, 3)
        if score >= 3 or (scope == "." and cue_hits):
            if status(root, rule) == "active":
                ranked.append((score, rule["updated_at"], rule["id"], rule))
    ranked.sort(key=lambda item: item[:3], reverse=True)
    return [r for _, _, _, r in ranked[:limit]]


def display(rule):
    reason = " Reason: " + rule["reason"] if rule["reason"] else ""
    return (f'[{rule["id"]} · {rule["scope"]}] {rule["summary"]}{reason} '
            f'({rule["speaker"]}, {rule["updated_at"][:10]}, {rule["source"]})')

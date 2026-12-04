"""Only a known-clean prompt can start a turn that writes project memory."""

import hashlib
import re

from privacy import known_secret_values, sensitive_input


_CLEAN = "clean_turns"
_CAPACITY = 64


def _session_key(session_id):
    if not isinstance(session_id, str) or not (0 < len(session_id) <= 256):
        return None
    return hashlib.sha256(session_id.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def _update(state, key, allowed):
    # Retain the most recent clean prompts. Eviction makes an old session
    # ineligible to write until its next UserPromptSubmit.
    keys = [item for item in state.get(_CLEAN, []) if item != key]
    if allowed:
        keys.append(key)
    if keys:
        state[_CLEAN] = keys[-_CAPACITY:]
    else:
        state.pop(_CLEAN, None)


def mark_turn(root, state, session_id, prompt):
    """Re-evaluate eligibility at each real UserPromptSubmit; return eligibility."""
    key = _session_key(session_id)
    if key is None:
        return False
    allowed = False
    if isinstance(prompt, str) and prompt.strip():
        try:
            allowed = not sensitive_input(prompt, known_secret_values(root))
        except ValueError:
            pass  # A dotenv source could not be checked.
    _update(state, key, allowed)
    return allowed


_WEAK_WORDS = {"auth", "token", "tokens"}
_STRONG_WORDS = {
    "password", "passwd", "pwd", "passphrase", "passcode", "secret", "secrets", "credential", "credentials",
    "cookie", "cookies", "bearer", "jwt", "otp", "pin", "apikey", "authorization", "privatekey", "secretkey",
}
_KEY_PAIRS = {("api", "key"), ("private", "key"), ("secret", "key"), ("access", "key"),
              ("session", "key"), ("signing", "key"), ("encryption", "key"), ("client", "secret")}


def _credential_field(key, item):
    """A JSON field name can identify a credential even when its value is an ordinary word."""
    if not isinstance(key, str) or item is None or isinstance(item, bool):
        return False
    words = [word.lower() for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", key)]
    strong = bool(_STRONG_WORDS.intersection(words)) or any(pair in _KEY_PAIRS for pair in zip(words, words[1:]))
    if not strong and not _WEAK_WORDS.intersection(words):
        return False
    if isinstance(item, str):
        return bool(item.strip())
    if isinstance(item, (dict, list)):
        return (strong or "auth" in words) and bool(item)  # Nested fields are examined on their own.
    return strong  # A numeric PIN is sensitive; "max_tokens": 100 is not.


def _sensitive_args(tool_input, values):
    # Walk JSON values in memory. Field names can themselves identify
    # credentials, even when the value looks like an ordinary project word.
    if (isinstance(tool_input, dict) and "file_path" in tool_input
            and set(tool_input) <= {"file_path", "offset", "limit"}):
        # Read pagination is numeric metadata about a file, not content. Only this
        # exact tool shape is exempt; the path itself is still examined.
        tool_input = {key: item for key, item in tool_input.items()
                      if not (key in ("offset", "limit") and type(item) is int and item >= 0)}
    pending = [tool_input]
    characters = 0
    fields = 0
    while pending:
        value = pending.pop()
        fields += 1
        if fields + len(pending) > 2048:
            return True
        if isinstance(value, dict):
            if fields + len(pending) + 2 * len(value) > 2048:
                return True
            if any(_credential_field(key, item) for key, item in value.items()):
                return True
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, list):
            if fields + len(pending) + len(value) > 2048:
                return True
            pending.extend(value)
        elif isinstance(value, str):
            characters += len(value)
            if characters > 128 * 1024 or sensitive_input(value, values):
                return True
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if sensitive_input(str(value), values):
                return True
        elif value is not None and not isinstance(value, bool):
            return True
    return False


def taint_tool(state, session_id, tool_input, values=()):
    """Revoke capture for sensitive tool data, or None for an incomplete dotenv scan."""
    if capture_allowed(state, session_id) and (values is None or _sensitive_args(tool_input, values)):
        _update(state, _session_key(session_id), False)


def capture_allowed(state, session_id):
    """Shared gate for manual remembers and automatic failure observations."""
    key = _session_key(session_id)
    return key is not None and key in state.get(_CLEAN, [])

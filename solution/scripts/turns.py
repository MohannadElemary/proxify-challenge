"""Only a known-clean prompt can start a turn that writes project memory."""

import hashlib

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


def _sensitive_args(tool_input, values):
    # Walk JSON values in memory. Field names can themselves identify
    # credentials, even when the value looks like an ordinary project word.
    pending = [tool_input]
    characters = 0
    fields = 0
    while pending:
        value = pending.pop()
        fields += 1
        if fields + len(pending) > 2048:
            return True
        if isinstance(value, dict):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, list):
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
    """Revoke capture for this turn if tool arguments may expose a credential."""
    if capture_allowed(state, session_id) and _sensitive_args(tool_input, values):
        _update(state, _session_key(session_id), False)


def capture_allowed(state, session_id):
    """Shared gate for manual remembers and automatic failure observations."""
    key = _session_key(session_id)
    return key is not None and key in state.get(_CLEAN, [])

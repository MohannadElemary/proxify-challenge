#!/usr/bin/env python3
"""Accord's local MCP server: newline-delimited JSON-RPC 2.0 over stdio, stdlib only.

Claude Code starts it from the plugin manifest for the project it runs in
(CLAUDE_PROJECT_DIR, else the working directory). It answers initialize, ping,
tools/list and tools/call, never opens a network connection, and never reads a
transcript. Tool errors are short fixed sentences that never repeat the input.
"""
import json
import os
import re
import sys

from ledger import display, forget, normalize_words, recall, refresh, remember, retire, status, transaction, within
from project import project_root

VERSION = "0.1.0"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE = 1_000_000

INSTRUCTIONS = (
    "Accord keeps this project's decisions in a private, checkout-local ledger. Call remember on your own "
    "initiative when the user states, agrees to, corrects or revokes a project decision or a hold-off, "
    "even casually. Call recall to find a decision before replacing it or when asked what was agreed."
)

_TEXT = {"type": "string"}
REMEMBER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["topic", "summary", "cues"],
    "properties": {
        "topic": {"type": "string", "pattern": "^[a-z][a-z0-9-]{0,59}$",
                  "description": "Short lowercase slug naming the subject, e.g. billing-page-freeze. "
                                 "The same topic and scope replaces the earlier note."},
        "summary": dict(_TEXT, maxLength=240, description="The decision in plain words. Keep any condition the user gave."),
        "reason": dict(_TEXT, maxLength=180, description="Why, as the user gave it. Keep it on every retry. Empty if none was given."),
        "scope": dict(_TEXT, maxLength=220, default=".",
                      description="Narrowest project-relative folder or file it applies to, copied literally "
                                  "(brackets, parentheses and dots included). Never widen it to fix an error. "
                                  "'.' is project-wide."),
        "speaker": dict(_TEXT, maxLength=48, default="user", description="The explicit decision maker, as a name or role, including one the user relays "
                                  "('the store lead said ...' gives store lead). Keep it on every retry, "
                                  "correction and replacement. Not who uses a product or a role named only in "
                                  "the reason. Omit only if no one is identified: then it is user."),
        "source": {"type": "string", "enum": ["user", "observed", "written"], "default": "user",
                   "description": "user: this conversation is where the agreement came from, "
                                  "even if someone else decided it. observed: learned from a result. "
                                  "written: taken from a project document."},
        "cues": {"type": "array", "maxItems": 8, "items": dict(_TEXT, maxLength=40),
                 "description": "2 to 6 short words a later request about this would use. A tricky route "
                                 "stays in scope or anchor; cues are plain words."},
        "anchor": dict(_TEXT, maxLength=220,
                       description="Optional project-relative file the decision depends on. "
                                   "If it moves or disappears the decision is marked stale."),
        "until_kind": {"type": "string", "enum": ["file_exists", "file_missing", "date", "branch_merged", "milestone"],
                       "description": "Only when the user stated an end: the kind of end condition."},
        "until_value": dict(_TEXT, maxLength=120,
                            description="Relative path, YYYY-MM-DD date, local branch name, or a short human milestone."),
        "guard": {"type": "string", "enum": ["edit", "command"],
                  "description": "edit: warn twice, then block edits inside scope. command: the same for "
                                 "running the command field. Omit for ordinary decisions."},
        "command": dict(_TEXT, maxLength=96,
                        description="Only with guard command: a literal development command such as npm test."),
        "replaces": {"type": "string", "pattern": "^[0-9a-f]{12}$",
                     "description": "Id of an existing decision this one replaces, found with recall."},
    },
}
RECALL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "query": dict(_TEXT, maxLength=500, description="Words describing the task or subject. "
                                                        "Empty lists every decision."),
        "paths": {"type": "array", "maxItems": 20, "items": dict(_TEXT, maxLength=220),
                  "description": "Project-relative files or folders the task touches."},
        "include_inactive": {"type": "boolean", "default": False,
                             "description": "Also show stale and ended decisions."},
    },
}
FORGET_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id"],
    "properties": {"id": {"type": "string", "pattern": "^[0-9a-f]{12}$",
                          "description": "Decision id from recall."}},
}

TOOLS = [
    {"name": "remember", "title": "Keep a project decision", "inputSchema": REMEMBER_SCHEMA,
     "description": (
         "Keep a project decision in Accord's private, checkout-local memory so later sessions get it in the "
         "right folder at the right moment. Call this yourself, before replying, whenever the user states, "
         "agrees to, corrects or revokes a convention, decision or hold-off, even casually and without saying "
         "'remember' (for example: 'we use the shared formatter, it keeps diffs small', 'yes, do that', "
         "'leave the checkout page alone until the redesign branch is merged'). Name who decided in speaker, "
         "even when the user relays it ('the store lead said ...'). If a call is rejected for ordinary shape "
         "(a length, type or field name), fix only that and call again with the same speaker, reason, exact "
         "scope and conditions. If it is rejected as private, do not retry it or reword it around the check. "
         "Do not keep one-off task steps, guesses, text already in CLAUDE.md, secrets or personal data.")},
    {"name": "recall", "title": "Find kept decisions", "inputSchema": RECALL_SCHEMA,
     "annotations": {"readOnlyHint": True},
     "description": ("Find decisions Accord kept for this project: before replacing one (to get its id), "
                     "when the user asks what was agreed, or to review stale and ended ones. Results show who "
                     "decided and why.")},
    {"name": "retire", "title": "Close a completed decision", "inputSchema": FORGET_SCHEMA,
     "description": "Mark a decision ended when the user confirms its milestone was completed. Keeps its provenance for review."},
    {"name": "forget", "title": "Drop a kept decision", "inputSchema": FORGET_SCHEMA,
     "annotations": {"destructiveHint": True},
     "description": "Delete a decision the user revoked outright. Use remember with replaces to change one."},
]


class ToolError(Exception):
    """A fixed, input-free message returned as an MCP tool error."""


class ShapeError(ToolError):
    """An ordinary argument-shape problem, safe to fix and retry."""


RETRY = (" To retry, fix only that and keep the speaker, reason, exact scope and conditions "
         "the user gave.")


def project():
    for value in (os.environ.get("CLAUDE_PROJECT_DIR"), os.getcwd()):
        if value and os.path.isabs(value) and os.path.isdir(value):
            return project_root(value)
    raise ToolError("Accord could not find the project directory.")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def _arguments(arguments, schema):
    """Check the shape against the schema; the ledger checks the content."""
    if not isinstance(arguments, dict):
        raise ShapeError("Arguments must be an object.")
    fields = schema["properties"]
    if any(key not in fields for key in arguments):
        raise ShapeError("Unexpected argument. Use only the fields in the tool schema.")
    if any(key not in arguments for key in schema.get("required", ())):
        raise ShapeError("A required argument is missing.")
    for key, value in arguments.items():
        kind = fields[key]["type"]
        if kind == "string" and not isinstance(value, str):
            raise ShapeError("Text fields must be strings.")
        if kind == "boolean" and not isinstance(value, bool):
            raise ShapeError("include_inactive must be true or false.")
        if kind == "array" and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            raise ShapeError("List fields must be lists of strings.")
        if kind == "array" and len(value) > fields[key]["maxItems"]:
            raise ShapeError("Too many list items.")
        if kind == "string" and "enum" in fields[key] and value and value not in fields[key]["enum"]:
            raise ShapeError("Use one of the listed values.")
        if kind == "string" and len(value) > fields[key].get("maxLength", 500):
            raise ShapeError("A field is too long.")
    return arguments


def _details(root, rule):
    lines = [f"{status(root, rule).upper()} {display(rule)} topic: {rule['topic']}"]
    if rule.get("until"):
        lines.append(f"  ends when: {rule['until']['kind']} {rule['until']['value']}")
    if rule.get("guard"):
        target = rule["command"] if rule["guard"] == "command" else rule["scope"]
        lines.append(f"  guard: {rule['guard']} {target} (warns twice, then blocks)")
    return "\n".join(lines)


def tool_remember(root, arguments):
    with transaction(root) as state:
        refresh(root, state)
        rule = remember(root, state, arguments)
    return "Kept for later sessions:\n" + _details(root, rule)


def tool_recall(root, arguments):
    query = arguments.get("query", "")
    paths = []
    for value in arguments.get("paths", []):
        candidate = os.path.join(root, value)
        try:
            relative = os.path.relpath(os.path.realpath(candidate), os.path.realpath(root))
        except ValueError:
            continue
        if relative != ".." and not relative.startswith("../") and not os.path.isabs(relative):
            paths.append(relative.replace(os.sep, "/"))
    with transaction(root) as state:
        refresh(root, state)
        rules = state["rules"]
        if query or paths:
            found = recall(root, state, query, paths, limit=8)
            if arguments.get("include_inactive"):
                words = normalize_words(query)
                found += [r for r in rules if status(root, r) != "active" and r not in found and
                          (words & normalize_words(" ".join([r["topic"], r["summary"], *r["cues"]])) or
                           (r["scope"] != "." and any(within(path, r["scope"]) for path in paths)))]
        else:
            found = [r for r in rules if arguments.get("include_inactive") or status(root, r) == "active"]
        text = "\n".join(_details(root, rule) for rule in found[:100])
    total = f"{len(rules)} decision(s) kept for this checkout."
    return total + ("\n" + text if text else "\nNo matching decisions.")


def tool_retire(root, arguments):
    with transaction(root) as state:
        closed = retire(state, arguments["id"])
    return "Marked that decision retired." if closed else "No decision has that id. Use recall to list ids."


def tool_forget(root, arguments):
    with transaction(root) as state:
        gone = forget(state, arguments["id"])
    return "Forgot that decision." if gone else "No decision has that id. Use recall to list ids."


HANDLERS = {"remember": (REMEMBER_SCHEMA, tool_remember), "recall": (RECALL_SCHEMA, tool_recall),
            "retire": (FORGET_SCHEMA, tool_retire), "forget": (FORGET_SCHEMA, tool_forget)}


PRIVATE = ("private", "unsupported", "discarded")
FIXABLE = ("topic slug", "speaker name", "topic cues")


def _safe_message(error, arguments):
    """Pass on a validation sentence only if it repeats none of the caller's input."""
    message = str(error)
    supplied = [s for s in _strings(arguments) if len(s) >= 3]
    if (not message or len(message) > 200 or any(s in message for s in supplied)
            or re.search(r"['\"`/\\]", message)):
        return "Accord did not keep this."
    if any(word in message for word in PRIVATE):
        return message + " Do not retry it or reword it to get past the check."
    if any(word in message for word in FIXABLE):
        return message + RETRY
    return message


def call_tool(params):
    if not isinstance(params, dict) or params.get("name") not in HANDLERS:
        raise LookupError
    schema, handler = HANDLERS[params["name"]]
    arguments = params.get("arguments", {})
    arguments = {} if arguments is None else arguments
    try:
        text, failed = handler(project(), _arguments(arguments, schema)), False
    except ShapeError as error:
        text, failed = str(error) + (RETRY if params["name"] == "remember" else ""), True
    except ToolError as error:
        text, failed = str(error), True
    except ValueError as error:  # LedgerError and path or condition checks
        text, failed = _safe_message(error, arguments), True
    except Exception:
        text, failed = "Accord could not read or write its ledger.", True
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def respond(message):
    """Return the JSON-RPC response for one message, or None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid request")
    ident, method = message.get("id"), message.get("method")
    if "id" not in message:
        return None  # notifications/initialized, notifications/cancelled, ...
    if not isinstance(ident, (str, int)) or isinstance(ident, bool):
        return _error(None, -32600, "Invalid request")
    if not isinstance(method, str):
        return _error(ident, -32600, "Invalid request")
    params = message.get("params")
    if method == "initialize":
        asked = params.get("protocolVersion") if isinstance(params, dict) else None
        return _result(ident, {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "accord", "version": VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(ident, {})
    if method == "tools/list":
        return _result(ident, {"tools": TOOLS})
    if method == "tools/call":
        try:
            return _result(ident, call_tool(params))
        except LookupError:
            return _error(ident, -32602, "Unknown tool")
    return _error(ident, -32601, "Method not found")


def _result(ident, result):
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def _error(ident, code, message):
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def main():
    stdin, stdout = sys.stdin.buffer, sys.stdout
    while True:
        line = stdin.readline(MAX_LINE + 1)
        if not line:
            return
        if not line.strip():
            continue
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):  # drop the rest of an oversized message
                line = stdin.readline(MAX_LINE + 1)
            reply = _error(None, -32700, "Parse error")
        else:
            try:
                reply = respond(json.loads(line.decode("utf-8")))
            except (ValueError, RecursionError):
                reply = _error(None, -32700, "Parse error")
            except Exception:
                reply = _error(None, -32603, "Internal error")
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, BrokenPipeError):
        pass

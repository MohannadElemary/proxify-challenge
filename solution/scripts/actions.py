"""Recognize narrow tool actions, enforce repeated rules, and learn command repairs."""

import hashlib
import os
from pathlib import Path
import re
import shlex
import stat
import time

from ledger import LedgerError, remember, retire, status, utcnow, within
from privacy import contains_known_secret, known_secret_values, safe_command, safe_path, safe_text


_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_PATH_WORD = r"""(?:[\w./-]+|'[\w./ -]+'|"[\w./ -]+")"""
_CD = re.compile(rf"^cd\s+(?P<dir>{_PATH_WORD})\s*&&\s*(?P<body>.+)$")
_REDIRECT = re.compile(
    r"""^(?:echo|printf|cat)(?:[ \t]+(?:[\w./:%-]+|'[^'<>\n]*'|"[^"\\$`<>\n]*"))*"""
    rf"[ \t]*>>?[ \t]*(?P<out>{_PATH_WORD})$"
)
_LINE = re.compile(
    r"^\s*(?:(?:[-*+]|\d+[.)])\s+)?(?:never|do not|don't)\s+"
    r"(?:manually\s+)?(?P<verb>edit|modify|change|touch|write to|run|use)\s+"
    r"(?P<body>.+)$", re.I,
)
_FILE_TARGET = re.compile(
    r"(?:(?:the\s+)?(?:files|anything)\s+(?:in|under)\s+)?"
    r"(?:the\s+)?(?:(?:file|folder|directory)\s+)?(?P<literal>`[^`]+`|[^\s,;`]+)"
    r"(?:\s+(?:file|folder|directory))?(?:\s+(?:directly|manually|by hand))?", re.I,
)
_COMMAND_TARGET = re.compile(
    r"(?:the\s+)?(?:command\s+)?(?P<literal>`[^`]+`|[^`]+?)(?:\s+command)?(?:\s+here)?", re.I,
)
_REASON = re.compile(r"\s+because\s+", re.I)
_ALTERNATIVE = re.compile(r"[;,]\s*(?=(?:use|run|prefer)\s+)|\.\s+(?=(?:use|run|prefer)\s+)", re.I)
_CONDITIONAL = re.compile(r"\b(unless|except|until|without|before|after|during|when|if)\b", re.I)
_EXCEPTION = re.compile(r"\b(unless|except|only if|apart from)\b", re.I)
_MANAGERS = {"npm", "pnpm", "bun", "yarn"}
_FAIL_TTL = 15 * 60
_DIR_OPTIONS = {"npm": {"--prefix"}, "pnpm": {"-C", "--dir"}, "yarn": {"--cwd"},
                "composer": {"-d", "--working-dir"}}
_RUNNER_REPORTING = {
    "pytest": {"-q", "-v", "-vv", "--quiet", "--verbose", "--disable-warnings"},
    "unittest": {"-q", "-v", "--quiet", "--verbose"},
    "phpunit": {"--colors=never", "--no-progress"},
    "php artisan test": {"--no-ansi", "--ansi"},
}
_REPORTING_RUNNERS = {
    "python -m pytest": "pytest", "python3 -m pytest": "pytest", "pytest": "pytest",
    "python -m unittest": "unittest", "python3 -m unittest": "unittest",
    "phpunit": "phpunit", "vendor/bin/phpunit": "phpunit", "./vendor/bin/phpunit": "phpunit",
    "php artisan test": "php artisan test",
}
_SELECTOR = re.compile(r"(?:--(?:filter|testsuite|group|grep|testNamePattern)(?:=[\w.:/-]+)?"
                       r"|-k|-m|-t|--runInBand|--no-coverage|-q|-v)")
_UNKNOWN = object()
_TEST_TARGET = re.compile(r"(?:[\w.-]+/)+[\w./:-]*|[\w.-]+\.(?:py|php|js|mjs|cjs|tsx?|jsx)(?:::[\w:]+)?")


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


def _relative(root, cwd, target="."):
    if not isinstance(target, (str, Path)) or not str(target).strip():
        return None
    try:
        path = (Path(root) / cwd / target).resolve()
        return path.relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError, RuntimeError, TypeError):
        return None


def _runner_command(command, for_guard):
    """Preserve the admitted vocabulary; operands never become learned data."""
    exact = safe_command(command)
    if exact:
        return exact
    # This is intentionally narrower than shell tokenization. Dynamic forms,
    # pipelines, globs and quoted expressions cannot establish a command fact.
    if not re.fullmatch(r"[A-Za-z0-9_./: =-]+", command):
        return ""
    words = command.split()
    for count in range(min(len(words) - 1, 4), 0, -1):
        base = safe_command(" ".join(words[:count]))
        if not base:
            continue
        tail = words[count:]
        reporting = _RUNNER_REPORTING.get(_REPORTING_RUNNERS.get(base), set())
        if all(arg in reporting for arg in tail):
            return base
        if not for_guard:
            return ""
        # A guard on the entire test command still applies to one target.
        # A test selection is never evidence about the full suite for learning.
        # A flag whose value is missing, or an operand that steps out of this
        # folder, makes the invocation ambiguous rather than the base command.
        expects_value = False
        for arg in tail:
            if ".." in re.split(r"[/=:]", arg):
                return ""
            if expects_value:
                if not re.fullmatch(r"[\w./:-]+", arg) or arg.startswith("-"):
                    return ""
                expects_value = False
            elif arg in reporting or arg == "--" or _TEST_TARGET.fullmatch(arg):
                continue
            elif _SELECTOR.fullmatch(arg):
                expects_value = arg in {"--filter", "--testsuite", "--group", "--grep",
                                        "--testNamePattern", "-k", "-m", "-t"}
            else:
                return ""
        return "" if expects_value else base
    return ""


def _already_entered(root, cwd, target):
    """The reported cwd, only if it is provably where `cd target` led.

    Claude Code reports the post-command directory after a successful Bash
    call. Accept that reading only when the trailing names of the reported path
    are literally the cd operand and replaying the cd from the implied origin,
    inside this project, resolves to the same place. Returns _UNKNOWN when the
    operand cannot be inverted (parent steps, home expansion), so the caller
    cannot fall back to the other reading by default.
    """
    reported = Path(cwd)
    if Path(target).is_absolute():
        same = Path(target).resolve() == reported.resolve()
        return _relative(root, cwd) if same else None
    parts = [part for part in Path(target).parts if part != "."]
    if not parts:
        return _relative(root, cwd)
    if any(part == ".." or part.startswith("~") for part in parts):
        return _UNKNOWN
    if len(parts) >= len(reported.parts) or list(reported.parts[-len(parts):]) != parts:
        return None
    origin = Path(*reported.parts[:-len(parts)])
    if _relative(root, origin) is None:
        return None
    try:
        if (origin / Path(*parts)).resolve() != reported.resolve():
            return None
    except (OSError, RuntimeError):
        return None
    return _relative(root, cwd)


def _shell_action(root, cwd, command, for_guard=False, reported_after=False):
    """Only parse an optional literal cd, an approved command, or simple writes.

    `reported_after` marks a cwd that may already reflect a successful cd.
    Callers that report the directory the command started in still match the
    plain reading. When both readings name different existing folders, the
    action has no location rather than a guessed one.
    """
    if not isinstance(command, str) or len(command) > 2048 or "\n" in command:
        return None, "", []
    location = _relative(root, cwd)
    command = command.strip()
    cd = _CD.fullmatch(command)
    if cd:
        target = shlex.split(cd["dir"])[0]
        readings = {_relative(root, cwd, target)}
        if reported_after:
            moved = _already_entered(root, cwd, target)
            if moved is _UNKNOWN:
                return None, "", []
            readings.add(moved)
        readings = {found for found in readings
                    if found is not None and (Path(root) / found).is_dir()}
        if len(readings) != 1:
            return None, "", []
        location = readings.pop()
        command = cd["body"].strip()
    if location is None:
        return None, "", []
    # Package managers that explicitly change the working directory belong to
    # that package. Never interpret arbitrary selectors or read package data.
    prefix = re.fullmatch(rf"(\w+)\s+(\S+)\s+({_PATH_WORD})\s+(.+)", command)
    if prefix and prefix[2] in _DIR_OPTIONS.get(prefix[1], ()):
        location = _relative(root, location, shlex.split(prefix[3])[0])
        if location is None or not (Path(root) / location).is_dir():
            return None, "", []
        command = prefix[1] + " " + prefix[4]
    signature = _runner_command(command, for_guard)
    if signature:
        return location, signature, []
    operands = []
    redirect = _REDIRECT.fullmatch(command)
    if redirect:
        operands = [shlex.split(redirect["out"])[0]]
    elif re.fullmatch(rf"(?:rm|mv|cp|touch)(?:\s+{_PATH_WORD})+", command):
        verb, *words = shlex.split(command)
        while words and words[0].startswith("-"):
            flag = words.pop(0)
            if flag == "--":
                break
            if not re.fullmatch({"rm": "-[rRfi]+", "mv": "-[fin]+", "cp": "-[rRfin]+",
                                 "touch": "-c"}[verb], flag):
                return location, "", []
        if words and all(not word.startswith("-") for word in words):
            if verb in {"rm", "touch"}:
                operands = words
            elif len(words) == 2:
                source, destination = words
                operands = words[:] if verb == "mv" else [destination]
                dest_path = _relative(root, location, destination)
                if dest_path is not None and (Path(root) / dest_path).is_dir():
                    operands.append(str(Path(destination) / Path(source).name))
    paths = [_relative(root, location, path) for path in operands]
    return location, "", [path for path in paths if path is not None]


def _read_doc(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return ""
            data = stream.read(65537)
        return data.decode("utf-8") if len(data) <= 65536 else ""
    except (OSError, UnicodeError):
        return ""


def _written_rules(root, paths, command, location, state):
    # Inspect the instruction chain for this action only. A nested document
    # applies to its own subtree, even when a root session targets it by path.
    directories = set()
    parents = [location] if command else [str(Path(path).parent) for path in paths]
    for parent in parents:
        while parent not in directories and len(directories) < 64:
            directories.add(parent)
            if parent == ".":
                break
            parent = str(Path(parent).parent)
    if not directories:
        return []
    counters = state.get("written_guards", {})
    matches = []
    secrets = None
    docs = [(directory, Path(directory) / "CLAUDE.md") for directory in sorted(directories)]
    if "." in directories and not (Path(root) / ".claude").is_symlink():
        docs.append((".", Path(".claude/CLAUDE.md")))
    for directory, doc in docs:
        source = doc.as_posix()
        document = _read_doc(Path(root) / doc)
        doc_key = _digest(source)
        # Counters are addressed by the current source line. Changing/removing
        # that line invalidates its previous history without editing the file.
        records = counters.get(doc_key, {})
        live = set()
        fence = ""
        for line in document.splitlines():
            marker = re.match(r"^\s*(`{3,}|~{3,})", line)
            if marker:
                if not fence:
                    fence = marker[1]
                elif marker[1].startswith(fence):
                    fence = ""
                continue
            if fence or not (match := _LINE.fullmatch(line)):
                continue
            # A conditional clause in the restriction changes its applicability.
            # A "when" in the explanatory rationale does not.
            qualifier = _REASON.split(match["body"], maxsplit=1)[0]
            if _CONDITIONAL.search(qualifier) or _EXCEPTION.search(match["body"]):
                continue
            restriction = _ALTERNATIVE.split(qualifier, maxsplit=1)[0].strip().rstrip(".,;!").rstrip()
            if not safe_text(line.strip(), 320) or not safe_path(directory):
                continue
            if secrets is None:
                try:
                    secrets = known_secret_values(root)
                except (OSError, ValueError):
                    # Source lines cannot be screened. Existing structured
                    # guards still apply independently of this document.
                    return []
            if contains_known_secret(line + " " + source, secrets):
                continue
            verb = match["verb"].lower()
            if verb in {"run", "use"}:
                target_match = _COMMAND_TARGET.fullmatch(restriction)
                if not target_match:
                    continue
                target = target_match["literal"].strip("`")
                manager = verb == "use" and target in _MANAGERS
                guard_command = target if manager else safe_command(target)
                if not guard_command:
                    continue
                # command is a complete, allowlisted command from _shell_action.
                # Never infer package-manager use from arbitrary shell text.
                command_target = command.partition(" ")[0] if manager else command
                applies = bool(command and command_target == guard_command and within(location, directory))
                detail = f"Do not {verb} {guard_command} in {directory}."
            else:
                target_match = _FILE_TARGET.fullmatch(restriction)
                if not target_match:
                    continue
                literal = target_match["literal"]
                if literal.lower() in {"the", "this", "that", "it", "them", "files", "anything", "everything", "here"}:
                    continue
                target = literal.strip("`")
                target = target.removeprefix("./").removesuffix("/**").removesuffix("/")
                if not safe_path(target) or target == ".":
                    continue
                scope = _relative(root, directory, target)
                if (scope is None or not within(scope, directory) or not safe_path(scope)
                        or contains_known_secret(scope, secrets)):
                    continue
                applies = any(within(path, scope) for path in paths)
                detail = f"Leave {scope} unchanged."
            key = _digest(line.strip())
            live.add(key)
            if applies:
                records.setdefault(key, {"attempts": 0})
                matches.append((records[key], f"{detail} See {source}."))
        kept = {key: record for key, record in records.items() if key in live}
        if kept:
            counters[doc_key] = dict(list(kept.items())[-64:])
        else:
            counters.pop(doc_key, None)
    if counters:
        # Only touched instructions allocate counters. Keep a bounded history.
        state["written_guards"] = dict(list(counters.items())[-64:])
    else:
        state.pop("written_guards", None)
    return matches


def _attempt(record, event_id):
    events = record.get("event_attempts", {})
    key = _digest(event_id) if isinstance(event_id, str) and event_id else ""
    if key and key in events:
        return events[key]
    attempt = min(3, record.get("attempts", 0) + 1)
    record["attempts"] = attempt
    if key:
        events[key] = attempt
        record["event_attempts"] = dict(list(events.items())[-16:])
    return attempt


def preflight(root, state, tool_name, tool_input, cwd, event_id=""):
    """Return ('', ''), a contextual warning, or a Claude Code tool denial."""
    if not isinstance(tool_input, dict):
        return "", ""
    if tool_name == "Bash":
        location, command, paths = _shell_action(root, cwd, tool_input.get("command"), for_guard=True)
    elif tool_name in _EDIT_TOOLS:
        field = "notebook_path" if tool_name == "NotebookEdit" else "file_path"
        location = _relative(root, cwd)
        path = _relative(root, cwd, tool_input.get(field))
        command, paths = "", ([path] if path is not None else [])
    else:
        return "", ""
    if location is None or not (command or paths):
        return "", ""
    matches = []
    for rule in state["rules"]:
        guard = rule.get("guard")
        if guard not in {"edit", "command"}:
            continue
        scope = _relative(root, ".", rule["scope"])
        if scope is None:
            continue
        edit = guard == "edit" and any(within(path, scope) for path in paths)
        run = guard == "command" and command == rule.get("command") and within(location, scope)
        if (edit or run) and status(root, rule) == "active":
            matches.append((rule, rule["summary"] + (" " + rule["reason"] if rule["reason"] else "")))
    matches += _written_rules(root, paths, command, location, state)
    if not matches:
        return "", ""
    scored = [(_attempt(record, event_id), detail) for record, detail in matches]
    attempt, detail = max(scored, key=lambda pair: pair[0])
    if attempt >= 3:
        return "deny", "Accord blocked this action after two prior attempts. " + detail
    return "warn", f"Accord warning {attempt}/2. " + detail


def _intent(command):
    words = set(re.findall("[a-z0-9]+", command))
    families = (
        ("format", {"fmt", "format", "pint", "prettier"}),
        ("types", {"typecheck", "types", "type", "phpstan"}),
        ("lint", {"lint", "eslint", "clippy", "vet", "style"}),
        ("test", {"test", "tests", "pytest", "phpunit", "rspec", "pest", "jest", "vitest",
                  "unittest", "coverage"}),
        ("build", {"build"}),
        ("check", {"ci", "check", "checks", "verify", "validate"}),
    )
    return next((name for name, tokens in families if words & tokens), "")


def observe_command(root, state, tool_name, tool_input, cwd, session_id, success):
    """Pair a failed command with the next successful command of the same purpose."""
    if tool_name != "Bash" or not isinstance(tool_input, dict) or not isinstance(session_id, str) or not session_id:
        return ""
    # PostToolUse reports the directory after a successful cd; a failed call
    # reports where it started. A failure never uses the moved reading: when
    # the cd itself failed, the body never ran anywhere.
    location, command, _ = _shell_action(root, cwd, tool_input.get("command"), reported_after=bool(success))
    now = int(time.time())
    pending = {key: value for key, value in state.get("failures", {}).items()
               if 0 <= now - value.get("at", 0) < _FAIL_TTL}
    state["failures"] = pending
    key = _digest(session_id)
    prior = pending.pop(key, None)
    intent = _intent(command)
    if not intent or location is None or not safe_path(location):
        return ""
    if contains_known_secret(command + " " + location, known_secret_values(root)):
        return ""
    scope = _digest(location)
    if not success:
        pending[key] = {"scope": scope, "command": command, "at": now}
        if len(pending) > 32:
            del pending[next(iter(pending))]
        return ""
    topic = f"observed-{intent}-command"
    resolved = ""
    for rule in state["rules"]:
        if (rule["source"] == "observed" and rule["topic"] == topic and rule["scope"] == location
                and rule["guard"] == "command" and rule["command"] == command and not rule.get("retired_at")):
            retire(state, rule["id"])
            resolved = f"Accord retired the workaround because {command} now succeeds here."
    if not prior or prior.get("scope") != scope:
        return resolved
    failed = prior["command"]
    if failed == command or safe_command(failed) != failed or _intent(failed) != intent:
        return resolved
    summary = f"Use {command} for the {intent} task."
    if any(rule["source"] != "observed" and rule["scope"] == location and
           (rule["topic"] == topic or rule["summary"].casefold() == summary.casefold())
           for rule in state["rules"]):
        return resolved
    try:
        rule = remember(root, state, {
            "topic": topic, "summary": summary,
            "reason": f"{failed} failed here and {command} succeeded.", "scope": location,
            "speaker": "Claude Code", "source": "observed", "guard": "command", "command": failed,
            "cues": [intent, failed, command],
        })
    except LedgerError:
        return resolved
    if rule.pop("retired_at", None):
        # A new observed failure-and-repair pair is fresh evidence. Attempts
        # from the previous lifetime do not count towards this guard.
        rule["updated_at"] = utcnow()
        rule["attempts"] = 0
        rule.pop("event_attempts", None)
    learned = "Accord learned a command repair. " + rule["summary"] + " " + rule["reason"]
    return (resolved + " " + learned).strip()

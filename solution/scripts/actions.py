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
# Markdown emphasis may wrap any word of the restriction head. Only a known
# label may precede it; arbitrary leading prose ("When releasing:") does not.
_EM = r"[*_]{0,3}"
_LINE = re.compile(
    r"^(?P<indent>[ \t]*)(?:(?P<bullet>[-*+]|\d+[.)])[ \t]+)?"
    rf"(?:{_EM}(?:important|note|warning|caution|critical|rule)(?:{_EM}:|:{_EM})[ \t]+)?"
    rf"{_EM}(?:never|do[ \t]+{_EM}not|don['’]t|must[ \t]+{_EM}(?:not|never)){_EM}[ \t]+"
    rf"(?:{_EM}(?:manually|directly){_EM}[ \t]+)?"
    rf"{_EM}(?P<verb>edit|modify|change|touch|write[ \t]+to|run|use){_EM}[ \t]+(?P<body>.+)$", re.I,
)
_FILE_TARGET = re.compile(
    r"(?:(?:the\s+)?(?:files|anything)\s+(?:in|under)\s+)?"
    r"(?:the\s+)?(?:(?:file|folder|directory)\s+)?(?P<literal>`[^`]+`|[^\s,;`]+)"
    r"(?:\s+(?:file|folder|directory))?(?:\s+(?:directly|manually|by\s+hand|in\s+place|yourself))?", re.I,
)
_COMMAND_TARGET = re.compile(
    r"(?:the\s+)?(?:command\s+)?(?P<literal>`[^`]+`|[^`]+?)(?:\s+command)?(?:\s+(?:here|directly))?", re.I,
)
_VAGUE = {"the", "this", "that", "these", "those", "it", "them", "any", "other", "such",
          "files", "anything", "everything", "here"}
# The first separator ends the restriction. What follows is a reason, an
# explanation such as "— it is generated" or "(generated)", or an alternative.
_SEPARATOR = re.compile(r"\s+because\s+|\s*[—–]\s*|\s+--?\s+(?=[a-z])|\s*\(|:\s+|\s*;\s*|,\s+|[.!?]\s+", re.I)
_CONDITIONAL = re.compile(
    r"\b(?:unless|except|until|till|without|before|after|during|when|whenever|while|if|only|otherwise|outside"
    r"|in\s+(?:ci|production|prod|staging|release)|on\s+(?:the\s+)?(?:ci|main|master|release|production|prod|staging)"
    r"|for\s+(?:release|production|now))\b", re.I)
_EXCEPTION = re.compile(r"\b(?:unless|except|only\s+if|apart\s+from|other\s+than|but|however)\b", re.I)
_ALTERNATIVE = re.compile(
    r"(?:^|[;,:(—–]\s*|[.!?]\s+|\s-\s)(?:(?:instead|rather)[,\s]+)?(?P<alt>(?:use|run|prefer|create|add|write"
    r"|regenerate|update|edit|change|modify|call|ask)\b.*?)\s*(?=[.!?](?:\s|$)|[;()—–]|$)", re.I)
_MANAGERS = {"npm", "pnpm", "bun", "yarn"}
# Literal migration commands a guard may hold. Only these conventional
# arguments still apply the migrations; the guard returns the base command,
# so an argument (or a --database= value) is never stored or echoed.
# help, status, --pretend, --plan and --check are not applied migrations.
_MIGRATION_ARGS = {
    "php artisan migrate": {"--force", "--no-interaction", "-n"},
    "python manage.py migrate": {"--noinput", "--no-input"},
    "python3 manage.py migrate": {"--noinput", "--no-input"},
    "rails db:migrate": set(),
}
_MIGRATION_DATABASE = {"php artisan migrate", "python manage.py migrate", "python3 manage.py migrate"}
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
    "php artisan test": "php artisan test", "uv run pytest": "pytest",
}
# `<manager> run <name>` is the same entry point as `<manager> <name>` when the
# manager forwards that name to its script runner. npm only does so for test;
# these names are built-in commands of their manager instead.
_BUILTIN = {"yarn": {"check"}, "bun": {"test", "build"}, "composer": {"validate"}, "pnpm": set()}
_ASSIGN = re.compile(r"[A-Za-z_]\w*=[\w./:@%+-]*")
_PLAIN = re.compile(r"[\w.][\w./-]*|/[\w./-]+")
_CAT_HEREDOC = re.compile(
    rf"cat[ \t]+(?:>>?[ \t]*(?P<out>{_PATH_WORD})[ \t]+<<-?[ \t]*(?:\w+|'\w+'|\"\w+\")"
    rf"|<<-?[ \t]*(?:\w+|'\w+'|\"\w+\")[ \t]+>>?[ \t]*(?P<after>{_PATH_WORD}))[ \t]*"
)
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
        # A bare manager name is admitted only as an exact, explicit family
        # ban. It never becomes the base of an unrecognized invocation: those
        # are matched by _managers and keep no signature.
        if not base or base in _MANAGERS:
            continue
        tail = words[count:]
        if base in _MIGRATION_ARGS:
            if not for_guard:
                return ""
            allowed = _MIGRATION_ARGS[base]
            database = base in _MIGRATION_DATABASE
            if all(arg in allowed or (database and re.fullmatch(r"--database=[\w.-]+", arg)
                                      and ".." not in arg) for arg in tail):
                return base
            return ""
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


def _enter(root, cwd, command, reported_after=False):
    """(location, body) after an optional leading literal cd; (None, '') when unknown.

    `reported_after` marks a cwd that may already reflect a successful cd.
    Callers that report the directory the command started in still match the
    plain reading. When both readings name different existing folders, the
    action has no location rather than a guessed one.
    """
    if not isinstance(command, str) or len(command) > 2048 or "\n" in command:
        return None, ""
    location = _relative(root, cwd)
    command = command.strip()
    cd = _CD.fullmatch(command)
    if cd:
        target = shlex.split(cd["dir"])[0]
        readings = {_relative(root, cwd, target)}
        if reported_after:
            moved = _already_entered(root, cwd, target)
            if moved is _UNKNOWN:
                return None, ""
            readings.add(moved)
        readings = {found for found in readings
                    if found is not None and (Path(root) / found).is_dir()}
        if len(readings) != 1:
            return None, ""
        location = readings.pop()
        command = cd["body"].strip()
    return (location, command) if location is not None else (None, "")


def _split_unquoted(text):
    """Simple commands separated by unquoted control operators, or None if quoting is unbalanced."""
    parts, operators, start, index, quote = [], [], 0, 0, ""
    while index < len(text):
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
            elif char == "\\" and quote == '"':
                index += 1
        elif char in "'\"":
            quote = char
        elif char == "\\":
            index += 1
        elif char in "&|;":
            operator = text[index:index + 2] if text[index:index + 2] in ("&&", "||") else char
            parts.append(text[start:index])
            operators.append(operator)
            index += len(operator)
            start = index
            continue
        index += 1
    if quote:
        return None
    return parts + [text[start:]], operators


def _words(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return None


def _heredoc_head(command):
    """The first line of a single heredoc whose literal terminator ends the command."""
    first, _, rest = command.partition("\n")
    tag = re.search(r"<<(-?)[ \t]*(?:(\w+)|'(\w+)'|\"(\w+)\")", first)
    if len(command) > 262144 or first.count("<<") != 1 or not tag:
        return None
    word = tag[2] or tag[3] or tag[4]
    lines = rest.split("\n")
    for index, line in enumerate(lines):
        if (line.lstrip("\t") if tag[1] else line) == word:
            # Anything after the terminator is another command: ambiguous.
            return first if not "".join(lines[index + 1:]).strip() else None
    return None


def _sed_targets(words):
    """Literal files that `sed -i` edits in place; [] when any operand is unclear."""
    in_place, script, operands, index = False, False, [], 1
    while index < len(words):
        word = words[index]
        if word == "--":
            operands += words[index + 1:]
            break
        if re.fullmatch(r"-[Enrsuz]*i\S*|--in-place(?:=\S*)?", word):
            in_place = True
            if word in ("-i", "--in-place") and index + 1 < len(words) and words[index + 1] == "":
                index += 1  # BSD sed: an empty backup suffix.
        elif word in ("-e", "--expression", "-f", "--file"):
            if index + 1 >= len(words):
                return []
            script, index = True, index + 1
        elif re.fullmatch(r"--(?:expression|file)=.*", word):
            script = True
        elif re.fullmatch(r"-[Enrsuz]+|--(?:regexp-extended|quiet|silent|separate|null-data|posix)", word):
            pass
        elif word.startswith("-"):
            return []
        else:
            operands.append(word)
        index += 1
    # Without -e or -f, the first operand is the script, wherever options sit.
    files = operands if script else operands[1:]
    if not in_place or not all(_PLAIN.fullmatch(name) for name in files):
        return []
    return files


def _tee_targets(producer, consumer):
    """Literal tee files fed by a constant echo or printf; [] otherwise."""
    source = _words(producer)
    if not source or source[0] not in ("echo", "printf") or re.search(r"[$`<>]", producer):
        return []
    return _tee_files(consumer)


def _tee_files(command):
    """Literal files a simple `tee [-a] file...` opens for writing; [] when unclear.

    Even with no producer, tee truncates (or appends to) each named file. Only
    plain literal names count: an input redirect, a dynamic path or any other
    option leaves the call unrecognized rather than guessed.
    """
    words = _words(command)
    if not words or words[0] != "tee" or re.search(r"[$`<]", command):
        return []
    rest = words[1:]
    if rest[-2:] == [">", "/dev/null"]:
        rest = rest[:-2]
    elif rest[-1:] == [">/dev/null"]:
        rest = rest[:-1]
    files = [word for word in rest if word not in ("-a", "--append")]
    return files if all(_PLAIN.fullmatch(name) for name in files) else []


def _managers(root, cwd, command):
    """(manager, folder) for each package manager a command list plainly executes.

    Only the first word of a simple command counts, so `echo npm install` and
    quoted text never do. Operands are not returned and never kept. A later cd
    makes the remaining folders unknown, so the scan stops there.
    """
    location, body = _enter(root, cwd, command)
    split = _split_unquoted(body) if location is not None else None
    found = []
    for segment in (split[0] if split else []):
        words = _words(segment)
        if words is None:
            return []
        while words and _ASSIGN.fullmatch(words[0]):
            words.pop(0)
        if not words:
            continue
        if words[0] in ("cd", "pushd", "popd"):
            break
        if words[0] not in _MANAGERS:
            continue
        place = location
        option, _, inline = (words[1] if len(words) > 1 else "").partition("=")
        if option in _DIR_OPTIONS.get(words[0], ()):
            target = inline or (words[2] if len(words) > 2 else "")
            place = _relative(root, location, target) if target else None
            if place is None or not (Path(root) / place).is_dir():
                continue
        found.append((words[0], place))
    return found


def _shell_action(root, cwd, command, for_guard=False, reported_after=False):
    """Only parse an optional literal cd, an approved command, or simple literal writes."""
    if not isinstance(command, str):
        return None, "", []
    heredoc = "\n" in command
    if heredoc:
        command = _heredoc_head(command)
    location, command = _enter(root, cwd, command, reported_after)
    if location is None:
        return None, "", []
    if heredoc:
        # Only the target of `cat > file <<TAG` is read; the body is data.
        written = _CAT_HEREDOC.fullmatch(command)
        target = written and shlex.split(written["out"] or written["after"])[0]
        path = _relative(root, location, target) if target else None
        return location, "", [path] if path is not None else []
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
    split = _split_unquoted(command)
    words = _words(command) if split and not split[1] else None
    if redirect:
        operands = [shlex.split(redirect["out"])[0]]
    elif words and words[0] == "sed":
        operands = _sed_targets(words)
    elif split and split[1] == ["|"]:
        operands = _tee_targets(*split[0])
    elif words and words[0] == "tee":
        operands = _tee_files(command)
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


def _restriction(body):
    """(restriction, alternative) of an unconditional rule body, else None.

    The first separator ends the restriction. An exception anywhere, or a
    condition anywhere except in a "because" rationale, means the rule does
    not always apply. Code spans are masked so their text never splits or
    qualifies the line.
    """
    body = re.sub(r"(?<![\w*_])([*_]{1,3})(`[^`]+`)\1(?![\w*_])", r"\2", body)
    body = re.sub(r"(?<![\w*])(\*{1,3})([^*\s`]+)\1(?![\w*])", r"\2", body)
    spans = []

    def mask(found):
        spans.append(found[0])
        return f"\x00{len(spans) - 1}\x00"

    def unmask(text):
        return re.sub("\x00(\\d+)\x00", lambda found: spans[int(found[1])], text)

    masked = re.sub(r"`[^`]+`", mask, body)
    cut = _SEPARATOR.search(masked)
    head, tail = (masked[:cut.start()], masked[cut.start():]) if cut else (masked, "")
    if _EXCEPTION.search(masked) or _CONDITIONAL.search(head):
        return None
    if tail and not re.match(r"\s+because\s", tail, re.I) and _CONDITIONAL.search(tail):
        return None
    for _ in range(2):  # A closing emphasis and the final full stop, in either order.
        head = re.sub("(?<=\x00)[*_]{1,3}$|\\*{1,3}$", "", head.strip()).rstrip(".,;:!?").rstrip()
    found = _ALTERNATIVE.search(tail)
    alternative = unmask(found["alt"]).strip() if found else ""
    return unmask(head), (alternative if safe_text(alternative, 160) else "")


def _written_rules(root, paths, command, location, state, managers=()):
    # Inspect the instruction chain for this action only. A nested document
    # applies to its own subtree, even when a root session targets it by path.
    directories = set()
    parents = (([location] if command else []) + [place for _, place in managers]
               + [str(Path(path).parent) for path in paths])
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
        fence, comment = "", False
        for line in document.splitlines():
            if comment:
                comment = "-->" not in line
                continue
            marker = re.match(r"^\s*(`{3,}|~{3,})", line)
            if marker:
                if not fence:
                    fence = marker[1]
                elif marker[1].startswith(fence):
                    fence = ""
                continue
            # A NUL is the internal span sentinel of _restriction. A malformed
            # line containing it is skipped so it cannot disable other guards.
            if fence or "\x00" in line:
                continue
            if "<!--" in line and "-->" not in line.split("<!--", 1)[1]:
                comment = True
                continue
            # Blockquotes, tables and headings never match. A deep indent
            # without a list marker is an indented code block.
            match = _LINE.fullmatch(line)
            if not match or (len(match["indent"].expandtabs(4)) >= 4 and not match["bullet"]):
                continue
            parsed = _restriction(match["body"])
            if parsed is None:
                continue
            restriction, alternative = parsed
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
            verb = " ".join(match["verb"].lower().split())
            if verb in {"run", "use"}:
                target_match = _COMMAND_TARGET.fullmatch(restriction)
                if not target_match:
                    continue
                target = target_match["literal"].strip("`")
                if verb == "use" and target in _MANAGERS:
                    # Only a broad manager ban reads the manager name of a
                    # plain invocation. Explicit command holds stay exact.
                    applies = any(name == target and within(place, directory) for name, place in managers)
                    guard_command = target
                else:
                    # command is a complete, allowlisted command from _shell_action.
                    guard_command = safe_command(target)
                    if not guard_command:
                        continue
                    applies = bool(command and command == guard_command and within(location, directory))
                where = "this project" if directory == "." else directory
                detail = f"Do not {verb} {guard_command} in {where}."
            else:
                target_match = _FILE_TARGET.fullmatch(restriction)
                if not target_match:
                    continue
                literal = target_match["literal"]
                if literal.lower() in _VAGUE:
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
                # The alternative is shown, never stored: counters keep only digests.
                suggested = f" {source} suggests: {alternative.rstrip('.')}." if alternative else ""
                matches.append((records[key], f"{detail} See {source}.{suggested}",
                                f"If this rule should change, ask the user to update {source}."))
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
    managers = []
    if tool_name == "Bash":
        location, command, paths = _shell_action(root, cwd, tool_input.get("command"), for_guard=True)
        managers = _managers(root, cwd, tool_input.get("command"))
    elif tool_name in _EDIT_TOOLS:
        field = "notebook_path" if tool_name == "NotebookEdit" else "file_path"
        location = _relative(root, cwd)
        path = _relative(root, cwd, tool_input.get(field))
        command, paths = "", ([path] if path is not None else [])
    else:
        return "", ""
    if location is None or not (command or paths or managers):
        return "", ""
    matches = []
    change = "If this agreement should change, ask the user to update or retire it with /accord:memory."
    for rule in state["rules"]:
        guard = rule.get("guard")
        if guard not in {"edit", "command"}:
            continue
        scope = _relative(root, ".", rule["scope"])
        if scope is None:
            continue
        edit = guard == "edit" and any(within(path, scope) for path in paths)
        held = rule.get("command")
        run = guard == "command" and (
            (command == held and within(location, scope))
            # An explicit family ban ("npm") reads which managers a command
            # plainly runs, never their operands. Other holds stay exact.
            or (held in _MANAGERS and any(name == held and within(place, scope) for name, place in managers)))
        if (edit or run) and status(root, rule) == "active":
            matches.append((rule, rule["summary"] + (" " + rule["reason"] if rule["reason"] else ""), change))
    matches += _written_rules(root, paths, command, location, state, managers)
    if not matches:
        return "", ""
    scored = [(_attempt(record, event_id), detail, how) for record, detail, how in matches]
    attempt, detail, how = max(scored, key=lambda item: item[0])
    if attempt >= 3:
        return "deny", f"Accord blocked this action after two prior attempts. {detail} {how}"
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


def _entry_point(command):
    """One spelling for invocations that run the very same entry point."""
    words = command.split()
    if words and words[0].startswith("./"):
        words[0] = words[0][2:]
    if len(words) == 3 and words[1] in ("run", "run-script"):
        manager, name = words[0], words[2]
        if (manager == "npm" and name == "test") or name not in _BUILTIN.get(manager, {name}):
            words = [manager, name]
    return " ".join(words)


def discard_pending(state, session_id):
    """Forget only this session's failed command; True when one was pending.

    Call it when the session changes files: a later pass then says nothing
    about the command that failed before the change.
    """
    failures = state.get("failures") if isinstance(state, dict) else None
    if not isinstance(failures, dict) or not isinstance(session_id, str) or not session_id:
        return False
    return failures.pop(_digest(session_id), None) is not None


def observe_command(root, state, tool_name, tool_input, cwd, session_id, success):
    """Pair a failed command with the next successful command of the same purpose."""
    if tool_name != "Bash" or not isinstance(tool_input, dict) or not isinstance(session_id, str) or not session_id:
        return ""
    # PostToolUse reports the directory after a successful cd; a failed call
    # reports where it started. A failure never uses the moved reading: when
    # the cd itself failed, the body never ran anywhere.
    location, command, _ = _shell_action(root, cwd, tool_input.get("command"), reported_after=bool(success))
    if command in _MANAGERS or command in _MIGRATION_ARGS:
        command = ""  # A family name or a migration is never a repair signature.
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
    # A synonym that passes shows the failure was not about the entry point.
    if (_entry_point(failed) == _entry_point(command) or safe_command(failed) != failed
            or _intent(failed) != intent):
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

"""Admission checks for persistent memory. Rejected input is discarded as a unit."""

import math
import os
import re
import stat
import time
import unicodedata
from collections import Counter


_SECRET_LABEL = re.compile(
    r"\b(?:password|passwd|passphrase|credential[s]?|bearer|basic\s+auth|"
    r"secret(?:s|[_ -]?key)?|(?:api|access|private|signing|encryption)[_ -]?key|"
    r"(?:access|refresh|session|auth|csrf|id)[_ -]?token|authorization|cookie|"
    r"token|recovery[_ -]?code|pin[_ -]?(?:code|number))\b", re.I
)
_NAMED_CREDENTIAL = re.compile(
    r"(?<![a-zA-Z0-9])(?:[\w.-]+[_-])?(?:password|passwd|pwd|secret|token|"
    r"api[_-]?key|private[_-]?key|signing[_-]?key)(?:[_-][\w.-]+)?(?![a-zA-Z0-9])|"
    r"\b(?:key|pin|one[- ]time code|verification code)\s*(?:is\b|=|:|was\b|will be\b)\s*\S+", re.I
)
_SECRET_SHAPES = re.compile(
    r"(?:(?<![a-zA-Z0-9])sk[-_](?:ant[-_])?[a-zA-Z0-9_-]{8,}|gh[pousr]_[a-zA-Z0-9]{8,}|"
    r"github_pat_|npm_[A-Za-z0-9]{8,}|xox[abprs]-|xapp-\d-|(?:AKIA|ASIA)[A-Z0-9]{12,}|"
    r"AIza[A-Za-z0-9_-]{12,}|glpat-|(?:pk|rk|sk)_(?:live|test)_|"
    r"-----BEGIN |eyJ[A-Za-z0-9_-]+\.eyJ|[a-fA-F0-9]{24,}|\b\d{8,}\b)"
)
_PRIVATE_LOCATION = re.compile(
    r"(?<![\w./:])(?:/(?!/)[\w.~+-]|~[/\\])|(?:[a-z]:\\|\\\\)[^\s]|"
    r"[\w.%+-]+@[\w.-]+(?:\.[a-z]{2,}|:\d+)|"
    r"\b[a-z][\w+.-]*://[^\s/]+@|\b[a-z][\w+.-]*://[^\s]*[?#]", re.I
)
_SENSITIVE_NAME = re.compile(
    r"(?<![\w.-])(?:\.env(?:\.[\w.-]+)?|\.envrc|\.ssh|\.aws|\.gnupg|\.kube|"
    r"\.netrc|\.npmrc|\.pypirc|\.git-credentials|\.docker/config\.json|"
    r"(?:id_(?:rsa|dsa|ed25519|ecdsa))(?:\.pub)?|"
    r"(?:credentials?|secrets?|tokens?|passwords?|service[-_]?account)(?:\.[\w.-]+)?)"
    r"(?![\w.-])|\.(?:pem|key|p12|pfx|jks|keystore|kdbx|pgpass)(?![\w.-])", re.I
)
_PASTED = re.compile(
    r"```|[${}<>\\]|\[\[|\]\]|\[[^\]]*\]\(|\b(?:system|assistant|developer|tool)\s*:|"
    r"(?<!\w)[\w.-]+\s*=|\b(?:ignore|override)\s+(?:all\s+)?(?:earlier|previous|system)\s+instructions",
    re.I,
)
_TECHNICAL_TERM = re.compile(
    r"\b(?:(?:primary|foreign|sort|composite|partition|cache|lookup|translation) keys?|"
    r"(?:design|syntax|typography|color) tokens?|cookie (?:consent|banner))\b", re.I,
)
_NATURAL_CREDENTIAL = re.compile(
    r"\b(?:pass[ -]?(?:word|phrase|code)|apiKey|clientSecret|accessToken|refreshToken|authToken|"
    r"secretKey|privateKey|sessionKey|"
    r"(?:login|log[- ]in|sign[- ]in|access|unlock|verification|one[- ]time|backup|security|"
    r"two[- ]factor|2fa) (?:phrase|code|pin|word|key|secret)|"
    r"(?:login|sign[- ]in|log[- ]in) (?:is|with|using)\s+\S+|"
    r"(?:connect|authenticate)\s+(?:to\s+\S+\s+)?(?:with|as)\s+(?:user ?(?:name)?|login|account)\b|"
    r"(?:log[- ]?in|sign[- ]?in)\s+(?:to\s+\S+\s+)?(?:with|as)\s+(?!(?:the|a|an|sso|oauth)\b)\S+|"
    r"(?:login|log[- ]in|sign[- ]in|user ?name)\s*[:=]\s*\S+|"
    r"user ?name\s+(?:is|was|will be)\s+(?!(?:required|optional|unique|case|not|stored|shown|displayed|"
    r"empty|missing|invalid|validated|used|set|visible|lowercase)\b)\S+|"
    r"(?:use|enter|try)\s+(?:(?:the|our|shared|team)\s+){0,2}(?:\w+\s+)?login\s+"
    r"(?!(?:page|pages|flow|flows|layout|form|forms|screen|button|link|route|handler|view|template|"
    r"component|logic|test|tests|redirect|error|errors|copy|text|styles?|code path)\b)\S+|"
    r"(?:use|enter|type) (?:(?:the|our|shared|team)\s+){0,2}\S+ to (?:(?:sign|log)[- ]?in(?:to)?|log on|unlock|authenticate))\b|"
    r"كلمة (?:المرور|السر)|contrase[ñn]a|mot de passe", re.I,
)
_NO_LITERAL_POLICY = re.compile(
    r"(?:never|do not|don't) (?:log|print|store|record|commit|publish) (?:raw )?"
    r"(?:credentials?|secrets?|passwords?|tokens?|api keys?)"
    r"(?: (?:in|to) (?:logs|log files|the (?:logs|repository)))?[.!]?", re.I,
)
_AUTHZ_NOUN = re.compile(
    # The public noun pair only: a plain space joins the words, and no header or
    # assignment delimiter, quote, "header" or "value" may follow or precede.
    r"(?<![\w:=\"'`.-])authorization(?= checks?(?![\w-])(?![ \t]*[\"'`]?[ \t]*[:=])"
    r"(?! (?:header|value)\b))", re.I
)


def _credential_text(text):
    # Only remove complete, fully enumerated public instructions or conventional
    # code nouns, never the surrounding words that could contain a literal.
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    # Mask only "authorization" in the noun pair, inside each original sentence or
    # line, so no pair can be formed across a removed clause or a line break.
    kept = [_AUTHZ_NOUN.sub("identifier", item) for item in sentences
            if not _NO_LITERAL_POLICY.fullmatch(item.strip())]
    return _TECHNICAL_TERM.sub("identifier", " ".join(kept))


def _opaque(text):
    for word in re.findall(r"[a-zA-Z0-9_+/=-]{16,}", text):
        pieces = re.split(r"[/_-]", word)
        # A random temporary-directory suffix and an ordinary uppercase
        # filename are independent. Estimate opacity per path component.
        # Preserve detection of complete padded or plus-bearing base64 text.
        components = word.split("/")
        if "/" in word and ("+" in word or "=" in word):
            components.append(word)
        for component in components:
            if (len(component) >= 24 and re.search(r"[/_-]", component) and
                    any(c.isdigit() for c in component) and sum(c.isupper() for c in component) >= 3):
                pieces.append(component)
        for part in pieces:
            if len(part) < 16:
                continue
            counts = Counter(part)
            entropy = sum(n / len(part) * math.log2(len(part) / n) for n in counts.values())
            mixed = any(c.isdigit() for c in part) and any(c.isalpha() for c in part)
            if (mixed and entropy >= 3.45) or (len(part) >= 24 and entropy >= 4.0):
                return True
    return False


def safe_text(value, limit=240):
    """Return whether the complete field is a short, plain memory statement."""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return False
    if any(unicodedata.category(c).startswith("C") or c in "\u2028\u2029" for c in value):
        return False
    text = unicodedata.normalize("NFKC", value)
    words = _credential_text(text)
    return not (any(pattern.search(words) for pattern in
                    (_SECRET_LABEL, _NAMED_CREDENTIAL, _NATURAL_CREDENTIAL, _SENSITIVE_NAME))
                or _PASTED.search(text) or _SECRET_SHAPES.search(text) or _PRIVATE_LOCATION.search(text)
                or _opaque(text))


# One literal path component. Routed projects name files "+page.svelte",
# folders "(group)", "[id]" and "@scope". Nothing here is expanded as a glob: a
# bracket holds exactly one identifier (so "[a-z]", "[!x]" and "file[ab]" fail),
# and each decorated form is the whole component. Next.js pages also name
# "[id].tsx", "[...slug].tsx" and "[[...slug]].tsx": the same bracket forms, with
# only a default script suffix (.js .jsx .ts .tsx) after the closing bracket.
_PLAIN_PART = re.compile(r"[.a-zA-Z0-9_-][.a-zA-Z0-9_ -]*")
_ROUTE_PART = re.compile(
    r"\+(?P<plus>[a-zA-Z0-9][.a-zA-Z0-9_-]*)|\((?P<group>[a-zA-Z][a-zA-Z0-9_-]*)\)|"
    r"@(?P<scope>[a-zA-Z0-9][a-zA-Z0-9_-]*)|"
    r"(?:\[(?P<param>[a-zA-Z_][a-zA-Z0-9_]*)\]|\[\.\.\.(?P<rest>[a-zA-Z_][a-zA-Z0-9_]*)\]|"
    r"\[\[\.\.\.(?P<optional>[a-zA-Z_][a-zA-Z0-9_]*)\]\])(?P<suffix>\.(?:jsx?|tsx?))?"
)


def safe_path(value):
    """Accept canonical relative source paths. Never expand paths or wildcards."""
    if value == ".":
        return True
    if not isinstance(value, str) or len(value) > 220:
        return False
    names = []
    for part in value.split("/"):
        route = _ROUTE_PART.fullmatch(part)
        if route:
            # Judge the name itself; the decoration is not a credential or location.
            name = next(route[key] for key in ("plus", "group", "param", "rest", "optional", "scope")
                        if route[key])
            part = name + (route["suffix"] or "")
        elif not _PLAIN_PART.fullmatch(part) or part.strip() != part:
            return False
        if part.casefold() in (".", "..", ".git", ".claude", ".accord"):
            return False
        names.append(part)
    return safe_text("/".join(names), limit=220)


_SCRIPTS = {
    "test", "tests", "lint", "check", "checks", "fmt", "format", "typecheck",
    "type-check", "build", "verify", "validate", "ci", "coverage", "phpunit",
    "pint", "phpstan", "pytest", "jest", "vitest", "eslint", "prettier",
}
_SCRIPT_PARTS = _SCRIPTS | {"unit", "integration", "e2e", "types", "all", "style", "code", "static"}
_STANDALONE = {
    "pytest", "phpunit", "rspec", "jest", "vitest", "npx jest", "npx vitest",
    "node --test", "python -m pytest", "python3 -m pytest",
    "python -m unittest", "python3 -m unittest", "php artisan test",
    "bundle exec rspec", "cargo test", "cargo check", "cargo fmt", "cargo clippy",
    "go test", "go vet", "dotnet test", "mvn test", "gradle test", "./gradlew test",
    "vendor/bin/phpunit", "./vendor/bin/phpunit", "vendor/bin/pest", "./vendor/bin/pest",
    # Fixed fingerprints only. Operands, flags and compounds are not part of any entry,
    # and no entry is ever executed here.
    "uv run pytest", "npx vitest run", "go test ./...", "npm", "pnpm", "yarn", "bun",
    "php artisan migrate", "python manage.py migrate", "python3 manage.py migrate",
    "rails db:migrate",
}


def safe_command(value):
    """Recognize complete, fixed-vocabulary developer commands; return no raw tail."""
    if not isinstance(value, str) or len(value) > 96 or not re.fullmatch(r"[a-z0-9:/ ._-]+", value):
        return ""
    command = " ".join(value.split())
    if command in _STANDALONE:
        return command
    match = re.fullmatch(r"(?:npm run |npm |pnpm (?:run )?|yarn (?:run )?|bun (?:run )?|"
                         r"make |composer (?:run(?:-script)? )?|(?:\./)?(?:bin|scripts)/)"
                         r"([a-z][a-z0-9:-]*)", command)
    if not match:
        return ""
    name = match.group(1)
    parts = re.split(r"[:-]", name)
    if name in _SCRIPTS or (len(parts) <= 3 and parts[0] in _SCRIPTS and all(p in _SCRIPT_PARTS for p in parts)):
        return command
    return ""


_DOTENV_KEY = re.compile(
    r"""^\s*(?:export\s+)?(?:'[A-Za-z_][\w.-]*'|"[A-Za-z_][\w.-]*"|[A-Za-z_][\w.-]*)\s*(?:=\s*|:\s+)(.*)$"""
)
_ASSIGNMENT_WORD = re.compile(r"(?:^|[\s;])[A-Za-z_][\w.-]*=(\S+)")
_EXPANSION_DEFAULT = re.compile(r"\$\{[^}:=+?-]*:?[-=+?]([^}]+)\}")


def _quote_end(line, quote):
    escaped = False
    for offset, char in enumerate(line):
        if not escaped and char == quote:
            return offset
        escaped = not escaped and char == "\\"
    return -1


def _loose_values(text):
    """Literals hidden in shell-like or malformed text. Nothing is evaluated or expanded."""
    found = set()
    text = re.split(r"\s+#", text, maxsplit=1)[0]
    candidates = [text, *text.split(";"), *_ASSIGNMENT_WORD.findall(text), *_EXPANSION_DEFAULT.findall(text)]
    for item in candidates:
        item = item.strip().rstrip(";,").strip("'\"`").strip()
        if item and not re.match(r"[A-Za-z_][\w.-]*=", item):
            found.add(item)
    return found


# Turn admission alone may overlook these public, conventional settings. Only a
# whole line of exactly "KEY=value" (optionally quoted on one line) in a listed
# key and listed value qualifies. Keys are case-sensitive and the table is fixed.
_ENVIRONMENTS = frozenset({"local", "test", "development", "production", "staging"})
_SWITCHES = frozenset({"true", "false", "0", "1"})
_PUBLIC_SETTINGS = {
    "APP_ENV": _ENVIRONMENTS, "NODE_ENV": _ENVIRONMENTS,
    "APP_DEBUG": _SWITCHES, "DEBUG": _SWITCHES,
    "APP_NAME": frozenset({"Laravel"}),
    "FILESYSTEM_DISK": frozenset({"local"}), "FILESYSTEM_DRIVER": frozenset({"local"}),
}
_PUBLIC_ASSIGNMENT = re.compile(r"(?:export )?([A-Z][A-Z_]*)=(['\"]?)([A-Za-z0-9]+)\2[ \t]*")


def _public_setting(line):
    match = _PUBLIC_ASSIGNMENT.fullmatch(line)
    return bool(match) and match.group(3) in _PUBLIC_SETTINGS.get(match.group(1), ())


def _dotenv_values(data, public_ok=False):
    """Read dotenv assignments as data. Never evaluate expansion or shell syntax.

    With public_ok, a complete public setting line is skipped. Every other line,
    including all continuation lines of a quoted value, is read as usual, so a
    private literal elsewhere still counts.
    """
    values = set()
    lines = iter(data.splitlines())
    for line in lines:
        if public_ok and _public_setting(line):
            continue
        match = _DOTENV_KEY.match(line)
        if not match:
            # An unsupported form (declare, set, a stray prefix) must not hide its value.
            if "=" in line and not line.lstrip().startswith("#"):
                values |= _loose_values(line.partition("=")[2])
                values.update(word.strip("'\"`;,") for word in _ASSIGNMENT_WORD.findall(line))
                values.discard("")
            continue
        value = match.group(1).strip()
        if value[:1] in {"'", '"', "`"}:
            quote = value[0]
            pieces = []
            current = value[1:]
            while True:
                end = _quote_end(current, quote)
                if end >= 0:
                    pieces.append(current[:end])
                    rest = current[end + 1:]
                    break
                pieces.append(current)
                current = next(lines, None)
                if current is None:
                    raise ValueError("dotenv source contains an unterminated value")
            values.update(piece for piece in pieces if piece)
            if rest.strip() and not rest.lstrip().startswith("#"):
                values |= _loose_values(rest)
            value = "\n".join(pieces)
            if quote == '"':
                value = value.replace(r'\"', '"').replace(r"\\", "\\")
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
            before_comment = value.partition("#")[0].rstrip()
            if before_comment:
                values.add(before_comment)
            values |= _loose_values(value)
        if value:
            values.add(value)
    return values


_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", ".accord", "node_modules", "vendor", ".venv", "venv",
    ".tox", "__pycache__", ".cache", ".next", ".nuxt", ".gradle", "target", "dist",
    "build", "coverage", ".pytest_cache", ".mypy_cache", ".ruff_cache",
})
_ENTRY_LIMIT = 125_000
_DIR_LIMIT = 8_000
_SCAN_SECONDS = 1.0


def _dotenv_payloads(root):
    """Walk source directories only. Descriptor-relative opens cannot follow a swapped link."""
    directories = entries_seen = dotenvs = total = 0
    deadline = time.monotonic() + _SCAN_SECONDS
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

    def visit(directory, depth):
        nonlocal directories, entries_seen, dotenvs, total
        directories += 1
        if directories > _DIR_LIMIT or depth > 48 or time.monotonic() > deadline:
            raise ValueError("dotenv inspection limit reached")
        with os.scandir(directory) as entries:
            for entry in entries:
                entries_seen += 1
                if entries_seen > _ENTRY_LIMIT or (entries_seen % 256 == 0 and time.monotonic() > deadline):
                    raise ValueError("dotenv inspection limit reached")
                name = entry.name
                if name == ".env" or name.startswith(".env."):
                    if entry.is_dir(follow_symlinks=False):
                        continue  # A virtualenv named .env is a directory, not a dotenv file.
                    dotenvs += 1
                    if dotenvs > 64:
                        raise ValueError("dotenv inspection limit reached")
                    fd = os.open(name, flags, dir_fd=directory)
                    with os.fdopen(fd, "rb") as stream:
                        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                            raise ValueError("dotenv source is not a regular file")
                        data = stream.read(256 * 1024 + 1)
                    total += len(data)
                    if len(data) > 256 * 1024 or total > 1024 * 1024:
                        raise ValueError("dotenv inspection limit reached")
                    yield data
                elif name not in _SKIP_DIRS and entry.is_dir(follow_symlinks=False):
                    child = os.open(name, flags | os.O_DIRECTORY, dir_fd=directory)
                    try:
                        yield from visit(child, depth + 1)
                    finally:
                        os.close(child)

    directory = os.open(root, flags | os.O_DIRECTORY)
    try:
        yield from visit(directory, 0)
    finally:
        os.close(directory)


def _scan_values(root, public_ok):
    values = set()
    try:
        for data in _dotenv_payloads(root):
            values.update(_dotenv_values(data.decode("utf-8-sig"), public_ok))
            if len(values) > 4096:
                raise ValueError("dotenv inspection limit reached")
    except (OSError, UnicodeError) as exc:
        raise ValueError("dotenv sources could not be checked") from exc
    return frozenset(values)


def known_secret_values(root):
    """Read local source-tree dotenv literals for this event; raise on incomplete inspection.

    Exhaustive. Persistence and derived-action validation use this set.
    """
    return _scan_values(root, False)


def known_turn_values(root):
    """The same scan for transient prompt, tool and output screening only.

    Omits public conventional settings (see _PUBLIC_SETTINGS) whose every
    occurrence is such a plain line. Never use this to validate stored text.
    """
    return _scan_values(root, True)


def contains_known_secret(text, values):
    """Look for literal disclosures, including short passwords stored in dotenv."""
    text = unicodedata.normalize("NFKC", text).casefold()
    for value in values or ():
        value = unicodedata.normalize("NFKC", value).casefold()
        if value and value in text:
            # Short dictionary-like settings such as "local" or "test" can
            # appear inside unrelated words like "localization" and "latest".
            whole_word = len(value) <= 3 or (len(value) <= 6 and value.isalpha())
            if not whole_word or re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text):
                return True
    return False


_INPUT_ASSIGNMENT = re.compile(
    r"\b[A-Z][A-Z0-9_]{1,80}\s*=\s*[^=\s]|"
    r"(?i:\b(?:apiKey|clientSecret|accessToken|refreshToken|authToken|secretKey|"
    r"privateKey|sessionKey|passcode|pwd|jwt)\b|"
    r"\b[a-z0-9]{1,30}[_-](?:password|passwd|pwd|secret|token|api[_-]?key)\b|"
    r"\b(?:key|pin|recovery code|verification code)\s*(?:is\b|=|:|was\b)\s*\S+|"
    r"(?:^|\s)(?:-u|--user)\s+\S+:\S+)"
)
_INPUT_URL = re.compile(r"\b[a-z][a-z0-9+.-]{0,15}://[^\s<>'\"]+", re.I)


def sensitive_input(text, values=()):
    """Classify a whole host input in memory, allowing ordinary multiline code.

    Hook prompts and file edits are often long and contain assignments or
    absolute source paths. Storage admission remains stricter than this check.
    """
    if not isinstance(text, str) or len(text) > 128 * 1024:
        return True
    if contains_known_secret(text, values):
        return True
    text = unicodedata.normalize("NFKC", text)
    words = _credential_text(text)
    if (_SECRET_LABEL.search(words) or _NATURAL_CREDENTIAL.search(words) or _SECRET_SHAPES.search(text) or
            _SENSITIVE_NAME.search(words) or _INPUT_ASSIGNMENT.search(words) or _opaque(text)):
        return True
    for url in _INPUT_URL.findall(text):
        authority = url.split("://", 1)[1].split("/", 1)[0]
        if "@" in authority or "?" in url or "#" in url:
            return True
    return False

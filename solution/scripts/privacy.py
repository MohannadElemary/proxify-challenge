"""Admission checks for persistent memory. Rejected input is discarded as a unit."""

import math
import os
import re
import stat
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
    return not (any(pattern.search(text) for pattern in
                    (_PASTED, _SECRET_LABEL, _NAMED_CREDENTIAL, _SECRET_SHAPES, _PRIVATE_LOCATION, _SENSITIVE_NAME))
                or _opaque(text))


def safe_path(value):
    """Accept canonical relative source paths. Never expand paths or wildcards."""
    if value == ".":
        return True
    if not safe_text(value, limit=220):
        return False
    for part in value.split("/"):
        if (part in (".", "..", ".git", ".claude") or
                not re.fullmatch(r"[.a-zA-Z0-9_-][.a-zA-Z0-9_ -]*", part) or
                part.strip() != part):
            return False
    return True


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


_DOTENV_KEY = re.compile(r"^\s*(?:export\s+)?[A-Za-z_][\w.:-]*\s*=\s*(.*)$")


def _quote_end(line, quote):
    escaped = False
    for offset, char in enumerate(line):
        if not escaped and char == quote:
            return offset
        escaped = not escaped and char == "\\"
    return -1


def _dotenv_values(data):
    """Read dotenv assignments as data. Never evaluate expansion or shell syntax."""
    values = set()
    lines = iter(data.splitlines())
    for line in lines:
        match = _DOTENV_KEY.match(line)
        if not match:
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
                    break
                pieces.append(current)
                current = next(lines, None)
                if current is None:
                    raise ValueError("dotenv source contains an unterminated value")
            values.update(piece for piece in pieces if piece)
            value = "\n".join(pieces)
            if quote == '"':
                value = value.replace(r'\"', '"').replace(r"\\", "\\")
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
            before_comment = value.partition("#")[0].rstrip()
            if before_comment:
                values.add(before_comment)
        if value:
            values.add(value)
    return values


def known_secret_values(root):
    """Read bounded project-level dotenv literals into memory for this event only.

    A ValueError means input could not be checked and captures must be skipped.
    Open without following links and verify the opened object before reading it.
    """
    values = set()
    total = 0
    try:
        with os.scandir(root) as entries:
            names = []
            for entry in entries:
                if entry.name == ".env" or entry.name.startswith(".env."):
                    names.append(entry.name)
                    if len(names) > 32:
                        raise ValueError("dotenv inspection limit reached")
        for name in names:
            fd = os.open(os.path.join(root, name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError("dotenv source is not a regular file")
                data = stream.read(256 * 1024 + 1)
            total += len(data)
            if len(data) > 256 * 1024 or total > 1024 * 1024:
                raise ValueError("dotenv inspection limit reached")
            values.update(_dotenv_values(data.decode("utf-8-sig")))
    except (OSError, UnicodeError) as exc:
        raise ValueError("dotenv sources could not be checked") from exc
    return frozenset(values)


def contains_known_secret(text, values):
    """Look for literal disclosures, including short passwords stored in dotenv."""
    for value in values:
        if value in text:
            if len(value) > 3 or re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text):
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
    if (_SECRET_LABEL.search(text) or _SECRET_SHAPES.search(text) or
            _SENSITIVE_NAME.search(text) or _INPUT_ASSIGNMENT.search(text) or _opaque(text)):
        return True
    for url in _INPUT_URL.findall(text):
        authority = url.split("://", 1)[1].split("/", 1)[0]
        if "@" in authority or "?" in url or "#" in url:
            return True
    return False

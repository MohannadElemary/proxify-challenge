"""Locate checkout-local storage and verify rule expiry against local evidence."""

import os
import re
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

from privacy import safe_path, safe_text


def _git(cwd, *args):
    # Hooks can inherit Git variables from a parent Git operation. Resolve the
    # checkout named by cwd, and keep partial clones from fetching objects.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "--literal-pathspecs", "-c", "core.hooksPath=/dev/null",
             "-c", "core.fsmonitor=", "-C", str(cwd), *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return os.fsdecode(result.stdout).rstrip("\n") if result.returncode == 0 else None


def project_root(cwd):
    """Prefer this worktree, then the nearest non-Git project with a ledger."""
    path = Path(cwd).resolve()
    if path.is_file():
        path = path.parent
    top = _git(path, "rev-parse", "--show-toplevel")
    if top:
        return Path(top).resolve()
    nearest_marker = None
    for parent in (path, *path.parents):
        marker = parent / ".accord"
        if marker.is_dir() and not marker.is_symlink():
            # An interrupted first write can leave only a lock. Such markers
            # should not hide a real ledger in an enclosing non-Git project.
            # A malformed ledger is still a boundary for its own project.
            if os.path.lexists(marker / "memory.json"):
                return parent
            if nearest_marker is None:
                nearest_marker = parent
    return nearest_marker or path


def storage_dir(root):
    """Return a dedicated directory specific to this checkout without creating it."""
    root = Path(root).resolve()
    git_dir = _git(root, "rev-parse", "--absolute-git-dir")
    directory = Path(git_dir) / "accord" if git_dir else root / ".accord"
    if directory.is_symlink():
        raise ValueError("Memory directory must not be a symbolic link.")
    return directory


def _project_path(root, value):
    if not isinstance(value, str) or not safe_path(value):
        raise ValueError("Expected a safe project-relative path.")
    root = Path(root).resolve()
    path = root / value
    try:
        destination = path.resolve().relative_to(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("Path has no safe destination in this project.") from exc
    if not safe_path(destination.as_posix()):
        raise ValueError("Path resolves to a reserved project location.")
    return path


def _path_type(path):
    if path.is_file():
        return "file"
    if path.is_dir():
        return "directory"
    return ""


def _tracked(root, value):
    return _git(root, "ls-files", "--error-unmatch", "--", value) is not None


def capture_anchor(root, relpath):
    """Remember existence/type/tracking only. Do not read the file's contents."""
    if not relpath:
        return {}
    path = _project_path(root, relpath)
    kind = _path_type(path)
    anchor = {"path": relpath, "existed": bool(kind), "type": kind}
    if kind == "file" and _tracked(root, relpath):
        anchor["tracked"] = True
    return anchor


def anchor_stale(root, anchor):
    """A missing original anchor suspends a rule. Restoring it reactivates it."""
    if not anchor:
        return False
    try:
        path = _project_path(root, anchor["path"])
        if not anchor.get("existed"):
            return False
        kind = _path_type(path)
        if not kind or (anchor.get("type") and anchor["type"] != kind):
            return True
        return bool(anchor.get("tracked") and not _tracked(root, anchor["path"]))
    except (KeyError, TypeError, OSError, ValueError):
        return True


def _branch_name(value):
    # Accept only short branch names. Refs supplied to Git below are always
    # fully qualified; neither a flag nor an arbitrary revision can be used.
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]{0,119}", value):
        return False
    if value == "HEAD" or value.endswith(("/", ".")) or ".." in value or value.startswith("refs/"):
        return False
    return safe_text(value) and all(
        part and not part.startswith(".") and not part.endswith(".lock")
        for part in value.split("/")
    )


def _valid_oid(value):
    return isinstance(value, str) and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value) is not None


def _ref_tip(root, branch, prefix):
    if not _branch_name(branch):
        return None
    tip = _git(root, "rev-parse", "--verify", "--quiet", prefix + branch + "^{commit}")
    return tip if _valid_oid(tip) else None


def _tip(root, branch):
    return _ref_tip(root, branch, "refs/heads/") or _ref_tip(root, branch, "refs/remotes/origin/")


def _observe_feature(root, condition, target_tip=None):
    """Record the last verifiable feature tip while its ref is available."""
    branch = condition["value"]
    current = _ref_tip(root, branch, "refs/heads/")
    if current:
        condition["local_feature"] = True
    elif not condition.get("local_feature"):
        current = _ref_tip(root, branch, "refs/remotes/origin/")
    # A deleted local branch can leave an old origin-tracking ref behind.
    # Keep the locally observed tip as the evidence in that case.
    previous = condition.get("tip")
    if (target_tip and current and _valid_oid(previous) and current != previous
            and _ancestor(root, current, target_tip) and not _ancestor(root, previous, current)):
        # A renamed/reset feature's old name can be reused at an unrelated
        # commit already on base. It is no evidence the original work landed.
        return previous
    if current:
        condition["tip"] = current
    return condition.get("tip")


def _target_branch(root, feature):
    ref = _git(root, "symbolic-ref", "--quiet", "HEAD") or ""
    current = ref.removeprefix("refs/heads/")
    if _branch_name(current) and current != feature:
        return current
    remote_head = _git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD") or ""
    remote_default = remote_head.removeprefix("refs/remotes/origin/")
    for candidate in (remote_default, "main", "master", "trunk", "develop"):
        if candidate != feature and _tip(root, candidate):
            return candidate
    return None


def _utc_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Expected a UTC date formatted YYYY-MM-DD.")
    return date.fromisoformat(value)


def make_condition(root, kind, value):
    """Build a typed condition. Empty kind represents an open-ended decision."""
    if not kind:
        return {}
    condition = {"kind": kind, "value": value}
    if kind in ("file_exists", "file_missing"):
        _project_path(root, value)
    elif kind == "date":
        _utc_date(value)
    elif kind == "milestone":
        if not safe_text(value, 100) or not any(character.isalpha() for character in value):
            raise ValueError("Expected a short, plain milestone name.")
    elif kind == "branch_merged":
        if not _branch_name(value):
            raise ValueError("Expected a local branch name.")
        target = _target_branch(root, value)
        if target:
            condition["target"] = target
        _observe_feature(root, condition)
        base_tip = _tip(root, target)
        if base_tip:
            condition["base_tip"] = base_tip
    else:
        raise ValueError("Unknown expiry condition.")
    return condition


def _ancestor(root, commit, target):
    return _git(root, "merge-base", "--is-ancestor", commit, target) is not None


def condition_met(root, condition):
    """Check local evidence, retaining observed commit IDs in a Git condition."""
    if not isinstance(condition, dict) or not condition:
        return False
    kind, value = condition.get("kind"), condition.get("value")
    try:
        if kind in ("file_exists", "file_missing"):
            path = _project_path(root, value)
            # Only a definite missing path should retire a rule.
            try:
                path.stat()
            except (FileNotFoundError, NotADirectoryError):
                return kind == "file_missing"
            return kind == "file_exists"
        if kind == "date":
            return datetime.now(timezone.utc).date() >= _utc_date(value)
        if kind == "milestone":
            # Only an explicit human report can confirm a non-observable event.
            return False
        if kind == "branch_merged":
            target = condition.get("target")
            if not _branch_name(value) or not _branch_name(target) or value == target:
                return False
            target_tip = _tip(root, target)
            tip = _observe_feature(root, condition, target_tip)
            if not target_tip or not _valid_oid(tip):
                return False
            # A newly cut feature already points into base history. It needs
            # at least one new commit integrated after the decision was made.
            initial_base = condition.setdefault("base_tip", target_tip)
            if not _valid_oid(initial_base) or _ancestor(root, tip, initial_base):
                return False
            return _ancestor(root, tip, target_tip)
    except (OSError, ValueError):
        return False
    return False

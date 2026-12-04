"""Locate checkout-local storage and verify rule expiry against local evidence."""

import os
import re
import subprocess
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timezone
from itertools import islice
from pathlib import Path

from privacy import safe_path, safe_text


def _git(cwd, *args, input_data=None, no_match=None):
    # Hooks can inherit Git variables from a parent Git operation. Resolve the
    # checkout named by cwd, and keep partial clones from fetching objects.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "--literal-pathspecs", "-c", "core.hooksPath=/dev/null",
             "-c", "core.fsmonitor=", "-C", str(cwd), *args],
            input=input_data, stdin=subprocess.DEVNULL if input_data is None else None,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, timeout=2, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0:
        return os.fsdecode(result.stdout).rstrip("\n")
    return no_match if result.returncode == 1 else None


# Two for-each-ref calls classify every known branch tip against one target.
# Below this many rules sharing a target, plain per-commit checks are as cheap.
_BATCH_MIN_RULES = 3


class _GitEvidence:
    """Batch the tracked paths and branch refs that one ledger transaction needs.

    Built when a transaction takes the ledger lock and discarded when it ends.
    Nothing is kept between requests, so every event observes the current
    index, refs and objects. Anything not announced up front (for example the
    branch of a rule being created now) is simply asked of Git directly.
    """

    def __init__(self, root, rules):
        self.root = Path(root)
        self.paths = set()
        branches = set()
        self.targets = Counter()  # target branch name -> rules naming it
        self.demand = Counter()  # base commit -> rules likely to ask about it
        self.tracked = None
        self.tips = None
        self.tip_oids = frozenset()
        self.ancestry = {}  # (commit, target) -> True/False, only from positive Git evidence
        self.classified = set()  # (target, merged) pairs already listed by for-each-ref
        for rule in rules:
            if rule.get("retired_at"):
                continue
            anchor = rule.get("anchor", {})
            if anchor.get("tracked") and isinstance(anchor.get("path"), str):
                self.paths.add(anchor["path"])
            condition = rule.get("until", {})
            if condition.get("kind") == "branch_merged":
                for branch in (condition.get("value"), condition.get("target")):
                    if isinstance(branch, str):
                        branches.add(branch)
                if isinstance(condition.get("target"), str):
                    self.targets[condition["target"]] += 1
                if _valid_oid(condition.get("base_tip")):
                    self.demand[condition["base_tip"]] += 1
        self.refs = {prefix + branch for branch in branches if _branch_name(branch)
                     for prefix in ("refs/heads/", "refs/remotes/origin/")}

    def covers(self, root):
        return self.root == Path(root)

    def is_tracked(self, path):
        if self.tracked is None:
            paths = sorted(path for path in self.paths if safe_path(path))
            listing = _git(self.root, "ls-files", "-z", "--", *paths) if paths else ""
            # A failed listing is cached too: it reads as "not tracked", exactly
            # like a failed single-path check, without repeating a slow failure.
            self.tracked = set((listing or "").split("\0"))
        return path in self.tracked

    def tip(self, ref):
        if self.tips is None:
            names = sorted(self.refs)
            queries = "".join(name + "^{commit}\n" for name in names).encode()
            result = _git(self.root, "cat-file", "--batch-check=%(objectname)", input_data=queries)
            # Missing refs print "<name> missing", which is not an object ID.
            self.tips = {name: oid for name, oid in zip(names, (result or "").splitlines()) if _valid_oid(oid)}
            self.tip_oids = frozenset(self.tips.values())
            for branch, count in self.targets.items():
                target = self.tips.get("refs/heads/" + branch) or self.tips.get("refs/remotes/origin/" + branch)
                if target:
                    self.demand[target] += count
        return self.tips.get(ref)

    def is_ancestor(self, commit, target):
        """True/False only when Git proved it; None when the objects cannot answer."""
        pair = (commit, target)
        if (pair not in self.ancestry and self.demand[target] >= _BATCH_MIN_RULES
                and commit in self.tip_oids and _valid_oid(target)):
            self._classify(pair)
        if pair not in self.ancestry:
            self.ancestry[pair] = _check_ancestor(self.root, commit, target)
        return self.ancestry[pair]

    def _classify(self, pair):
        commit, target = pair
        # Each listing names object IDs Git itself reported for that side, so a
        # ref that moves between commands cannot turn silence into an answer.
        for merged, option in ((False, "--no-merged="), (True, "--merged=")):
            if (target, merged) not in self.classified:
                result = _git(self.root, "for-each-ref", option + target, "--format=%(objectname)",
                              *sorted(self.tips))
                for oid in (result or "").splitlines():
                    if _valid_oid(oid):
                        self.ancestry[(oid, target)] = merged
                self.classified.add((target, merged))
            if pair in self.ancestry:
                return


_CURRENT_EVIDENCE = ContextVar("accord_git_evidence", default=None)


@contextmanager
def git_evidence(root, rules):
    """Dispose of every Git observation before the next event or MCP request."""
    token = _CURRENT_EVIDENCE.set(_GitEvidence(root, rules))
    try:
        yield
    finally:
        _CURRENT_EVIDENCE.reset(token)


class StorageDisabled(ValueError):
    """Project storage is refused here. The message is fixed and names no path."""

    def __init__(self):
        super().__init__("Accord storage is disabled for this directory.")


def _homes():
    """Resolved home directories to protect: the HOME variable and the account's own."""
    candidates = [os.environ.get("HOME")]
    try:
        import pwd
        candidates.append(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, OSError):
        pass
    homes = set()
    for value in candidates:
        if isinstance(value, str) and os.path.isabs(value):
            try:
                homes.add(Path(value).resolve())
            except (OSError, RuntimeError):
                pass
    return homes


def _too_broad(path):
    """True for the filesystem root, a home directory, or any ancestor of a home."""
    path = Path(path)
    return path == Path(path.anchor) or any(path == home or path in home.parents for home in _homes())


def _usable_hint(path):
    """The exported project directory when it is a trustworthy boundary enclosing path."""
    value = os.environ.get("CLAUDE_PROJECT_DIR")
    if not isinstance(value, str) or not value or "\0" in value or not os.path.isabs(value):
        return None
    try:
        hint = Path(value).resolve(strict=True)
        if not hint.is_dir() or _too_broad(hint):
            return None
    except (OSError, RuntimeError):
        return None
    return hint if path == hint or hint in path.parents else None


def _populated(directory):
    marker = directory / ".accord"
    return marker.is_dir() and not marker.is_symlink() and os.path.lexists(marker / "memory.json")


def project_root(cwd):
    """Prefer this worktree, then a trusted launch directory, then the nearest non-Git ledger.

    Raises StorageDisabled for the filesystem root, a home directory or an
    ancestor of one, before any marker there is looked at.
    """
    path = Path(cwd).resolve()
    if _too_broad(path):
        raise StorageDisabled()
    if path.is_file():
        path = path.parent
        if _too_broad(path):
            raise StorageDisabled()
    top = _git(path, "rev-parse", "--show-toplevel")
    if top:
        top = Path(top).resolve()
        if _too_broad(top):
            raise StorageDisabled()
        return top
    hint = _usable_hint(path)
    if hint:
        # Inside the trusted project: a populated nested project is its own
        # boundary, otherwise the whole launch directory shares one ledger.
        for parent in (path, *path.parents):
            if _populated(parent):
                return parent
            if parent == hint:
                break
        return hint
    nearest_marker = None
    for parent in (path, *path.parents):
        if _too_broad(parent):
            break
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
    if root.is_file():
        root = root.parent
    if _too_broad(root):
        raise StorageDisabled()
    git_dir = _git(root, "rev-parse", "--absolute-git-dir")
    if git_dir:
        git_dir = Path(git_dir)
        # A checkout whose Git directory is a home's own would be a global ledger.
        if _too_broad(git_dir) or (git_dir.name == ".git" and _too_broad(git_dir.parent.resolve())):
            raise StorageDisabled()
        directory = git_dir / "accord"
    else:
        directory = root / ".accord"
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
    evidence = _CURRENT_EVIDENCE.get()
    if evidence and evidence.covers(root) and value in evidence.paths:
        return evidence.is_tracked(value)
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


# Fixed caps for missing_historical_files: references read from the caller, and
# commits searched (HEAD plus eleven earlier first-parent commits).
_HISTORY_REFERENCES = 24
_HISTORY_COMMITS = 12


def _absent_candidates(root, paths):
    """Safe, canonical, physically absent references, without any Git call."""
    if paths is None or isinstance(paths, (str, bytes, bytearray)):
        return []
    found = []
    for value in islice(paths, _HISTORY_REFERENCES):
        if not isinstance(value, str) or value == "." or value in found or not safe_path(value):
            continue
        try:
            path = _project_path(root, value)
            # A symlinked parent would make Git's path and this entry differ.
            if path.resolve().relative_to(root).as_posix() != value:
                continue
            os.lstat(path)
        except FileNotFoundError:
            found.append(value)
        except (OSError, RuntimeError, ValueError):
            pass  # Uncertain: no claim. An existing entry (even dangling) never qualifies.
    return found


def _staged_files(listing, candidates):
    """Candidates whose only index entry is a plain file or symlink (stage 0).

    Parses "<mode> <oid> <stage>\\t<path>" records. Gitlinks, trees, unmerged
    stages, other paths and anything unparseable make no claim.
    """
    stages = {}
    for record in (listing or "").split("\0"):
        match = re.fullmatch(r"([0-7]{6}) [0-9a-f]{40,64} ([0-3])\t(.+)", record)
        if match:
            stages.setdefault(match.group(3), []).append((match.group(1), match.group(2)))
    return {value for value in candidates if value in stages
            and all(mode in ("100644", "100755", "120000") and stage == "0" for mode, stage in stages[value])}


def missing_historical_files(root, paths):
    """Return the given paths that are absent now but were tracked files in recent history.

    Only the first 24 references are read. Git is asked with a constant number
    of calls: the checkout's top level, one first-parent walk of at most 12
    commits (HEAD and 11 earlier), and one batched object-type lookup of
    "<commit>:<path>". Only a blob at that exact commit and path counts, so
    directories, never-tracked future files and older deletions give no claim.
    Before the first commit, the index is the evidence. File contents are never
    read, and any failure or malformed input yields an empty set.
    """
    try:
        root = Path(root).resolve()
        if _too_broad(root) or not root.is_dir():
            return set()
        candidates = _absent_candidates(root, paths)
        if not candidates:
            return set()
        top = _git(root, "rev-parse", "--show-toplevel")
        if not top or Path(top).resolve() != root:
            return set()
        listing = _git(root, "rev-list", "--first-parent", "--max-count=%d" % _HISTORY_COMMITS, "HEAD")
        commits = [oid for oid in (listing or "").split() if _valid_oid(oid)][:_HISTORY_COMMITS]
        if not commits:
            # No history yet: a file staged before the first commit is still tracked.
            return _staged_files(_git(root, "ls-files", "--stage", "-z", "--cached", "--", *candidates),
                                 candidates)
        queries = [oid + ":" + value for oid in commits for value in candidates]
        answer = _git(root, "cat-file", "--batch-check=%(objecttype)",
                      input_data=os.fsencode("".join(query + "\n" for query in queries)))
        lines = (answer or "").split("\n")
        if len(lines) != len(queries):
            return set()
        return {query.split(":", 1)[1] for query, line in zip(queries, lines) if line == "blob"}
    except Exception:
        return set()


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
    ref = prefix + branch
    evidence = _CURRENT_EVIDENCE.get()
    if evidence and evidence.covers(root) and ref in evidence.refs:
        return evidence.tip(ref)
    tip = _git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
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
            and _ancestor(root, current, target_tip) and _ancestor(root, previous, current) is not True):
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


def _check_ancestor(root, commit, target):
    # Git distinguishes "not an ancestor" (1) from unavailable objects or a failed
    # check (anything else). Only the former may count as negative evidence.
    if not (_valid_oid(commit) and _valid_oid(target)):
        return None
    result = _git(root, "merge-base", "--is-ancestor", commit, target, no_match=False)
    return None if result is None else result is not False


def _ancestor(root, commit, target):
    evidence = _CURRENT_EVIDENCE.get()
    if evidence and evidence.covers(root):
        return evidence.is_ancestor(commit, target)
    return _check_ancestor(root, commit, target)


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
            if not _valid_oid(initial_base) or initial_base == target_tip:
                return False
            return bool(_ancestor(root, tip, target_tip) and _ancestor(root, tip, initial_base) is False)
    except (OSError, ValueError):
        return False
    return False

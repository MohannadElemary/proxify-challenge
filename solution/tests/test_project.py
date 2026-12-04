import json
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import project
from project import (
    anchor_stale, capture_anchor, condition_met, git_evidence, make_condition, project_root, storage_dir,
)


class HistoricalFilesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "project"
        self.root.mkdir()

    def git(self, *args, root=None):
        return subprocess.run(
            ["git", "-C", str(root or self.root), "-c", "user.name=Demo", "-c",
             "user.email=demo@example.invalid", "-c", "commit.gpgsign=false", *args],
            stdin=subprocess.DEVNULL, capture_output=True, check=True, text=True,
        ).stdout.strip()

    def repo(self, files=("app.py",), root=None):
        root = root or self.root
        self.git("init", "-q", "-b", "main", root=root)
        for name in files:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x\n")
        self.git("add", "-A", root=root)
        self.git("commit", "-qm", "initial", root=root)

    def commit(self, message="step"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def missing(self, *paths):
        return project.missing_historical_files(self.root, list(paths))

    def count_processes(self, call):
        real, calls = subprocess.run, []

        def spy(*args, **kwargs):
            calls.append(args[0])
            return real(*args, **kwargs)
        with patch.object(project.subprocess, "run", side_effect=spy):
            result = call()
        return result, calls

    def test_fixed_caps(self):
        self.assertEqual((project._HISTORY_REFERENCES, project._HISTORY_COMMITS), (24, 12))

    def test_removed_file_tracked_in_head_is_claimed_and_restore_clears_it(self):
        self.repo(["old.py", "keep.py"])
        (self.root / "old.py").unlink()
        self.assertEqual(self.missing("old.py", "keep.py"), {"old.py"})
        (self.root / "old.py").write_text("x\n")
        self.assertEqual(self.missing("old.py", "keep.py"), set())

    def test_staged_deletion_and_staged_or_committed_rename(self):
        self.repo(["gone.py", "was.py", "moved.py"])
        self.git("rm", "-q", "gone.py")
        self.git("mv", "was.py", "now.py")
        self.assertEqual(self.missing("gone.py", "was.py", "now.py"), {"gone.py", "was.py"})
        self.commit()
        self.git("mv", "moved.py", "elsewhere.py")
        self.commit()
        self.assertEqual(self.missing("gone.py", "was.py", "moved.py", "elsewhere.py"),
                         {"gone.py", "was.py", "moved.py"})

    def test_future_files_directories_and_existing_paths_are_never_claimed(self):
        self.repo(["src/old/a.py", "src/live.py"])
        (self.root / "docs").mkdir()
        (self.root / "link").symlink_to("src/live.py")
        (self.root / "dangling").symlink_to("nowhere")
        (self.root / "src/old/a.py").unlink()
        (self.root / "src/old").rmdir()
        self.assertEqual(self.missing("src/old", "src", "docs", "src/live.py", "link", "dangling",
                                      "future.py", "src/future/new.py", "src/old/b.py"), set())
        self.assertEqual(self.missing("src/old/a.py"), {"src/old/a.py"})

    def test_unsafe_private_and_malformed_references_make_no_claim(self):
        self.repo(["old.py"])
        (self.root / "old.py").unlink()
        outside = self.base / "outside"
        outside.mkdir()
        (self.root / "escape").symlink_to(outside)
        bad = ["../old.py", "/old.py", "old.py/", "./old.py", "a//b", ".git/config", ".accord/memory.json",
               ".claude/x", "escape/old.py", "~/old.py", "old.py\n", " old.py", "*.py", ".", "", None, 7, b"old.py"]
        self.assertEqual(project.missing_historical_files(self.root, bad), set())
        for odd in (None, 5, "old.py", b"old.py", object(), [[]]):
            self.assertEqual(project.missing_historical_files(self.root, odd), set())
        self.assertEqual(project.missing_historical_files(None, ["old.py"]), set())

    def test_path_through_symlinked_parent_is_not_claimed(self):
        self.repo(["real/old.py"])
        (self.root / "real/old.py").unlink()
        (self.root / "alias").symlink_to("real")
        self.assertEqual(self.missing("alias/old.py"), set())
        self.assertEqual(self.missing("real/old.py"), {"real/old.py"})

    def test_uncertain_filesystem_errors_make_no_claim(self):
        self.repo(["old.py", "dir/inner.py"])
        (self.root / "old.py").unlink()
        with patch.object(project.os, "lstat", side_effect=PermissionError):
            result, calls = self.count_processes(lambda: self.missing("old.py"))
        self.assertEqual((result, calls), (set(), []))
        # A file now standing where a directory was is not a clean absence.
        (self.root / "dir/inner.py").unlink()
        (self.root / "dir").rmdir()
        (self.root / "dir").write_text("x\n")
        self.assertEqual(self.missing("dir/inner.py"), set())

    def test_non_git_folder_and_nested_folder_make_no_claim(self):
        self.assertEqual(self.missing("old.py"), set())
        self.repo(["sub/old.py"])
        (self.root / "sub/old.py").unlink()
        # A subdirectory is not a checkout root: its relative paths would be wrong.
        self.assertEqual(project.missing_historical_files(self.root / "sub", ["old.py"]), set())
        self.assertEqual(self.missing("sub/old.py"), {"sub/old.py"})

    def test_unborn_history_uses_staged_files_only(self):
        self.git("init", "-q", "-b", "main")
        (self.root / "staged.py").write_text("x\n")
        (self.root / "untracked.py").write_text("x\n")
        self.git("add", "staged.py")
        (self.root / "staged.py").unlink()
        (self.root / "untracked.py").unlink()
        self.assertEqual(self.missing("staged.py", "untracked.py", "future.py"), {"staged.py"})

    def test_unborn_staged_gitlink_is_a_directory_not_a_file(self):
        self.git("init", "-q", "-b", "main")
        tree = self.git("mktree")
        commit = self.git("commit-tree", tree, "-m", "x")
        self.git("update-index", "--add", "--cacheinfo", "160000,%s,submodule" % commit)
        (self.root / "staged.py").write_text("x\n")
        self.git("add", "staged.py")
        (self.root / "staged.py").unlink()
        self.assertEqual(self.missing("submodule", "staged.py"), {"staged.py"})

    def test_unborn_unmerged_or_unparseable_index_makes_no_claim(self):
        self.git("init", "-q", "-b", "main")
        (self.root / "staged.py").write_text("x\n")
        self.git("add", "staged.py")
        (self.root / "staged.py").unlink()
        for output in (None, "", "garbage", "100644 abc 0\tstaged.py\0"):
            with patch.object(project, "_git", side_effect=lambda cwd, *a, **k: (
                    "" if a[0] == "rev-list" else self.root.as_posix() if a[0] == "rev-parse" else output)):
                self.assertEqual(self.missing("staged.py"), set())
        entry = "100644 %s %%d\tstaged.py" % ("0" * 40)
        with patch.object(project, "_git", side_effect=lambda cwd, *a, **k: (
                "" if a[0] == "rev-list" else self.root.as_posix() if a[0] == "rev-parse"
                else "\0".join([entry % 0, entry % 2]))):
            self.assertEqual(self.missing("staged.py"), set())

    def test_path_with_spaces(self):
        self.repo(["my docs/read me.md"])
        (self.root / "my docs/read me.md").unlink()
        self.assertEqual(self.missing("my docs/read me.md", "my docs/other.md"), {"my docs/read me.md"})

    def test_process_count_is_constant_and_zero_without_candidates(self):
        names = ["f%d.py" % i for i in range(20)]
        self.repo(names)
        for name in names:
            (self.root / name).unlink()
        result, few = self.count_processes(lambda: self.missing(names[0]))
        self.assertEqual(result, {names[0]})
        result, many = self.count_processes(lambda: self.missing(*names, "future.py", "src/"))
        self.assertEqual(result, set(names))
        self.assertEqual(len(few), 3)
        self.assertEqual(len(many), 3)
        (self.root / names[0]).write_text("x\n")
        for refs in ([], [names[0]], ["../x", names[0], ".git/config", None]):
            result, calls = self.count_processes(lambda: project.missing_historical_files(self.root, refs))
            self.assertEqual((result, calls), (set(), []))

    def test_cat_file_is_one_batched_call(self):
        self.repo(["a.py", "b.py", "c.py"])
        for name in ("a.py", "b.py", "c.py"):
            (self.root / name).unlink()
        real, seen = project._git, []

        def spy(cwd, *args, **kwargs):
            seen.append((args, kwargs.get("input_data")))
            return real(cwd, *args, **kwargs)
        with patch.object(project, "_git", side_effect=spy):
            self.assertEqual(self.missing("a.py", "b.py", "c.py"), {"a.py", "b.py", "c.py"})
        self.assertEqual([args[0] for args, _ in seen], ["rev-parse", "rev-list", "cat-file"])
        self.assertEqual(seen[2][1].decode().count("\n"), 3)

    def test_history_depth_is_bounded(self):
        self.repo(["edge.py", "old.py"])
        (self.root / "old.py").unlink()
        self.commit("drop old")
        for index in range(10):
            self.commit("filler %d" % index)
        # HEAD plus ten fillers plus "drop old" is 12 commits; the original one is the 13th.
        (self.root / "edge.py").unlink()
        self.commit("drop edge")
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "13")
        # edge.py was last present in the 2nd newest commit; old.py in the 13th, beyond the cap.
        self.assertEqual(self.missing("edge.py", "old.py"), {"edge.py"})
        self.commit("one more")
        self.commit("and another")
        self.assertEqual(self.missing("edge.py"), {"edge.py"})
        for index in range(10):
            self.commit("later %d" % index)
        self.assertEqual(self.missing("edge.py", "old.py"), set())

    def test_only_first_parent_history_is_searched(self):
        self.repo(["base.py"])
        self.git("checkout", "-q", "-b", "side")
        (self.root / "side.py").write_text("x\n")
        self.commit("side add")
        (self.root / "side.py").unlink()
        self.commit("side remove")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "side")
        self.assertEqual(self.missing("side.py"), set())

    def test_only_first_24_references_are_consumed(self):
        self.repo(["late.py"])
        (self.root / "late.py").unlink()
        consumed = []

        def endless():
            while True:
                consumed.append(1)
                yield "future%d.py" % len(consumed) if len(consumed) < 24 else "late.py"
        self.assertEqual(project.missing_historical_files(self.root, endless()), {"late.py"})
        self.assertEqual(len(consumed), 24)
        consumed.clear()

        def too_late():
            while True:
                consumed.append(1)
                yield "future.py" if len(consumed) <= 24 else "late.py"
        self.assertEqual(project.missing_historical_files(self.root, too_late()), set())
        self.assertEqual(len(consumed), 24)

    def test_duplicates_are_collapsed(self):
        self.repo(["old.py"])
        (self.root / "old.py").unlink()
        result, calls = self.count_processes(lambda: self.missing(*(["old.py"] * 24)))
        self.assertEqual(result, {"old.py"})
        self.assertEqual(len(calls), 3)

    def test_too_broad_roots_are_refused_without_git(self):
        home = Path(os.environ.get("HOME") or self.base).resolve()
        for broad in (Path(home.anchor), home, home.parent):
            result, calls = self.count_processes(lambda: project.missing_historical_files(broad, ["old.py"]))
            self.assertEqual((result, calls), (set(), []))

    def test_no_cross_project_data_and_inherited_git_variables_are_ignored(self):
        self.repo(["mine.py"])
        other = self.base / "other"
        other.mkdir()
        self.repo(["theirs.py"], root=other)
        (self.root / "mine.py").unlink()
        (other / "theirs.py").unlink()
        self.assertEqual(self.missing("theirs.py", "mine.py"), {"mine.py"})
        env = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
        with patch.dict(os.environ, env):
            self.assertEqual(self.missing("theirs.py", "mine.py"), {"mine.py"})

    def test_git_failure_and_garbage_output_yield_nothing(self):
        self.repo(["old.py"])
        (self.root / "old.py").unlink()
        for output in (None, "", "blob", "blob\nblob\nblob", "oops"):
            with patch.object(project, "_git", return_value=output):
                self.assertEqual(self.missing("old.py"), set())
        with patch.object(project.subprocess, "run", side_effect=OSError):
            self.assertEqual(self.missing("old.py"), set())

    def test_nothing_is_printed_and_only_the_given_strings_are_returned(self):
        import contextlib
        import io
        self.repo(["old.py"])
        (self.root / "old.py").unlink()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = self.missing("old.py", "no/such.py")
            project.missing_historical_files(self.base / "absent", ["old.py"])
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        self.assertEqual(result, {"old.py"})
        self.assertTrue(all(type(item) is str for item in result))
        self.assertNotIn(self.git("rev-parse", "HEAD"), repr(result))


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "project"
        self.root.mkdir()

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=Demo", "-c",
             "user.email=demo@example.invalid", "-c", "commit.gpgsign=false", *args],
            stdin=subprocess.DEVNULL, capture_output=True, check=True, text=True,
        ).stdout.strip()

    def init_repo(self):
        self.git("init", "-q", "-b", "main")
        self.git("commit", "--allow-empty", "-qm", "initial")

    def branches(self, names):
        """Cut each name as its own commit above main, using a single Git process."""
        stream = "".join(
            f"commit refs/heads/{name}\ncommitter Demo <demo@example.invalid> {1700000000 + i} +0000\n"
            f"data 1\nx\nfrom refs/heads/main\n\n" for i, name in enumerate(names))
        subprocess.run(["git", "-C", str(self.root), "fast-import", "--quiet"], input=stream.encode(),
                       stdin=None, capture_output=True, check=True)

    def spy_on_git(self):
        """Record the arguments of every Git invocation made by project.py."""
        real, calls = project._git, []

        def spy(cwd, *args, **kwargs):
            calls.append(args)
            return real(cwd, *args, **kwargs)
        return patch.object(project, "_git", side_effect=spy), calls

    def pending_rules(self, names):
        return [{"until": make_condition(self.root, "branch_merged", name)} for name in names]

    def test_paths_in_plain_folder(self):
        child = self.root / "app"
        child.mkdir()
        self.assertEqual(project_root(child), child)
        self.assertEqual(storage_dir(self.root), self.root / ".accord")
        self.assertFalse((self.root / ".accord").exists())
        (self.root / ".accord").mkdir()
        self.assertEqual(project_root(child), self.root)
        (child / ".accord").mkdir()
        self.assertEqual(project_root(child), child)

    def test_empty_non_git_marker_does_not_hide_an_established_parent(self):
        child = self.root / "app"
        grandchild = child / "module"
        grandchild.mkdir(parents=True)
        parent_store = self.root / ".accord"
        child_store = child / ".accord"
        parent_store.mkdir()
        child_store.mkdir()
        (child_store / "lock").touch()
        self.assertEqual(project_root(grandchild), child)
        (parent_store / "memory.json").write_text("{}")
        self.assertEqual(project_root(grandchild), self.root)
        (child_store / "memory.json").write_text("{}")
        self.assertEqual(project_root(grandchild), child)

    def test_checkouts_and_nested_repos_are_isolated(self):
        self.init_repo()
        worktree = self.root.parent / "other worktree"
        self.git("worktree", "add", "-q", "-b", "other", str(worktree))
        (worktree / "src").mkdir()
        with patch.dict(os.environ, {"GIT_DIR": str(self.root / ".git")}):
            self.assertEqual(project_root(worktree / "src"), worktree)
            self.assertNotEqual(storage_dir(worktree), storage_dir(self.root))
        nested = self.root / "nested"
        nested.mkdir()
        self.git("-C", str(nested), "init", "-q")
        self.assertEqual(project_root(nested), nested)
        self.assertEqual(storage_dir(nested), nested / ".git/accord")

    def test_renamed_anchor_suspends_until_it_is_restored(self):
        self.init_repo()
        file = self.root / "handler.py"
        file.write_text("a = 1\n")
        self.git("add", "handler.py")
        anchor = capture_anchor(self.root, "handler.py")
        self.assertTrue(anchor["tracked"])
        file.write_text("a = 2\n")
        self.assertFalse(anchor_stale(self.root, anchor))
        self.git("mv", "handler.py", "handler2.py")
        self.assertTrue(anchor_stale(self.root, anchor))
        self.git("mv", "handler2.py", "handler.py")
        self.assertFalse(anchor_stale(self.root, anchor))
        self.git("rm", "-q", "--cached", "-f", "handler.py")
        self.assertTrue(anchor_stale(self.root, anchor))
        self.assertFalse(anchor_stale(self.root, capture_anchor(self.root, "future.py")))

    def test_dates_and_file_conditions(self):
        self.assertEqual(make_condition(self.root, "", ""), {})
        today = datetime.now(timezone.utc).date().isoformat()
        self.assertTrue(condition_met(self.root, make_condition(self.root, "date", today)))
        self.assertTrue(condition_met(self.root, make_condition(self.root, "date", "2000-02-29")))
        self.assertFalse(condition_met(self.root, make_condition(self.root, "date", "2099-12-31")))
        with self.assertRaises(ValueError):
            make_condition(self.root, "date", "2001-02-29")
        exists = make_condition(self.root, "file_exists", "done.txt")
        missing = make_condition(self.root, "file_missing", "done.txt")
        self.assertFalse(condition_met(self.root, exists))
        self.assertTrue(condition_met(self.root, missing))
        (self.root / "done.txt").touch()
        self.assertTrue(condition_met(self.root, exists))
        self.assertFalse(condition_met(self.root, missing))

    def test_paths_refs_and_symlinks_are_validated(self):
        alias = self.root / "alias"
        alias.symlink_to(self.root.parent)
        for path in ("../outside", "/dev/null", ".env", ".git/config", "alias/done"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                make_condition(self.root, "file_missing", path)
            self.assertFalse(condition_met(self.root, {"kind": "file_missing", "value": path}))
        alias.unlink()
        alias.symlink_to(self.root / ".env")
        with self.assertRaises(ValueError):
            capture_anchor(self.root, "alias")
        for branch in ("--help", "feature..other", "feature@{1}", "HEAD~1", "refs/heads/main"):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                make_condition(self.root, "branch_merged", branch)
        unknown = make_condition(self.root, "branch_merged", "redesign")
        self.assertFalse(condition_met(self.root, unknown))

    def test_human_milestones_stay_pending_and_reject_private_names(self):
        milestone = make_condition(self.root, "milestone", "Design approves the new checkout")
        self.assertEqual(milestone, {"kind": "milestone", "value": "Design approves the new checkout"})
        (self.root / "Design approves the new checkout").touch()
        self.assertFalse(condition_met(self.root, milestone))
        for name in ("", "X" * 101, "1234", "first\nsecond", "password is rose"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                make_condition(self.root, "milestone", name)

    def test_merge_requires_proof_and_survives_source_deletion(self):
        self.init_repo()
        self.git("switch", "-qc", "feature/redesign")
        self.git("commit", "--allow-empty", "-qm", "redesign")
        expiry = make_condition(self.root, "branch_merged", "feature/redesign")
        self.assertEqual(expiry["target"], "main")
        self.assertFalse(condition_met(self.root, expiry))
        self.git("switch", "-q", "main")
        self.git("commit", "--allow-empty", "-qm", "unrelated")
        self.git("branch", "-m", "feature/redesign", "renamed")
        self.assertFalse(condition_met(self.root, expiry))
        self.git("branch", "feature/redesign")
        self.assertFalse(condition_met(self.root, expiry))
        self.git("branch", "-d", "feature/redesign")
        self.git("merge", "-q", "--no-ff", "renamed", "-m", "merge")
        self.git("branch", "-d", "renamed")
        self.assertTrue(condition_met(self.root, expiry))

    def test_fresh_branch_cannot_be_mistaken_for_merged(self):
        self.init_repo()
        self.git("branch", "redesign")
        expiry = make_condition(self.root, "branch_merged", "redesign")
        self.assertFalse(condition_met(self.root, expiry))
        self.git("commit", "--allow-empty", "-qm", "unrelated")
        self.assertFalse(condition_met(self.root, expiry))
        self.git("switch", "-q", "redesign")
        self.git("commit", "--allow-empty", "-qm", "implement")
        # A fresh session inspects this still-pending rule while the feature
        # exists. The new tip must survive deletion and an outdated remote ref.
        self.git("update-ref", "refs/remotes/origin/redesign", expiry["base_tip"])
        self.assertFalse(condition_met(self.root, expiry))
        expiry = json.loads(json.dumps(expiry))
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "merge", "redesign")
        self.git("branch", "-d", "redesign")
        self.assertTrue(condition_met(self.root, expiry))

    def test_only_the_latest_observed_work_counts(self):
        self.init_repo()
        self.git("switch", "-qc", "redesign")
        self.git("commit", "--allow-empty", "-qm", "first phase")
        expiry = make_condition(self.root, "branch_merged", "redesign")
        first = expiry["tip"]
        self.git("commit", "--allow-empty", "-qm", "second phase")
        self.assertFalse(condition_met(self.root, expiry))
        self.git("switch", "-q", "main")
        self.git("merge", "--ff-only", first)
        self.git("branch", "-D", "redesign")
        self.assertFalse(condition_met(self.root, expiry))

    def test_many_tracked_anchors_use_one_limited_listing_per_transaction(self):
        self.init_repo()
        names = ["pkg/mod%d.py" % i for i in range(60)] + ["top.py"]
        (self.root / "pkg").mkdir()
        for name in names + ["decoy.py"]:
            (self.root / name).write_text("x = 1\n")
        self.git("add", ".")
        rules = [{"anchor": capture_anchor(self.root, name)} for name in names]
        self.assertTrue(all(rule["anchor"]["tracked"] for rule in rules))

        def stale():
            return [anchor_stale(self.root, rule["anchor"]) for rule in rules]
        patcher, calls = self.spy_on_git()
        with patcher, git_evidence(self.root, rules):
            self.assertFalse(any(stale()))
        self.assertEqual([call[0] for call in calls], ["ls-files"])
        self.assertNotIn("decoy.py", calls[0])
        self.assertEqual(len([arg for arg in calls[0] if arg.endswith(".py")]), len(names))
        # The file stays on disk, so only the index can say it left the project.
        self.git("rm", "-q", "--cached", "pkg/mod7.py")
        patcher, calls = self.spy_on_git()
        with patcher, git_evidence(self.root, rules):
            self.assertEqual([i for i, flag in enumerate(stale()) if flag], [7])
        self.assertEqual(len(calls), 1)
        # Without a transaction nothing is remembered: this is a fresh answer.
        self.git("add", "pkg/mod7.py")
        self.assertFalse(any(stale()))

    def test_shared_target_ancestry_is_batched_across_distinct_tips(self):
        self.init_repo()
        names = ["topic%d" % i for i in range(100)]
        self.branches(names)
        base = self.git("rev-parse", "main")
        tips = dict(line.split() for line in self.git(
            "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/topic*").splitlines())
        rules = [{"until": {"kind": "branch_merged", "value": name, "target": "main", "base_tip": base,
                            "tip": tips[name], "local_feature": True}} for name in names]
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-edit", *names[:10])
        expected = [True] * 10 + [False] * 90
        patcher, calls = self.spy_on_git()
        with patcher, git_evidence(self.root, rules):
            verdicts = [condition_met(self.root, rule["until"]) for rule in rules]
        self.assertEqual(verdicts, expected)
        self.assertLessEqual(len(calls), 5, [call[0] for call in calls])
        self.assertNotIn("merge-base", [call[0] for call in calls])
        # Batching must agree with the plain one-question-at-a-time answers.
        self.assertEqual([condition_met(self.root, rule["until"]) for rule in rules], expected)

    def test_unavailable_baseline_never_proves_expiry(self):
        self.init_repo()
        names = ["done%d" % i for i in range(4)]
        self.branches(names)
        rules = self.pending_rules(names)
        self.git("merge", "-q", "--no-edit", *names)
        main_tip = self.git("rev-parse", "main")
        self.assertIsNone(project._check_ancestor(self.root, main_tip, "1" * 40))
        self.assertIsNone(project._check_ancestor(self.root, main_tip, "--all"))
        self.assertIs(project._check_ancestor(self.root, rules[0]["until"]["tip"], main_tip), True)
        self.assertIs(project._check_ancestor(self.root, main_tip, rules[0]["until"]["tip"]), False)
        good = [dict(rule["until"]) for rule in rules]
        self.assertTrue(all(condition_met(self.root, c) for c in good))
        for label, baseline in (("absent object", "1" * 40), ("malformed", "main")):
            with self.subTest(baseline=label):
                for rule in rules:
                    rule["until"]["base_tip"] = baseline
                self.assertFalse(any(condition_met(self.root, rule["until"]) for rule in rules))
                with git_evidence(self.root, rules):
                    self.assertFalse(any(condition_met(self.root, rule["until"]) for rule in rules))
        # A missing baseline is established now, so it cannot show a later merge.
        del rules[0]["until"]["base_tip"]
        self.assertFalse(condition_met(self.root, rules[0]["until"]))
        self.assertEqual(rules[0]["until"]["base_tip"], main_tip)

    def test_mixed_merge_rename_and_reused_names_in_one_batch(self):
        self.init_repo()
        names = ["merged", "renamed", "reused", "pending"]
        self.branches(names)
        rules = self.pending_rules(names)
        self.git("commit", "--allow-empty", "-qm", "base moves")
        landed = self.git("rev-parse", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "merged")
        self.git("branch", "-m", "renamed", "elsewhere")
        self.git("merge", "-q", "--no-ff", "-m", "merge renamed", "elsewhere")
        self.git("branch", "-D", "merged", "elsewhere", "reused")
        # The old name now marks work that reached main after the rule was made.
        self.git("branch", "reused", landed)

        def verdicts():
            return [condition_met(self.root, rule["until"]) for rule in rules]
        before = json.loads(json.dumps(rules))
        patcher, calls = self.spy_on_git()
        with patcher, git_evidence(self.root, rules):
            self.assertEqual(verdicts(), [True, True, False, False])
        # Tips of deleted or renamed branches are not live refs, so they get
        # individual checks; the live ones still share a bounded number of listings.
        self.assertLessEqual([call[0] for call in calls].count("for-each-ref"), 4)
        # Same answers one question at a time, and the reused name added no evidence.
        rules[:] = before
        self.assertEqual(verdicts(), [True, True, False, False])
        self.assertEqual(rules[2]["until"]["tip"], before[2]["until"]["tip"])


class ProjectBoundaryTests(unittest.TestCase):
    """Non-Git isolation under a synthetic home. Nothing here touches the real home or root."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.mine = self.home / "mine"
        self.sibling = self.home / "sibling"
        for folder in (self.mine / "app" / "deep", self.sibling / "app"):
            folder.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR" and not k.startswith("GIT_")}
        env["HOME"] = str(self.home)
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def hint(self, value):
        patcher = patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(value)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, folder, *args):
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
                        "-c", "commit.gpgsign=false", *args], stdin=subprocess.DEVNULL, capture_output=True, check=True)

    def populate(self, folder):
        (folder / ".accord").mkdir(exist_ok=True)
        (folder / ".accord" / "memory.json").write_text("{}")

    def home_entries(self):
        return sorted(path.name for path in self.home.iterdir())

    def assert_refused(self, target):
        with patch.object(project, "_git", side_effect=AssertionError("Git must not be consulted")):
            with self.assertRaises(project.StorageDisabled) as caught:
                project_root(target)
            with self.assertRaises(project.StorageDisabled):
                storage_dir(target)
        self.assertNotIn(str(self.base), str(caught.exception))

    def test_exported_directory_is_the_boundary_for_nested_cwds(self):
        self.hint(self.mine)
        for cwd in (self.mine, self.mine / "app", self.mine / "app" / "deep"):
            self.assertEqual(project_root(cwd), self.mine)
        self.assertEqual(storage_dir(project_root(self.mine / "app")), self.mine / ".accord")
        self.assertEqual(self.home_entries(), ["mine", "sibling"])

    def test_siblings_never_share_a_ledger_and_nothing_lands_in_home(self):
        self.hint(self.mine)
        mine = storage_dir(project_root(self.mine / "app"))
        # The reported failure: a cwd outside the exported project must not fall back to home.
        other = project_root(self.sibling / "app")
        self.assertEqual(other, self.sibling / "app")
        self.assertNotEqual(storage_dir(other), mine)
        self.hint(self.sibling)
        self.assertEqual(project_root(self.sibling / "app"), self.sibling)
        self.assertNotEqual(storage_dir(project_root(self.sibling)), mine)
        self.assertFalse((self.home / ".accord").exists())
        self.assertEqual(self.home_entries(), ["mine", "sibling"])

    def test_populated_nested_project_wins_inside_the_trusted_directory_only(self):
        self.hint(self.mine)
        self.populate(self.mine / "app")
        self.assertEqual(project_root(self.mine / "app" / "deep"), self.mine / "app")
        self.assertEqual(project_root(self.mine), self.mine)
        # An empty marker (an interrupted first write) does not split the project.
        (self.mine / "app" / "deep" / ".accord").mkdir()
        (self.mine / "app" / "deep" / ".accord" / "lock").touch()
        self.assertEqual(project_root(self.mine / "app" / "deep"), self.mine / "app")
        # A ledger above the trusted directory is outside the boundary.
        outer = self.base / "outer"
        inner = outer / "inner" / "src"
        inner.mkdir(parents=True)
        self.populate(outer)
        self.hint(outer / "inner")
        self.assertEqual(project_root(inner), outer / "inner")

    def test_without_a_hint_markers_give_nested_continuity_but_stop_at_home(self):
        deep = self.mine / "app" / "deep"
        self.assertEqual(project_root(deep), deep)
        (self.mine / ".accord").mkdir()
        self.assertEqual(project_root(deep), self.mine)  # an empty marker still gives continuity
        (self.mine / "app" / ".accord").mkdir()
        (self.mine / "app" / ".accord" / "lock").touch()
        self.assertEqual(project_root(deep), self.mine / "app")  # nearest empty marker
        self.populate(self.mine)
        self.assertEqual(project_root(deep), self.mine)  # populated beats empty
        # A ledger planted at home itself is never adopted.
        self.populate(self.home)
        self.assertEqual(project_root(self.sibling / "app"), self.sibling / "app")

    def test_unusable_exported_directories_are_ignored(self):
        file = self.base / "file.txt"
        file.write_text("x")
        deep = self.mine / "app" / "deep"
        cases = {"relative": "mine", "missing": str(self.base / "gone"), "file": str(file), "empty": "",
                 "unrelated": str(self.sibling), "home": str(self.home), "root": "/", "ancestor": str(self.base)}
        for name, value in cases.items():
            with self.subTest(hint=name), patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": value}):
                self.assertEqual(project_root(deep), deep)
        with patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(deep)}):
            self.assertEqual(project_root(self.mine / "app"), self.mine / "app")  # does not enclose the cwd

    def test_symlinked_hint_resolves_to_the_real_directory(self):
        link = self.base / "link"
        link.symlink_to(self.mine)
        self.hint(link)
        self.assertEqual(project_root(link / "app"), self.mine)
        self.assertEqual(project_root(self.mine / "app"), self.mine)

    def test_home_root_and_ancestors_are_refused_before_any_marker_is_read(self):
        self.populate(self.home)
        self.git(self.home, "init", "-q")
        (self.home / "note.txt").write_text("x")
        before = sorted(str(path.relative_to(self.base)) for path in self.base.rglob("*"))
        for target in (self.home, self.home / "note.txt", self.base, Path("/")):
            with self.subTest(target=target.name or "root"):
                self.assert_refused(target)
        self.hint(self.home)
        self.assert_refused(self.home)
        self.assertEqual(sorted(str(path.relative_to(self.base)) for path in self.base.rglob("*")), before)

    def test_home_as_git_toplevel_is_refused_not_used_as_a_global_ledger(self):
        self.git(self.home, "init", "-q")
        self.hint(self.mine)
        with self.assertRaises(project.StorageDisabled):
            project_root(self.mine / "app")
        with self.assertRaises(project.StorageDisabled):
            storage_dir(self.mine)
        self.assertFalse((self.home / ".git" / "accord").exists())
        with patch.object(project, "_git", return_value=str(self.home)):
            with self.assertRaises(project.StorageDisabled):
                project_root(self.mine / "app")
            with self.assertRaises(project.StorageDisabled):
                storage_dir(self.mine)

    def test_ordinary_git_projects_keep_precedence_over_hints_and_markers(self):
        self.git(self.mine, "init", "-q", "-b", "main")
        self.git(self.mine, "commit", "--allow-empty", "-qm", "initial")
        self.populate(self.mine / "app")
        for hint in (self.mine, self.sibling, self.base / "missing"):
            with self.subTest(hint=hint.name), patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(hint)}):
                self.assertEqual(project_root(self.mine / "app" / "deep"), self.mine)
        self.assertEqual(storage_dir(self.mine), self.mine / ".git" / "accord")
        nested = self.mine / "app" / "tool"
        nested.mkdir()
        self.git(nested, "init", "-q")
        self.hint(self.mine)
        self.assertEqual(project_root(nested), nested)

    def test_linked_worktrees_stay_separate_checkouts_under_a_fake_home(self):
        self.git(self.mine, "init", "-q", "-b", "main")
        self.git(self.mine, "commit", "--allow-empty", "-qm", "initial")
        worktree = self.home / "mine-linked"
        self.git(self.mine, "worktree", "add", "-q", "-b", "linked", str(worktree))
        (worktree / "src").mkdir()
        self.hint(self.mine)
        self.assertEqual(project_root(worktree / "src"), worktree)
        self.assertNotEqual(storage_dir(worktree), storage_dir(self.mine))
        self.assertEqual(project_root(self.mine / "app"), self.mine)

    def test_synthetic_home_outside_the_project_and_projects_under_system_temp(self):
        elsewhere = self.base / "elsewhere"
        (elsewhere / "src").mkdir(parents=True)
        self.hint(elsewhere)
        self.assertEqual(project_root(elsewhere / "src"), elsewhere)
        self.assertEqual(storage_dir(elsewhere), elsewhere / ".accord")
        self.assertFalse((self.home / ".accord").exists())

    def test_unusable_home_values_still_protect_the_filesystem_root(self):
        for value in ("", "relative/home", str(self.base / "absent")):
            with self.subTest(home=value), patch.dict(os.environ, {"HOME": value}):
                self.assert_refused(Path("/"))
                self.assertEqual(project_root(self.mine), self.mine)


if __name__ == "__main__":
    unittest.main()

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
from project import (
    anchor_stale, capture_anchor, condition_met, make_condition, project_root, storage_dir,
)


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


if __name__ == "__main__":
    unittest.main()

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


if __name__ == "__main__":
    unittest.main()

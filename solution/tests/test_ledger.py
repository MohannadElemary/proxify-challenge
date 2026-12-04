import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import project
from ledger import LedgerError, display, forget, recall, refresh, remember, status, transaction
from project import storage_dir


def decision(topic="formatter", **changes):
    return dict({"topic": topic, "summary": "Use the shared formatter.",
                 "reason": "It keeps diffs small.", "cues": ["formatter", "formatting"]}, **changes)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "ui").mkdir()
        (self.root / "docs").mkdir()

    def test_scope_recall_and_correction_across_transactions(self):
        with transaction(self.root) as state:
            first = remember(self.root, state, decision(scope="ui", speaker="Ada"))
        with transaction(self.root) as state:
            self.assertEqual(recall(self.root, state, "update docs formatting", ["docs/index.md"]), [])
            self.assertEqual(recall(self.root, state, "update ui formatting")[0]["id"], first["id"])
            self.assertIn("Ada", display(recall(self.root, state, paths=["ui/banner.txt"])[0]))
            self.assertIn("diffs", display(first))
            updated = remember(self.root, state, decision("format-policy", scope="ui", speaker="Ada",
                summary="Use plain formatting.", replaces=first["id"]))
        with transaction(self.root) as state:
            remember(self.root, state, decision("format-policy", scope="ui", speaker="Ada",
                summary="Use plain formatting."))
            self.assertEqual(len(state["rules"]), 1)
            self.assertEqual(updated["id"], first["id"])
            self.assertNotIn("shared formatter", json.dumps(state))

    def test_condition_anchor_and_forget(self):
        path = self.root / "ui" / "banner.txt"
        path.touch()
        with transaction(self.root) as state:
            r = remember(self.root, state, decision(scope="ui/banner.txt", guard="edit",
                         until_kind="file_exists", until_value="release.ready"))
            path.rename(path.with_suffix(".md"))
            self.assertEqual(status(self.root, r), "stale")
            self.assertEqual(recall(self.root, state, "formatter", ["ui/banner.txt"]), [])
            path.touch()
            self.assertEqual(status(self.root, r), "active")
            (self.root / "release.ready").touch()
            refresh(self.root, state)
            self.assertEqual(status(self.root, r), "retired")
            (self.root / "release.ready").unlink()
            self.assertEqual(status(self.root, r), "retired")
            self.assertTrue(forget(state, r["id"]))
        with transaction(self.root) as state:
            self.assertFalse(state["rules"])

    def test_rephrasing_preserves_lifecycle_and_guard_evidence(self):
        path = self.root / "ui" / "banner.txt"
        path.touch()
        data = decision(scope="ui/banner.txt", guard="edit", until_kind="file_exists",
                        until_value="release.ready")
        with transaction(self.root) as state:
            initial = remember(self.root, state, data)
            initial.update(attempts=2, event_attempts={"first": 1, "second": 2})
            path.unlink()
            repeated = remember(self.root, state, data)
            self.assertEqual(status(self.root, repeated), "stale")
            amended = remember(self.root, state, dict(data, reason="Keep the release stable."))
            self.assertEqual(amended["event_attempts"], initial["event_attempts"])
            (self.root / "release.ready").touch()
            refresh(self.root, state)
            (self.root / "release.ready").unlink()
            amended = remember(self.root, state, dict(data, reason="Keep the release stable."))
            self.assertEqual(status(self.root, amended), "retired")

    def test_named_task_without_path_and_unrelated_named_directory(self):
        with transaction(self.root) as state:
            remember(self.root, state, decision(scope="ui", cues=["release notes"]))
            self.assertTrue(recall(self.root, state, "Prepare the release notes"))
            self.assertFalse(recall(self.root, state, "Prepare release notes under docs/index.md"))

    def test_global_rules_need_task_evidence_on_a_named_file(self):
        with transaction(self.root) as state:
            remember(self.root, state, decision("dashboard-labels", cues=["plot", "dashboard"],
                summary="Call the dashboard plot dry."))
            self.assertFalse(recall(self.root, state, "Add a plot to src/harvest.py"))
            self.assertTrue(recall(self.root, state, "Update the dashboard plot in src/chart.py"))
            remember(self.root, state, decision("test-runner", cues=["test"], source="observed"))
            self.assertTrue(recall(self.root, state, "Run our tests"))

    def test_all_payload_fields_reject_dotenv_values(self):
        marker = "violet-jam"
        (self.root / ".env").write_text("COLOR=" + marker + "\n")
        cases = [dict(summary="Use " + marker + " here."), dict(reason=marker), dict(topic=marker),
                 dict(speaker=marker), dict(cues=[marker]), dict(scope=marker),
                 dict(anchor=marker), dict(until_kind="file_exists", until_value=marker)]
        for change in cases:
            with self.subTest(field=list(change)):
                with self.assertRaises(ValueError), transaction(self.root) as state:
                    remember(self.root, state, decision(**change))
        for path in storage_dir(self.root).iterdir():
            self.assertNotIn(marker.encode(), path.read_bytes())

    def test_concurrent_transactions_are_atomic(self):
        def add(i):
            with transaction(self.root) as state:
                remember(self.root, state, decision("choice-" + str(i), summary=f"Use release phase {i}."))
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as workers:
            list(workers.map(add, range(12)))
        with transaction(self.root) as state:
            self.assertEqual(len(state["rules"]), 12)
        path = storage_dir(self.root) / "memory.json"
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_bad_ledger_and_symlink_left_intact(self):
        folder = storage_dir(self.root)
        folder.mkdir()
        path = folder / "memory.json"
        path.write_text("broken")
        with self.assertRaises(ValueError), transaction(self.root):
            pass
        self.assertEqual(path.read_text(), "broken")
        path.unlink()
        target = self.root / "untouched"
        target.write_text("still here")
        path.symlink_to(target)
        with self.assertRaises(LedgerError), transaction(self.root):
            pass
        self.assertEqual(target.read_text(), "still here")


class GitLedgerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve() / "project"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("commit", "--allow-empty", "-qm", "initial")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
             "-c", "commit.gpgsign=false", *args],
            stdin=subprocess.DEVNULL, capture_output=True, check=True, text=True).stdout.strip()

    def branches(self, names):
        stream = "".join(
            f"commit refs/heads/{name}\ncommitter Demo <demo@example.invalid> {1700000000 + i} +0000\n"
            f"data 1\nx\nfrom refs/heads/main\n\n" for i, name in enumerate(names))
        subprocess.run(["git", "-C", str(self.root), "fast-import", "--quiet"], input=stream.encode(),
                       stdin=None, capture_output=True, check=True)

    def spy_on_git(self):
        real, calls = project._git, []

        def spy(cwd, *args, **kwargs):
            calls.append(args)
            return real(cwd, *args, **kwargs)
        return patch.object(project, "_git", side_effect=spy), calls

    def test_tracked_statuses_share_one_listing_and_the_next_transaction_sees_the_index(self):
        marker = "orchid-private-body"
        (self.root / "src").mkdir()
        files = ["src/part%d.py" % i for i in range(30)]
        for name in files + ["src/decoy.py"]:
            (self.root / name).write_text("value = '%s'\n" % marker)
        self.git("add", ".")
        with transaction(self.root) as state:
            for i, name in enumerate(files):
                remember(self.root, state, decision("part-%d" % i, summary="Keep part %d simple." % i,
                                                    scope=name, guard="edit"))
        self.assertNotIn(marker.encode(), (storage_dir(self.root) / "memory.json").read_bytes())
        patcher, calls = self.spy_on_git()
        with patcher, transaction(self.root) as state:
            self.assertEqual({status(self.root, rule) for rule in state["rules"]}, {"active"})
        listings = [call for call in calls if call[0] == "ls-files"]
        self.assertEqual(len(listings), 1)
        self.assertNotIn("--error-unmatch", listings[0])
        self.assertNotIn("src/decoy.py", listings[0])
        self.git("rm", "-q", "--cached", files[4])
        patcher, calls = self.spy_on_git()
        with patcher, transaction(self.root) as state:
            life = {rule["scope"]: status(self.root, rule) for rule in state["rules"]}
        self.assertEqual([call[0] for call in calls].count("ls-files"), 1)
        self.assertEqual([name for name, value in life.items() if value == "stale"], [files[4]])

    def test_later_transaction_retires_only_the_merged_branch_rule(self):
        names = ["done", "abandoned", "live-one", "live-two"]
        self.branches(names)
        with transaction(self.root) as state:
            for name in names:
                remember(self.root, state, decision(name, summary="Hold %s steady." % name,
                                                    until_kind="branch_merged", until_value=name))
            refresh(self.root, state)
            self.assertFalse(any(rule.get("retired_at") for rule in state["rules"]))
        self.git("merge", "-q", "--no-ff", "-m", "merge done", "done")
        self.git("branch", "-D", "done", "abandoned")
        for _ in range(2):
            patcher, calls = self.spy_on_git()
            with patcher, transaction(self.root) as state:
                refresh(self.root, state)
                retired = sorted(rule["topic"] for rule in state["rules"] if rule.get("retired_at"))
                abandoned = next(rule for rule in state["rules"] if rule["topic"] == "abandoned")
                self.assertEqual(status(self.root, abandoned), "active")
            self.assertEqual(retired, ["done"])
            self.assertLessEqual([call[0] for call in calls].count("for-each-ref"), 4)
        # The abandoned branch is gone, yet its last observed tip is still not on main.
        self.assertTrue(abandoned["until"]["local_feature"])
        self.assertEqual(self.git("branch", "--list", "abandoned"), "")


class FileConditionLiteralTests(unittest.TestCase):
    ROUTE = "app/(shop)/orders/[id]/+page.svelte"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "app/(shop)/orders/[id]").mkdir(parents=True)

    def test_literal_route_scope_and_both_file_conditions(self):
        route = self.root / self.ROUTE
        route.touch()
        with transaction(self.root) as state:
            scoped = remember(self.root, state, decision("route-scope", summary="Keep the scope note.", scope=self.ROUTE, guard="edit"))
            exists = remember(self.root, state, decision("route-exists", summary="Keep the exists note.", until_kind="file_exists",
                                                         until_value=self.ROUTE))
            missing = remember(self.root, state, decision("route-missing", summary="Keep the missing note.", until_kind="file_missing",
                                                          until_value=self.ROUTE))
            self.assertEqual(scoped["scope"], self.ROUTE)
            self.assertEqual(exists["until"], {"kind": "file_exists", "value": self.ROUTE})
            self.assertEqual(missing["until"]["value"], self.ROUTE)
            refresh(self.root, state)
            retired = {r["topic"]: bool(r.get("retired_at")) for r in state["rules"]}
            self.assertEqual(retired, {"route-scope": False, "route-exists": True, "route-missing": False})
            route.unlink()
            refresh(self.root, state)
            self.assertTrue(next(r for r in state["rules"] if r["topic"] == "route-missing").get("retired_at"))

    def test_file_conditions_still_reject_unsafe_values(self):
        for kind in ("file_exists", "file_missing"):
            for value in ("../outside", "/etc/passwd", ".env", "a" * 121, "x/" + "a" * 118 + "y", 7):
                with self.subTest(kind=kind, value=value), transaction(self.root) as state:
                    with self.assertRaises((LedgerError, ValueError)):
                        remember(self.root, state, decision(until_kind=kind, until_value=value))
                    self.assertEqual(state["rules"], [])

    def test_known_dotenv_literal_is_rejected_in_condition_path(self):
        (self.root / ".env").write_text("TOKEN=zq81-literal-value-4471\n")
        for kind in ("file_exists", "file_missing"):
            with self.subTest(kind=kind), transaction(self.root) as state:
                with self.assertRaises((LedgerError, ValueError)):
                    remember(self.root, state, decision(until_kind=kind, until_value="zq81-literal-value-4471"))
                self.assertEqual(state["rules"], [])

    def test_symlink_escape_is_still_refused(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (self.root / "link").symlink_to(outside.name)
        with transaction(self.root) as state:
            with self.assertRaises((LedgerError, ValueError)):
                remember(self.root, state, decision(until_kind="file_exists", until_value="link/x"))

    def test_prose_conditions_keep_restricted_validation(self):
        with transaction(self.root) as state:
            with self.assertRaises((LedgerError, ValueError)):
                remember(self.root, state, decision(until_kind="milestone", until_value=self.ROUTE))


class LedgerBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.mine, self.sibling = self.home / "mine", self.home / "sibling"
        self.mine.mkdir(parents=True)
        self.sibling.mkdir()
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR" and not k.startswith("GIT_")}
        env["HOME"] = str(self.home)
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def listing(self):
        return sorted(str(path.relative_to(self.base)) for path in self.base.rglob("*"))

    def test_ledgers_of_sibling_projects_are_isolated_and_home_stays_clean(self):
        with patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.mine)}):
            mine = project.project_root(self.mine)
            with transaction(mine) as state:
                remember(mine, state, decision("mine-only", summary="Only the first project agreed to this."))
            # A sibling that inherits the first project's launch directory must not share it.
            other = project.project_root(self.sibling)
        with transaction(other) as state:
            self.assertEqual(state["rules"], [])
        with transaction(mine) as state:
            self.assertEqual([rule["topic"] for rule in state["rules"]], ["mine-only"])
        self.assertEqual(sorted(path.name for path in self.home.iterdir()), ["mine", "sibling"])
        self.assertTrue((self.mine / ".accord" / "memory.json").exists())

    def test_transaction_refuses_home_root_and_ancestors_without_writing(self):
        (self.home / ".accord").mkdir()
        subprocess.run(["git", "-C", str(self.home), "init", "-q"], check=True, capture_output=True,
                       env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
        before = self.listing()
        for target in (self.home, self.base, Path("/")):
            with self.subTest(target=target.name or "root"):
                with self.assertRaises(LedgerError) as caught, transaction(target):
                    self.fail("the body must not run")
                self.assertNotIn(str(self.base), str(caught.exception))
        self.assertEqual(self.listing(), before)

    def test_hook_and_server_refuse_home_quietly(self):
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CLAUDE_"))}
        before = self.listing()
        event = json.dumps({"hook_event_name": "SessionStart", "session_id": "s", "cwd": str(self.home)})
        result = subprocess.run([sys.executable, "-B", str(scripts / "hooks.py")], input=event.encode(),
                                capture_output=True, timeout=60, env=env, cwd=str(self.base))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
        env["CLAUDE_PROJECT_DIR"] = str(self.home)
        request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "recall", "arguments": {"query": "anything"}}}).encode() + b"\n"
        result = subprocess.run([sys.executable, "-B", str(scripts / "accord_mcp.py")], input=request,
                                capture_output=True, timeout=60, env=env, cwd=str(self.base))
        self.assertTrue(json.loads(result.stdout)["result"]["isError"])
        self.assertNotIn(str(self.base), result.stdout.decode() + result.stderr.decode())
        self.assertEqual(self.listing(), before)


if __name__ == "__main__":
    unittest.main()

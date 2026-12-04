import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from actions import observe_command, preflight
from ledger import remember


class ProjectActions(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        (self.root / "ui").mkdir()
        (self.root / "docs").mkdir()
        (self.root / "ui/banner.txt").write_text("old\n")
        self.state = {"version": 1, "rules": [], "failures": {}}

    def pre(self, tool, data, event="", cwd=None):
        return preflight(self.root, self.state, tool, data, cwd or self.root, event)

    def run_command(self, command, success, session="example-session", cwd=None):
        return observe_command(self.root, self.state, "Bash", {"command": command},
                               cwd or self.root, session, success)

    def guard(self, **fields):
        record = dict(scope="ui/banner.txt", topic="banner-format", summary="Keep the banner unchanged.",
                      reason="The printer reads the original format.", guard="edit")
        return remember(self.root, self.state, dict(record, **fields))

    def test_guard_escalates_and_retains_event_decision_on_replay(self):
        record = self.guard()
        args = {"file_path": str(self.root / "ui/banner.txt")}
        for event, expected in [("a", "warn"), ("b", "warn"), ("a", "warn"),
                                ("c", "deny"), ("b", "warn"), ("c", "deny"), ("d", "deny")]:
            with self.subTest(event=event):
                self.assertEqual(expected, self.pre("Edit", args, event)[0])
        self.assertEqual(3, record["attempts"])
        self.assertEqual(("", ""), self.pre("Read", args))
        self.assertEqual(("", ""), self.pre("Write", {"file_path": "ui/banner.txt.new"}))

    def test_tool_and_relative_paths(self):
        self.guard(scope="ui")
        self.assertEqual("warn", self.pre("MultiEdit", {"file_path": "new.txt"}, cwd=self.root / "ui")[0])
        self.assertEqual("warn", self.pre("NotebookEdit", {"notebook_path": "ui/table.ipynb"})[0])
        self.assertEqual("deny", self.pre("Bash", {"command": "cd ui && rm -f banner.txt"})[0])
        self.assertEqual(("", ""), self.pre("Bash", {"command": "cd docs && rm -f banner.txt"}))
        self.assertEqual(("", ""), self.pre("NotebookEdit", {"file_path": "ui/banner.txt"}))
        self.assertEqual(("", ""), self.pre("Write", {"file_path": str(self.root.parent / "ui/banner.txt")}))

    def test_shell_literal_destinations(self):
        self.guard()
        for command in ["cat ui/banner.txt", "echo 'x > ui/banner.txt'", "cp ui/banner.txt docs/banner.txt",
                        "touch docs/banner.txt", "rm ui/*.txt", "printf '%s' x | tee ui/banner.txt"]:
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}), command)
        for command in ["mv ui/banner.txt docs/copy.txt", "echo 'hello world' >> ui/banner.txt",
                        "cp docs/template.txt ui/banner.txt"]:
            self.assertIn(self.pre("Bash", {"command": command})[0], ("warn", "deny"))

    def test_written_nested_rule_change_and_removal(self):
        doc = self.root / "ui/CLAUDE.md"
        doc.write_text("- Never edit `banner.txt` because the printer checks its layout.\n")
        for count in range(3):
            decision, context = self.pre("Edit", {"file_path": "ui/banner.txt"})
            self.assertEqual("deny" if count == 2 else "warn", decision)
            self.assertIn("ui/CLAUDE.md", context)
        self.assertNotIn("printer", json.dumps(self.state))
        self.assertEqual(("", ""), self.pre("Write", {"file_path": "docs/banner.txt"}))
        doc.write_text("- Never edit `banner.txt` because the template generates it.\n")
        self.assertIn("1/2", self.pre("Write", {"file_path": "ui/banner.txt"})[1])
        doc.unlink()
        self.assertEqual(("", ""), self.pre("Edit", {"file_path": "ui/banner.txt"}))
        self.assertNotIn("written_guards", self.state)

    def test_written_command_scope_and_cwd(self):
        (self.root / "ui/CLAUDE.md").write_text("Do not run `npm test` because it uses stale fixtures.\n")
        for command in ["npm test", "cd docs && npm test", "cd ui && npm run test"]:
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}))
        self.assertEqual("warn", self.pre("Bash", {"command": "cd ui && npm test"})[0])
        self.assertEqual("warn", self.pre("Bash", {"command": "npm test"}, cwd=self.root / "ui")[0])

    def test_narrow_runner_invocations_respect_broad_guard_without_saving_operands(self):
        for base, actual in [
            ("php artisan test", "php artisan test --filter=InvoiceFeature"),
            ("pytest", "pytest -q tests/test_invoice.py::test_totals"),
            ("npm test", "npm test -- --runInBand tests/invoice.test.js"),
        ]:
            with self.subTest(actual=actual):
                self.guard(topic="test-runner", guard="command", command=base, scope=".")
                self.assertEqual("warn", self.pre("Bash", {"command": actual})[0])
                self.run_command(actual, False)
                self.assertEqual({}, self.state["failures"])
                self.assertNotIn("invoice", json.dumps(self.state).lower())
        self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test && npm run lint"}))
        self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test -- --help"}))
        # Missing selector values and operands outside this folder stay unmapped.
        for command in ["npm test -- -t -q", "pytest -k -x", "python3 -m unittest -t ../elsewhere",
                        "npm test -- tests/../../other.test.js", "pytest --filter=../x"]:
            with self.subTest(command=command):
                self.assertEqual(("", ""), self.pre("Bash", {"command": command}))

    def test_reporting_flags_can_learn_but_unknown_project_script_flags_cannot(self):
        self.run_command("pytest -q", False)
        message = self.run_command("python3 -m unittest -v", True)
        self.assertIn("pytest failed", message)
        self.assertEqual("pytest", self.state["rules"][0]["command"])
        self.run_command("npm run pytest -q", False)
        self.assertFalse(self.state["failures"])

    def test_package_manager_directory_flags_respect_scoped_rules(self):
        (self.root / "ui/CLAUDE.md").write_text("Never use npm.\n")
        self.assertEqual("warn", self.pre("Bash", {"command":"npm --prefix ui test -- --runInBand"})[0])
        self.assertEqual(("", ""), self.pre("Bash", {"command":"npm --prefix docs test"}))
        self.assertEqual(("", ""), self.pre("Bash", {"command":"npm --prefix missing test"}))
        self.run_command("npm --prefix ui test", False)
        self.assertIn("learned", self.run_command("pnpm -C ui test", True))
        self.assertEqual("ui", self.state["rules"][0]["scope"])

    def test_successful_cd_learns_from_hook_cwd_that_already_moved(self):
        package = self.root / "packages/map"
        (package / "scripts").mkdir(parents=True)
        (self.root / "packages/api").mkdir()
        # Recorded Claude Code shape: the failure reports the original folder,
        # the success reports the folder the cd already entered.
        self.run_command("npm --prefix packages/map test", False)
        message = self.run_command("cd packages/map && ./scripts/test", True, cwd=package)
        self.assertIn("learned", message)
        rule, = self.state["rules"]
        self.assertEqual(("packages/map", "npm test"), (rule["scope"], rule["command"]))
        self.assertEqual("warn", self.pre("Bash", {"command": "cd packages/map && npm test"})[0])
        self.assertEqual(("", ""), self.pre("Bash", {"command": "cd packages/api && npm test"}))
        self.assertNotIn("packages/map &&", json.dumps(self.state))

    def test_moved_cwd_never_learns_across_sibling_or_ambiguous_folders(self):
        for folder in ("packages/map/sub", "packages/api", "packages/map/packages/map"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        cases = [
            # A sibling package that succeeded is not a repair for this one.
            ("packages/map", "packages/api", "cd packages/api && make test"),
            # Both readings exist: the start folder is unknown, so no location.
            ("packages/map", "packages/map", "cd packages/map && make test"),
            # Ran in packages/map (from sub). The start-folder reading would
            # wrongly claim packages, so parent steps give no location.
            ("packages", "packages/map", "cd .. && make test"),
            # The reported names must be the cd operand itself.
            ("packages/map", "packages/api", "cd map && make test"),
        ]
        for failed_in, reported, command in cases:
            with self.subTest(command=command):
                self.state["failures"].clear()
                self.state["rules"].clear()
                self.run_command(f"npm --prefix {failed_in} test", False)
                self.run_command(command, True, cwd=self.root / reported)
                self.assertEqual([], self.state["rules"])

    def test_pre_cwd_callers_and_failures_keep_the_starting_folder(self):
        (self.root / "packages/map").mkdir(parents=True)
        self.run_command("cd packages/map && npm test", False)
        self.assertIn("learned", self.run_command("cd packages/map && make test", True))
        self.assertEqual("packages/map", self.state["rules"][0]["scope"])
        # A failed cd reported from inside the folder must not become evidence
        # about that folder: the body never ran there.
        self.state["rules"].clear()
        self.run_command("cd packages/map && npm run lint", False, cwd=self.root / "packages/map")
        self.assertEqual({}, self.state["failures"])

    def test_project_dot_claude_instructions_apply_without_following_symlinks(self):
        directory = self.root / ".claude"
        directory.mkdir()
        (directory / "CLAUDE.md").write_text("Never edit `ui/banner.txt`.\n")
        decision, context = self.pre("Write", {"file_path": "ui/banner.txt"})
        self.assertEqual("warn", decision)
        self.assertIn(".claude/CLAUDE.md", context)
        self.assertEqual(("", ""), self.pre("Write", {"file_path": "docs/banner.txt"}))
        directory.rename(self.root / "rules")
        directory.symlink_to(self.root / "rules", target_is_directory=True)
        self.assertEqual(("", ""), self.pre("Write", {"file_path": "ui/banner.txt"}))

    def test_written_plain_commands_and_natural_folder_names(self):
        doc = self.root / "ui/CLAUDE.md"
        doc.write_text("Do not run npm test; use make test instead.\n")
        for command in ("make test", "npm run test", "npm test -- extra"):
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=self.root / "ui"))
        for expected in ("warn", "warn", "deny"):
            self.assertEqual(expected, self.pre("Bash", {"command": "cd ui && npm test"})[0])
        lines = [
            "Never edit files under `generated/`.",
            "Do not modify anything in `src/generated/`.",
            "Do not modify anything in the `src/generated/` folder.",
            "Never edit the files under the generated/ directory by hand.",
        ]
        for line in lines:
            with self.subTest(line=line):
                doc.write_text(line + "\n")
                folder = "src/generated" if "src/" in line else "generated"
                self.assertEqual("warn", self.pre("Write", {"file_path": f"ui/{folder}/new.txt"})[0])
                self.assertEqual(("", ""), self.pre("Write", {"file_path": f"ui/{folder}-new/file.txt"}))
                self.assertEqual(("", ""), self.pre("Write", {"file_path": f"docs/{folder}/new.txt"}))

    def test_manager_ban_only_matches_recognized_literal_commands(self):
        (self.root / "ui/CLAUDE.md").write_text("Never use npm here.\n")
        for command in ["pnpm test", "npm run arbitrary", "echo npm test", "npm test && make test"]:
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=self.root / "ui"))
        for command in ["npm test", "npm run lint"]:
            self.assertEqual("warn", self.pre("Bash", {"command": command}, cwd=self.root / "ui")[0])
        self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test"}, cwd=self.root / "docs"))

    def test_ambiguous_prose_and_exceptions_do_not_allocate_guards(self):
        (self.root / "CLAUDE.md").write_text(
            "Do not edit this until we finish.\nNever edit anything.\nNever edit this file.\n"
            "Do not run npm test in CI.\nDo not run `npm test` because fixtures drift, except locally.\n"
            "Never edit `ui/banner.txt` in release builds.\n"
        )
        for path in ("this", "anything", "ui/banner.txt"):
            self.assertEqual(("", ""), self.pre("Edit", {"file_path": path}))
        self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test"}))
        self.assertNotIn("written_guards", self.state)

    def test_written_glob_and_linked_scope(self):
        (self.root / "ui/CLAUDE.md").write_text(
            "Never edit files under `./cards/**` because copies conflict when printing.\n"
        )
        self.assertEqual("warn", self.pre("Write", {"file_path": "ui/cards/front.txt"})[0])
        self.assertEqual(("", ""), self.pre("Write", {"file_path": "ui/cards-new/front.txt"}))
        (self.root / "alias").symlink_to(self.root / "ui", target_is_directory=True)
        self.guard(scope="alias/banner.txt")
        self.assertEqual("warn", self.pre("Write", {"file_path": "ui/banner.txt"})[0])

    def test_conditional_and_example_lines_do_not_become_guards(self):
        (self.root / "CLAUDE.md").write_text(
            "Never edit `ui/banner.txt` unless the release manager approves.\n"
            "```md\nDo not run `npm test`.\n```\n"
        )
        self.assertEqual(("", ""), self.pre("Edit", {"file_path": "ui/banner.txt"}))
        self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test"}))

    def test_completed_condition_disables_guard(self):
        self.guard(until_kind="file_exists", until_value="docs/approved.txt")
        self.assertEqual("warn", self.pre("Edit", {"file_path": "ui/banner.txt"})[0])
        (self.root / "docs/approved.txt").touch()
        self.assertEqual(("", ""), self.pre("Edit", {"file_path": "ui/banner.txt"}))

    def test_command_learning_and_next_session_enforcement(self):
        session = "arbitrary-input-not-to-keep"
        self.run_command("cd ui && npm test", False, session)
        self.assertNotIn(session, json.dumps(self.state))
        message = self.run_command("pnpm test", True, session, self.root / "ui")
        self.assertIn("pnpm test", message)
        rule, = self.state["rules"]
        self.assertEqual(("observed", "ui", "npm test"), (rule["source"], rule["scope"], rule["command"]))
        self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test"}))
        self.assertEqual("warn", self.pre("Bash", {"command": "cd ui && npm test"})[0])
        self.assertFalse(self.state["failures"])

    def test_observed_repair_retires_when_original_command_succeeds_in_scope(self):
        folder = self.root / "ui"
        self.run_command("npm test", False, cwd=folder)
        self.run_command("pnpm test", True, cwd=folder)
        observed, = self.state["rules"]
        manual = self.guard(topic="manual-test", summary="Avoid npm test for this project.",
                            scope="ui", guard="command", command="npm test")
        self.assertEqual("", self.run_command("npm test", True, cwd=self.root / "docs"))
        self.assertEqual("", self.run_command("npm run test", True, cwd=folder))
        self.assertNotIn("retired_at", observed)
        self.assertIn("retired", self.run_command("npm test", True, cwd=folder))
        self.assertIn("retired_at", observed)
        self.assertNotIn("retired_at", manual)
        self.assertEqual("", self.run_command("npm test", True, cwd=folder))
        self.run_command("npm test", False, cwd=folder)
        self.assertIn("learned", self.run_command("pnpm test", True, cwd=folder))
        active = next(rule for rule in self.state["rules"] if rule["source"] == "observed")
        self.assertNotIn("retired_at", active)
        self.assertEqual(0, active["attempts"])

    def test_no_unrelated_or_unverified_command_learning(self):
        for case in ["session", "scope", "intent", "unknown", "same", "expired"]:
            with self.subTest(case=case):
                self.state["failures"].clear()
                self.run_command("npm test", False)
                if case == "session":
                    self.run_command("pnpm test", True, "another-session")
                elif case == "scope":
                    self.run_command("cd ui && pnpm test", True)
                elif case == "intent":
                    self.run_command("npm run lint", True)
                elif case == "unknown":
                    self.run_command("cat docs/guide.txt", True)
                    self.run_command("pnpm test", True)
                elif case == "same":
                    self.run_command("npm test", True)
                elif case == "expired":
                    with patch("actions.time.time", return_value=2**40):
                        self.run_command("pnpm test", True)
                self.assertEqual([], self.state["rules"])

    def test_arbitrary_arguments_never_survive_in_ledger(self):
        hidden = "pale-cactus"
        (self.root / ".env").write_text("DEMO=" + hidden + "\n")
        (self.root / "CLAUDE.md").write_text(f"Never edit `ui/banner.txt` because of {hidden}.\n")
        self.assertEqual(("", ""), self.pre("Write", {"file_path": "ui/banner.txt", "content": hidden}))
        self.run_command("npm test -- " + hidden, False)
        self.run_command("npm test", True)
        self.assertFalse(self.state["failures"])
        self.assertEqual([], self.state["rules"])
        self.assertNotIn(hidden, json.dumps(self.state))

    def test_linked_document_is_not_followed(self):
        with tempfile.TemporaryDirectory() as other:
            external = Path(other) / "document"
            external.write_text("Do not run `npm test`.\n")
            (self.root / "CLAUDE.md").symlink_to(external)
            self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test"}))

    def test_unscreenable_source_does_not_disable_existing_structured_guard(self):
        self.guard()
        (self.root / "CLAUDE.md").write_text("Never edit `ui/banner.txt`.\nNever edit `other.txt`.\n")
        (self.root / ".env").symlink_to(self.root / "missing")
        for expected in ("warn", "warn", "deny"):
            decision, context = self.pre("Edit", {"file_path": "ui/banner.txt"})
            self.assertEqual(expected, decision)
            self.assertNotIn("CLAUDE.md", context)
        self.assertEqual(("", ""), self.pre("Edit", {"file_path": "other.txt"}))
        self.assertNotIn("written_guards", self.state)


if __name__ == "__main__":
    unittest.main()

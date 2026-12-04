import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from actions import discard_pending, observe_command, preflight
from ledger import remember
from privacy import safe_command


# Admitted into privacy.safe_command separately; layered here so these tests
# check how actions honours exactly those signatures, nothing broader.
_COORDINATED = {"go test ./...", "uv run pytest", "npx vitest run"}


def coordinated_safe_command(value):
    found = safe_command(value)
    if found or not isinstance(value, str):
        return found
    command = " ".join(value.split())
    return command if command in _COORDINATED else ""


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
                        "touch docs/banner.txt", "rm ui/*.txt"]:
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}), command)
        for command in ["mv ui/banner.txt docs/copy.txt", "echo 'hello world' >> ui/banner.txt",
                        "cp docs/template.txt ui/banner.txt", "printf '%s' x | tee ui/banner.txt"]:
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
        for command in ["pnpm test", "echo npm test", "make test # npm test"]:
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=self.root / "ui"))
        for command in ["npm test", "npm run lint", "npm run arbitrary", "npm test && make test"]:
            self.assertEqual("warn", self.pre("Bash", {"command": command}, "one", cwd=self.root / "ui")[0])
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

    def test_common_markdown_restrictions_with_explanations(self):
        doc = self.root / "CLAUDE.md"
        cases = [
            ("**Never** edit `db/schema.rb` directly; create a new migration instead.", "db/schema.rb"),
            ("IMPORTANT: Do not edit `api/client.gen.ts` — it is generated.", "api/client.gen.ts"),
            ("**IMPORTANT:** Never touch `migrations/` - it is generated by the tool.", "migrations/0001.sql"),
            ("- **Do not** modify `config/app.prod.json` (generated).", "config/app.prod.json"),
            ("* Never **edit** package-lock.json.", "package-lock.json"),
            ("1. _Never_ edit `web/vite.config.mts`. It is generated by make.", "web/vite.config.mts"),
            ("**Never edit `docs/legal.md`**", "docs/legal.md"),
            ("Note: don't edit `vendor/`, it is managed by composer.", "vendor/lib/a.php"),
            ("- Never edit `ui/banner.txt` because the printer checks it when printing.", "ui/banner.txt"),
        ]
        for line, path in cases:
            with self.subTest(line=line):
                self.state.pop("written_guards", None)
                doc.write_text(line + "\n")
                self.assertEqual("warn", self.pre("Edit", {"file_path": path})[0])
                self.assertEqual(("", ""), self.pre("Edit", {"file_path": "docs/other.md"}))
                self.assertNotIn("generated", json.dumps(self.state))
        doc.write_text("**Never** edit `db/schema.rb` directly; create a new migration instead.\n")
        self.state.pop("written_guards", None)
        decisions = [self.pre("Write", {"file_path": "db/schema.rb"}) for _ in range(3)]
        self.assertEqual(["warn", "warn", "deny"], [decision for decision, _ in decisions])
        warning, denial = decisions[0][1], decisions[2][1]
        self.assertIn("suggests: create a new migration instead.", warning)
        self.assertIn("ask the user to update CLAUDE.md", denial)
        self.assertIn("create a new migration instead", denial)
        self.assertNotIn("migration", json.dumps(self.state))

    def test_prose_exceptions_conditions_quotes_and_examples_never_enforce(self):
        (self.root / "CLAUDE.md").write_text(
            "> Never edit `a.txt`.\n"
            "    Never edit `b.txt`.\n"
            "<!--\nNever edit `c.txt`.\n-->\n"
            "~~~\nNever edit `d.txt`.\n~~~\n"
            "Never edit `e.txt` — only on main.\n"
            "Never edit `f.txt`; regenerate it during the build.\n"
            "Never edit `g.txt` if the release is frozen.\n"
            "Never edit `h.txt`, except for typo fixes.\n"
            "Never edit `i.txt` (except in hotfixes).\n"
            "Never edit `j.txt` - unless the owner approves.\n"
            "Never edit `k.txt` in CI.\n"
            "When releasing: never edit `l.txt`.\n"
            "For example, never edit `m.txt`.\n"
            "Example: Never edit `n.txt`.\n"
            "Never edit these: `o.txt`.\n"
            "Never edit `p.txt` because it drifts, but typo fixes are fine.\n"
            "Do not run `npm test` in CI.\n"
            "Do not run npm test -- --watch.\n"
            "| Never edit `q.txt` |\n"
        )
        for name in "abcdefghijklmnopq":
            self.assertEqual(("", ""), self.pre("Edit", {"file_path": f"{name}.txt"}), name)
        self.assertEqual(("", ""), self.pre("Bash", {"command": "npm test"}))
        self.assertNotIn("written_guards", self.state)

    def test_broad_manager_ban_matches_real_invocations_without_keeping_operands(self):
        (self.root / "ui/CLAUDE.md").write_text("**Never** use `npm` — use pnpm instead.\n")
        ui = self.root / "ui"
        for command in ["npm install left-pad", "npm add zod@3", "npm ci", "npm i", "npm exec cowsay",
                        "npm run arbitrary-script", "NODE_ENV=test npm ci", "make lint && npm install left-pad",
                        "npm install left-pad | cat"]:
            with self.subTest(command=command):
                self.assertEqual("warn", self.pre("Bash", {"command": command}, "e1", cwd=ui)[0])
        for command in ["cd ui && npm install left-pad", "npm --prefix ui install left-pad",
                        "npm --prefix=ui ci"]:
            self.assertEqual("warn", self.pre("Bash", {"command": command}, "e1")[0], command)
        for command in ["echo npm install left-pad", "git commit -m 'npm install left-pad'",
                        "printf 'npm ci'", "\"npm install\" left-pad", "pnpm install", "make test",
                        "npx npm-check", "cd docs && npm ci", "cd .. && npm ci", "cd docs; npm ci"]:
            with self.subTest(command=command):
                self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=ui))
        for command in ["npm --prefix docs install left-pad", "npm --prefix missing ci", "npm ci"]:
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}), command)
        decision, denial = self.pre("Bash", {"command": "npm install left-pad"}, "e2", cwd=ui)
        self.assertEqual("deny", self.pre("Bash", {"command": "npm install left-pad"}, "e3", cwd=ui)[0])
        _, denial = self.pre("Bash", {"command": "npm install left-pad"}, "e3", cwd=ui)
        self.assertIn("Do not use npm in ui.", denial)
        self.assertIn("suggests: use pnpm instead.", denial)
        self.assertIn("ask the user to update ui/CLAUDE.md", denial)
        self.run_command("npm install left-pad", False, cwd=ui)
        self.run_command("pnpm install left-pad", True, cwd=ui)
        for leaked in ("left-pad", "zod", "arbitrary", "cowsay", "NODE_ENV"):
            self.assertNotIn(leaked, denial + json.dumps(self.state))
        self.assertEqual(([], {}), (self.state["rules"], self.state["failures"]))

    def test_manager_signature_never_broadens_explicit_holds_or_teaches(self):
        (self.root / "ui/CLAUDE.md").write_text("Do not run `npm test` because fixtures drift.\n")
        self.guard(topic="test-runner", guard="command", command="npm test", scope="ui")
        ui = self.root / "ui"
        for command in ["npm install left-pad", "npm run test", "npm ci && npm run lint"]:
            self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=ui), command)
        self.assertEqual("warn", self.pre("Bash", {"command": "npm test"}, cwd=ui)[0])
        (self.root / "ui/CLAUDE.md").write_text("Never use npm.\n")
        self.state["rules"].clear()
        self.assertEqual(("", ""), self.pre("Edit", {"file_path": "ui/banner.txt"}))
        self.run_command("npm install", False, cwd=ui)
        self.assertEqual({}, self.state["failures"])

    def test_literal_sed_tee_and_heredoc_targets(self):
        self.guard()
        for command in ["sed -i 's/old/new/' ui/banner.txt", "sed -i.bak -e 's/a/b/' ui/banner.txt",
                        "sed -i '' 's/a|b/c/' ui/banner.txt", "sed -Ei -e s/a/b/ -- ui/banner.txt",
                        "cd ui && sed --in-place s/a/b/ banner.txt", "echo new | tee ui/banner.txt",
                        "printf '%s\\n' 'a; b' | tee -a docs/log.txt ui/banner.txt > /dev/null",
                        "cat > ui/banner.txt <<'EOF'\nrm -rf docs\nEOF",
                        "cat <<EOF > ui/banner.txt\nnew\nEOF\n",
                        "cd ui && cat >> banner.txt <<-EOF\n\tnew\n\tEOF"]:
            with self.subTest(command=command):
                self.assertIn(self.pre("Bash", {"command": command})[0], ("warn", "deny"))
        for command in ["sed 's/a/b/' ui/banner.txt", "sed -n -i s/a/b/ ui/*.txt",
                        "sed -i s/a/b/ $TARGET", "sed -i s/a/b/ ui/banner.txt && git add ui",
                        "echo x | tee $(echo ui/banner.txt)", "echo $HOME | tee ui/banner.txt",
                        "cat docs/a.txt | tee ui/banner.txt", "echo x | grep x | tee ui/banner.txt",
                        "echo 'x | tee ui/banner.txt'",
                        "cat > docs/note.txt <<EOF\nui/banner.txt\nEOF",
                        "cat > ui/banner.txt <<EOF\nno terminator",
                        "cat > ui/banner.txt <<EOF\nx\nEOF\nrm docs/a.txt",
                        "cat > ui/banner.txt <<EOF <<END\nx\nEOF\nEND"]:
            with self.subTest(command=command):
                self.assertEqual(("", ""), self.pre("Bash", {"command": command}))

    def test_discard_pending_is_per_session(self):
        self.assertFalse(discard_pending(self.state, "alpha"))
        self.assertFalse(discard_pending({"version": 1, "rules": []}, "alpha"))
        self.assertFalse(discard_pending(self.state, None))
        self.assertEqual({}, self.state["failures"])
        self.run_command("npm test", False, "alpha")
        self.run_command("npm test", False, "beta")
        # alpha edits a test assertion; the coordinator discards alpha only.
        self.assertTrue(discard_pending(self.state, "alpha"))
        self.assertFalse(discard_pending(self.state, "alpha"))
        self.assertEqual(1, len(self.state["failures"]))
        self.assertEqual("", self.run_command("pnpm test", True, "alpha"))
        self.assertEqual([], self.state["rules"])
        self.assertIn("learned", self.run_command("pnpm test", True, "beta"))
        # Fresh evidence after the discard still teaches.
        self.state["rules"].clear()
        self.run_command("make test", False, "alpha")
        self.assertIn("learned", self.run_command("./scripts/test", True, "alpha"))
        self.assertEqual("make test", self.state["rules"][0]["command"])

    def test_runner_synonyms_never_claim_a_cause(self):
        for failed, passed in [("npm test", "npm run test"), ("npm run test", "npm test"),
                               ("pnpm run lint", "pnpm lint"), ("yarn build", "yarn run build"),
                               ("./scripts/test", "scripts/test"), ("bun run lint", "bun lint"),
                               ("composer run-script test", "composer test"),
                               ("vendor/bin/phpunit", "./vendor/bin/phpunit")]:
            with self.subTest(failed=failed):
                self.run_command(failed, False)
                self.assertEqual("", self.run_command(passed, True))
                self.assertEqual([], self.state["rules"])
        # Separate entry points, including builtins that shadow a script name.
        for failed, passed in [("npm test", "pnpm test"), ("make test", "./scripts/test"),
                               ("npm lint", "npm run lint"), ("bun test", "bun run test"),
                               ("yarn check", "yarn run check")]:
            with self.subTest(failed=failed):
                self.state["rules"].clear()
                self.run_command(failed, False)
                self.assertIn("learned", self.run_command(passed, True))
                self.assertEqual(failed, self.state["rules"][0]["command"])

    def test_edit_between_failure_and_synonym_is_not_evidence(self):
        self.run_command("npm test", False)
        self.assertEqual("", self.run_command("npm run test", True))
        self.run_command("npm test", False)
        discard_pending(self.state, "example-session")
        self.assertEqual("", self.run_command("pnpm test", True))
        self.assertEqual([], self.state["rules"])

    def test_coordinated_runner_signatures_are_exact_and_targets_unsaved(self):
        with patch("actions.safe_command", coordinated_safe_command), \
                patch("ledger.safe_command", coordinated_safe_command):
            self.run_command("npm test", False)
            self.assertIn("npx vitest run", self.run_command("npx vitest run", True))
            self.state["rules"].clear()
            self.run_command("pytest", False)
            self.assertIn("uv run pytest", self.run_command("uv run pytest -q", True))
            self.assertEqual("pytest", self.state["rules"][0]["command"])
            self.state["rules"].clear()
            self.run_command("go test", False)
            self.assertIn("learned", self.run_command("go test ./...", True))
            self.state["rules"].clear()
            for command in ["go test ./internal/billing/...", "uv run pytest tests/test_billing.py::test_due",
                            "npx vitest run src/billing.test.ts", "npx vitest run --reporter=dot",
                            "go test ./... -run TestBilling", "uv run pytest --maxfail=1"]:
                with self.subTest(command=command):
                    self.run_command(command, False)
                    self.assertEqual({}, self.state["failures"])
            self.assertNotIn("billing", json.dumps(self.state).lower())
            self.guard(topic="runner", guard="command", command="uv run pytest", scope=".")
            self.assertEqual("warn", self.pre("Bash", {"command": "uv run pytest tests/test_billing.py"})[0])
            self.assertEqual(("", ""), self.pre("Bash", {"command": "uv run pytest --maxfail=1"}))
            self.guard(topic="go", guard="command", command="go test ./...", scope=".")
            self.assertEqual(("", ""), self.pre("Bash", {"command": "go test ./... -run TestBilling"}))
            self.assertNotIn("billing", json.dumps(self.state).lower())

    def test_direct_tee_opens_its_literal_targets(self):
        self.guard()
        for command in ["tee ui/banner.txt", "tee -a ui/banner.txt", "cd ui && tee --append banner.txt",
                        "tee docs/log.txt ui/banner.txt > /dev/null"]:
            with self.subTest(command=command):
                self.assertIn(self.pre("Bash", {"command": command}, command)[0], ("warn", "deny"))
        # Quoted text, read-only calls, dynamic paths and stdin input are not targets.
        for command in ["echo 'tee ui/banner.txt'", "grep tee ui/banner.txt", "tee --help", "tee",
                        "tee \"$OUT\"", "tee $(echo ui/banner.txt)", "tee docs/out.txt < ui/banner.txt",
                        "tee -p ui/banner.txt", "tee 'ui/banner.txt; rm x'", "tee docs/log.txt",
                        "make build | tee ui/banner.txt", "tee ui/banner.txt && rm docs/a.txt"]:
            with self.subTest(command=command):
                self.assertEqual(("", ""), self.pre("Bash", {"command": command}))

    def test_structured_family_ban_matches_manager_invocations_only(self):
        (self.root / "ui/web").mkdir()
        self.guard(topic="no-npm", summary="Do not use npm here.", reason="", guard="command",
                   command="npm", scope="ui")
        ui = self.root / "ui"
        for command in ["npm install left-pad", "npm add zod@3", "npm i", "npm ci", "npm test",
                        "npm run lint", "npm test -- tests/a.test.js", "npm",
                        "make lint && npm install left-pad", "cd web && npm install",
                        "NODE_ENV=test npm ci", "npm --prefix web install left-pad"]:
            with self.subTest(command=command):
                self.assertEqual("warn", self.pre("Bash", {"command": command}, "one", cwd=ui)[0])
        self.assertEqual("warn", self.pre("Bash", {"command": "npm --prefix ui install x"}, "one")[0])
        # Adjacent folder, other managers and unexecuted text stay free.
        for command, cwd in [("npm install left-pad", self.root / "docs"), ("npm install", self.root),
                             ("npm --prefix docs install", ui), ("cd .. && npm ci", ui),
                             ("pnpm install", ui), ("yarn add zod", ui), ("echo npm install x", ui),
                             ("git commit -m 'npm install'", ui), ("npx npm-check", ui)]:
            with self.subTest(command=command, cwd=cwd):
                self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=cwd))
        _, denial = self.pre("Bash", {"command": "npm install left-pad"}, "two", cwd=ui)
        _, denial = self.pre("Bash", {"command": "npm add zod@3"}, "three", cwd=ui)
        self.assertTrue(denial.startswith("Accord blocked"))
        # Operands never decide, persist or appear.
        for leaked in ("left-pad", "zod", "NODE_ENV", "a.test"):
            self.assertNotIn(leaked, denial + json.dumps(self.state))

    def test_family_names_never_teach_or_broaden_exact_holds(self):
        self.guard(topic="test-runner", guard="command", command="npm test", scope=".")
        for command in ["npm install", "npm ci", "npm", "npm src/a.test.js", "npm run lint"]:
            with self.subTest(command=command):
                self.assertEqual(("", ""), self.pre("Bash", {"command": command}))
        self.assertEqual("warn", self.pre("Bash", {"command": "npm test"})[0])
        self.state["rules"].clear()
        for failed, passed in [("npm", "pnpm"), ("npm install left-pad", "pnpm install left-pad"),
                               ("npm src/a.test.js", "pnpm test"), ("npm test", "npm")]:
            with self.subTest(failed=failed):
                self.run_command(failed, False)
                self.assertEqual("", self.run_command(passed, True))
                self.assertEqual([], self.state["rules"])
        self.assertNotIn("left-pad", json.dumps(self.state))

    def test_structured_migration_holds_accept_conventional_arguments_only(self):
        (self.root / "api").mkdir()
        for base, applied, inert in [
            ("php artisan migrate", ["--force", "--no-interaction", "-n", "--database=tenant_db",
                                     "--force --database=tenant_db"],
             ["--pretend", "--help", "-h", "--database=../x", "--database", "--path=db/x", "extra"]),
            ("python manage.py migrate", ["--noinput", "--no-input", "--database=tenant_db"],
             ["--plan", "--check", "--help", "app_label", "--fake"]),
            ("python3 manage.py migrate", ["--noinput --database=tenant_db"], ["--plan"]),
            ("rails db:migrate", [], ["--trace", "--database=tenant_db"]),
        ]:
            with self.subTest(base=base):
                self.state["rules"].clear()
                self.guard(topic="hold-migrations", summary="Hold migrations until the backup.",
                           reason="", guard="command", command=base, scope="api")
                api = self.root / "api"
                for args in [""] + applied:
                    command = f"{base} {args}".strip()
                    self.assertIn(self.pre("Bash", {"command": command}, cwd=api)[0], ("warn", "deny"), command)
                    self.assertIn(self.pre("Bash", {"command": f"cd api && {command}"})[0], ("warn", "deny"))
                for args in inert:
                    command = f"{base} {args}"
                    self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=api), command)
                for command, cwd in [(base, self.root / "docs"), (base, self.root),
                                     (f"echo {base}", api), (f"{base}:status", api)]:
                    self.assertEqual(("", ""), self.pre("Bash", {"command": command}, cwd=cwd), command)
                _, message = self.pre("Bash", {"command": f"{base} --database=tenant_db"}, "x", cwd=api)
                self.assertNotIn("tenant_db", message + json.dumps(self.state))
                # A migration is never an observation or a learned repair.
                self.run_command(f"{base} --force", False, cwd=api)
                self.run_command(base, False, cwd=api)
                self.assertEqual({}, self.state["failures"])
        self.assertNotIn("tenant_db", json.dumps(self.state))

    def test_written_migration_ban_and_root_message(self):
        (self.root / "CLAUDE.md").write_text("Never run `php artisan migrate` because it is shared.\n"
                                             "Do not use npm.\n")
        _, message = self.pre("Bash", {"command": "php artisan migrate --force"})
        self.assertIn("Do not run php artisan migrate in this project. See CLAUDE.md.", message)
        self.assertNotIn("--force", message)
        _, message = self.pre("Bash", {"command": "npm install left-pad"})
        self.assertIn("Do not use npm in this project. See CLAUDE.md.", message)
        self.assertNotIn(" in ..", message)
        (self.root / "ui/web").mkdir()
        (self.root / "ui/web/CLAUDE.md").write_text("Do not use npm.\n")
        (self.root / "CLAUDE.md").unlink()
        _, message = self.pre("Bash", {"command": "npm ci"}, cwd=self.root / "ui/web")
        self.assertIn("Do not use npm in ui/web. See ui/web/CLAUDE.md.", message)

    def test_nul_sentinel_line_cannot_disable_other_guards(self):
        (self.root / "ui/CLAUDE.md").write_text(
            "Never edit `a`\x001\x00 x.\nNever edit \x009\x00.\nNever edit banner.txt.\nDo not use npm.\n")
        self.assertEqual("warn", self.pre("Write", {"file_path": "ui/banner.txt"})[0])
        self.assertEqual("warn", self.pre("Bash", {"command": "npm ci"}, cwd=self.root / "ui")[0])


if __name__ == "__main__":
    unittest.main()

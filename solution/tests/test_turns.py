import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import privacy
from actions import observe_command
from ledger import LedgerError, remember, transaction
from project import project_root
from turns import capture_allowed, mark_turn, taint_tool


class TurnGateTests(unittest.TestCase):
    def test_remember_and_failure_gate_across_new_prompts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text("LOCAL_PHRASE=marmalade\n")
            state = {}
            session = "session-private-label"
            other = "different-session"
            self.assertFalse(capture_allowed(state, session))
            self.assertTrue(mark_turn(root, state, session, "Please run the tests."))
            self.assertTrue(mark_turn(root, state, other, "Check the layout."))
            taint_tool(state, session, {"src": {"file_path": "/tmp/example/.env.private"}})
            self.assertFalse(capture_allowed(state, session))
            self.assertTrue(capture_allowed(state, other))
            taint_tool(state, session, {"command": "make check"})
            self.assertFalse(capture_allowed(state, session))
            self.assertFalse(mark_turn(root, state, session, "The marker is marmalade."))
            self.assertTrue(mark_turn(root, state, session, "Prefer the local formatter."))
            taint_tool(state, session, {"meta": [{"clientSecret": "tea"}]})
            self.assertFalse(capture_allowed(state, session))
            self.assertTrue(mark_turn(root, state, session, "Prefer the local formatter."))
            taint_tool(state, session, {"file_path": "/tmp/source.py", "content": "x = 2\nprint(x)"})
            self.assertTrue(capture_allowed(state, session))
            taint_tool(state, session, {"command": "echo marmalade"}, {"marmalade"})
            self.assertFalse(capture_allowed(state, session))
            for private in [session, other, "marmalade", ".env", "formatter", "tea", "/tmp"]:
                self.assertNotIn(private, json.dumps(state))

    def test_bounded_fail_closed_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = {}
            for number in range(70):
                self.assertTrue(mark_turn(root, state, str(number), "Run the tests."))
            self.assertFalse(capture_allowed(state, "0"))
            self.assertTrue(capture_allowed(state, "69"))
            self.assertFalse(capture_allowed(state, None))
            self.assertFalse(mark_turn(root, state, None, "Run the tests."))
            self.assertFalse(mark_turn(root, state, "69", "  "))
            (root / ".env").symlink_to(root / "missing")
            self.assertFalse(mark_turn(root, state, "68", "Run the tests."))
            self.assertFalse(capture_allowed(state, "68"))
            self.assertTrue(capture_allowed(state, "67"))


def _tree(root, files):
    for name, text in files.items():
        path = Path(root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class NestedAdmissionTests(unittest.TestCase):
    def test_nested_dotenv_words_block_prompts_but_unrelated_words_pass(self):
        with tempfile.TemporaryDirectory() as directory:  # a plain folder, not a Git checkout
            _tree(directory, {".env": "SITE_MODE=local\n", "packages/web/.env.local": "BRAND=thyme\n"})
            root = project_root(directory)
            self.assertEqual(root, Path(directory).resolve())
            state = {}
            self.assertTrue(mark_turn(root, state, "s", "Keep localization strings in one folder."))
            self.assertTrue(capture_allowed(state, "s"))
            for prompt in ("The brand word is thyme.", "Use the local formatter.", "Set it to LOCAL",
                           "The shared login code is mint", "Use mint to log in", "Never log credentials. Use mint to log in"):
                with self.subTest(prompt=prompt):
                    self.assertFalse(mark_turn(root, state, "s", prompt))
                    self.assertFalse(capture_allowed(state, "s"))
                    self.assertTrue(mark_turn(root, state, "s", "Run the tests."))
            for prompt in ("Never log credentials.", "Use the primary key and foreign key for joins.",
                           "Design tokens define spacing.", "Please review src/app.py."):
                with self.subTest(prompt=prompt):
                    self.assertTrue(mark_turn(root, state, "s", prompt))

    def test_two_projects_and_sessions_keep_separate_ledgers(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            _tree(first, {"packages/web/.env.local": "WORD=thyme\n"})
            _tree(second, {".env": "WORD=mint\n"})
            roots = [project_root(first), project_root(second)]
            prompts = ["Remember thyme.", "Remember mint."]
            for root, prompt, other_prompt in zip(roots, prompts, reversed(prompts)):
                with transaction(root) as state:
                    self.assertFalse(mark_turn(root, state, "shared-id", prompt))
                    self.assertTrue(mark_turn(root, state, "shared-id", other_prompt))
                    self.assertTrue(capture_allowed(state, "shared-id"))
                    self.assertFalse(capture_allowed(state, "another-id"))
            with transaction(roots[0]) as state_one, transaction(roots[1]) as state_two:
                taint_tool(state_one, "shared-id", {"command": "echo thyme"}, privacy.known_secret_values(roots[0]))
                self.assertFalse(capture_allowed(state_one, "shared-id"))
                self.assertTrue(capture_allowed(state_two, "shared-id"))
            with transaction(roots[0]) as state_one, transaction(roots[1]) as state_two:
                self.assertFalse(capture_allowed(state_one, "shared-id"))
                self.assertTrue(capture_allowed(state_two, "shared-id"))
            for root in roots:
                stored = (root / ".accord" / "memory.json").read_text()
                for private in ("thyme", "mint", "shared-id", "another-id", "Remember", ".env"):
                    self.assertNotIn(private, stored)

    def test_scan_outage_fails_closed_and_recovers_only_on_a_clean_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _tree(root, {"a/b/.env": "WORD=thyme\n"})
            state = {}
            self.assertTrue(mark_turn(root, state, "s", "Run the tests."))
            for name, limit in (("_ENTRY_LIMIT", 1), ("_DIR_LIMIT", 1), ("_SCAN_SECONDS", -1)):
                with self.subTest(limit=name), mock.patch.object(privacy, name, limit):
                    self.assertFalse(mark_turn(root, state, "s", "Run the tests."))
                    self.assertFalse(capture_allowed(state, "s"))
                self.assertTrue(mark_turn(root, state, "s", "Run the tests."))
            # A scan that fails after a clean prompt revokes capture and stays revoked.
            taint_tool(state, "s", {"command": "make check"}, None)
            self.assertFalse(capture_allowed(state, "s"))
            taint_tool(state, "s", {"command": "make check"}, frozenset())
            self.assertFalse(capture_allowed(state, "s"))
            self.assertNotIn("s", json.dumps(state))
            self.assertTrue(mark_turn(root, state, "s", "Run the tests."))
            self.assertTrue(capture_allowed(state, "s"))
            # An unresolved outage can never admit a session that was not clean.
            taint_tool(state, "never-seen", {"command": "make check"}, None)
            self.assertFalse(capture_allowed(state, "never-seen"))


class ToolTaintTests(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)

    def clean_state(self):
        state = {}
        self.assertTrue(mark_turn(self._directory.name, state, "s", "Run the tests."))
        return state

    def test_read_tool_and_structural_arguments(self):
        tainted = (
            {"file_path": "packages/web/.env.local"},
            {"file_path": "src/credentials.json", "limit": 20},
            {"path": "deploy/keys/server.pem"},
            {"auth": "tea"},
            {"headers": {"Authorization": "tea"}},
            {"config": {"password": "cat"}},
            {"opts": [{"privateKey": "x"}]},
            {"opts": {"private_key": "x"}},
            {"x-api-key": "pear"},
            {"auth": {"user": "ann"}},
            {"credentials": {"id": 7}},
            {"pin": 1234},
            {"clientSecret": "pear"},
            {"command": "curl -u sample:mint example.invalid"},
            {"content": "const key = '" + "gh" + "p_" + "w" * 36 + "';"},
            {"values": list(range(2100))},
            {"payload": object()},
        )
        for arguments in tainted:
            with self.subTest(arguments=str(arguments)[:50]):
                state = self.clean_state()
                self.assertTrue(capture_allowed(state, "s"))
                taint_tool(state, "s", arguments)
                self.assertFalse(capture_allowed(state, "s"))
        allowed = (
            {"file_path": "packages/web/src/app.ts", "offset": 1, "limit": 40},
            {"pattern": "class Widget", "path": "packages/web", "output_mode": "content", "-n": True},
            {"command": "make check", "description": "Run the check", "timeout": 120000},
            {"file_path": "src/app.py", "old_string": "count = 1", "new_string": "count = 2"},
            {"author": "ann", "authenticated": "yes", "keyboard": "us", "max_tokens": 100, "token_usage": {"n": 5}},
            {"auth": "", "retries": None, "dry_run": False, "headers": {}},
            {"file_path": "src/ui/Receipt.tsx", "content": "export const total = (items) => items.length;\n"},
        )
        for arguments in allowed:
            with self.subTest(arguments=str(arguments)[:50]):
                state = self.clean_state()
                taint_tool(state, "s", arguments)
                self.assertTrue(capture_allowed(state, "s"))

    def test_read_pagination_metadata_is_not_a_dotenv_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            _tree(directory, {".env": "FLAG=0\nPAGE=200\n"})
            values = privacy.known_secret_values(directory)
            self.assertIn("0", values)
            for arguments in ({"file_path": "docs/formatter.md", "offset": 0, "limit": 200},
                              {"file_path": "docs/formatter.md", "limit": 200}):
                with self.subTest(arguments=arguments):
                    state = {}
                    self.assertTrue(mark_turn(self._directory.name, state, "s", "Run the tests."))
                    taint_tool(state, "s", arguments, values)
                    self.assertTrue(capture_allowed(state, "s"))
            for arguments in ({"file_path": "docs/formatter.md", "offset": 0.0},                              {"file_path": "docs/formatter.md", "offset": 0, "extra": 0},
                              {"file_path": "docs/formatter.md", "offset": "0"},
                              {"file_path": "packages/web/.env.local", "offset": 5},
                              {"file_path": "docs/formatter.md", "offset": 0, "limit": 200, "pin": 7},
                              {"count": 0}, {"limit": 0}, {"pin": 1234}):
                with self.subTest(arguments=arguments):
                    state = {}
                    self.assertTrue(mark_turn(self._directory.name, state, "s", "Run the tests."))
                    taint_tool(state, "s", arguments, values)
                    self.assertFalse(capture_allowed(state, "s"))

    def test_username_style_disclosures_in_prompts(self):
        state = {}
        for prompt in ("Connect with username mint", "Staging login: ann / mint", "Log in to staging as ann with mint"):
            with self.subTest(prompt=prompt):
                self.assertFalse(mark_turn(self._directory.name, state, "s", prompt))
        self.assertTrue(mark_turn(self._directory.name, state, "s", "Connect with the formatter."))

    def test_known_dotenv_literals_taint_without_persisting_them(self):
        state = self.clean_state()
        taint_tool(state, "s", {"new_string": "Use localization helpers"}, frozenset({"local"}))
        self.assertTrue(capture_allowed(state, "s"))
        taint_tool(state, "s", {"new_string": "Use local helpers", "file_path": "src/a.py"}, frozenset({"local"}))
        self.assertFalse(capture_allowed(state, "s"))
        self.assertNotIn("local", json.dumps(state))
        self.assertNotIn("a.py", json.dumps(state))
        # A session that was never clean is not turned clean by a harmless tool call.
        taint_tool(state, "s", {"command": "make check"})
        self.assertFalse(capture_allowed(state, "s"))


class PublicSettingTests(unittest.TestCase):
    PUBLIC = "APP_ENV=local\nAPP_DEBUG=true\nNODE_ENV=test\nDEBUG=0\nAPP_NAME=Laravel\n"
    PROMPTS = ("Set the flag to true.", "Run the test suite", "Use 0 retries", "Run it in local mode",
               "The default app name is Laravel.")

    def admitted(self, files, prompt):
        with tempfile.TemporaryDirectory() as directory:
            _tree(directory, files)
            return mark_turn(Path(directory), {}, "s", prompt)

    def test_public_conventional_settings_do_not_block_ordinary_prompts(self):
        for prompt in self.PROMPTS:
            with self.subTest(prompt=prompt):
                self.assertTrue(self.admitted({".env": self.PUBLIC}, prompt))
        # Another secret in the same file still blocks its own word only.
        files = {".env": self.PUBLIC + "DB_PASSWORD=thyme\n"}
        self.assertFalse(self.admitted(files, "The word is thyme."))
        self.assertTrue(self.admitted(files, "Set the flag to true."))

    def test_the_same_words_under_other_keys_still_block_prompts(self):
        for line, prompt in (
            ("DB_PASSWORD=test", "Run the test suite"), ("API_TOKEN=true", "Set the flag to true."),
            ("SESSION_SECRET=0", "Use 0 retries"), ("SITE_MODE=local", "Run it in local mode"),
            ("app_env=local", "Run it in local mode"), ("APP_ENV=LOCAL", "Run it in local mode"),
            ("APP_DEBUG=TRUE", "Set the flag to true."), ("DB_NAME=Laravel", "The default app name is Laravel."),
            ("APP_ENV=local OTHER=thyme", "Mirror local OTHER=thyme here"),
        ):
            with self.subTest(line=line):
                files = {".env": self.PUBLIC, ".env.local": line + "\n"}
                self.assertFalse(self.admitted(files, prompt))
        # Multiline and compound forms of a public key do not open an exemption.
        for text, prompt in (('APP_ENV="local\nthyme"\n', "Run it in local mode"),
                             ("APP_ENV=local; PIN=1\n", "Run it in local mode"),
                             ('APP_DEBUG="true" tail\n', "Set the flag to true.")):
            with self.subTest(text=text):
                self.assertFalse(self.admitted({".env": text}, prompt))

    def test_tool_and_output_screening_uses_the_same_turn_values(self):
        with tempfile.TemporaryDirectory() as directory:
            _tree(directory, {".env": self.PUBLIC})
            values = privacy.known_turn_values(directory)
            state = {}
            self.assertTrue(mark_turn(directory, state, "s", "Run the tests."))
            taint_tool(state, "s", {"command": "echo true test 0 local"}, values)
            self.assertTrue(capture_allowed(state, "s"))
        with tempfile.TemporaryDirectory() as directory:
            _tree(directory, {".env": self.PUBLIC + "SESSION_SECRET=test\n"})
            values = privacy.known_turn_values(directory)
            state = {}
            self.assertTrue(mark_turn(directory, state, "s", "Run the tests."))
            taint_tool(state, "s", {"command": "echo test"}, values)
            self.assertFalse(capture_allowed(state, "s"))

    def test_persistence_still_rejects_the_weak_literals(self):
        with tempfile.TemporaryDirectory() as directory:
            _tree(directory, {".env": self.PUBLIC, "ui/placeholder.txt": "x"})
            root = project_root(directory)
            full = privacy.known_secret_values(root)
            self.assertTrue({"local", "true", "test", "0", "Laravel"} <= full)
            self.assertFalse({"local", "true", "test", "0", "Laravel"} & privacy.known_turn_values(root))
            self.assertTrue(mark_turn(root, {}, "s", "Run the test suite in local mode with 0 retries."))
            for summary in ("Run the test suite before merging.", "Keep debug set to true.",
                            "Use the local database.", "Allow 0 retries.", "The sample app is Laravel."):
                with self.subTest(summary=summary), transaction(root) as state:
                    with self.assertRaises(LedgerError):
                        remember(root, state, {"topic": "setting", "summary": summary})
                    self.assertEqual([], state["rules"])
            with transaction(root) as state:
                remember(root, state, {"topic": "setting", "summary": "Keep the formatter enabled."})
                self.assertEqual(1, len(state["rules"]))

    def test_pending_command_candidate_with_a_weak_literal_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = {"version": 1, "rules": [], "failures": {}}
            self.assertEqual("", observe_command(root, state, "Bash", {"command": "npm test"}, root, "a", False))
            self.assertEqual(1, len(state["failures"]))  # control: no dotenv, a candidate is kept
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _tree(root, {".env": "APP_ENV=test\n", "ui/a.txt": "x"})
            state = {"version": 1, "rules": [], "failures": {}}
            self.assertEqual("", observe_command(root, state, "Bash", {"command": "npm test"}, root, "a", False))
            self.assertEqual({}, state["failures"])
            self.assertEqual("", observe_command(root, state, "Bash", {"command": "pnpm test"}, root, "a", True))
            self.assertEqual([], state["rules"])


if __name__ == "__main__":
    unittest.main()

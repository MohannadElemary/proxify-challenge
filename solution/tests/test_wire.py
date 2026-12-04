"""Wire-level tests: the real hook process and MCP server, driven over stdin/stdout.

Run: python3 -B -m unittest discover -s solution/tests
"""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPTS = PLUGIN / "scripts"
SERVER = "mcp__plugin_accord_accord__"
# Built at run time so no credential-shaped literal sits in the repository.
FAKE_TOKEN = "-".join(["sk", "ant", "Qx7" * 9])


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CLAUDE_"))}
    env.update(extra)
    return env


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, env=clean_env(),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Project:
    """A temporary git project with one source folder, driven like Claude Code drives Accord."""

    def __init__(self, test, use_git=True):
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "web" / "checkout").mkdir(parents=True)
        (self.root / "web" / "checkout" / "page.tsx").write_text("export {}\n")
        (self.root / "docs").mkdir()
        (self.root / "docs" / "guide.md").write_text("# Guide\n")
        if use_git:
            git(self.root, "init", "-q")
            git(self.root, "add", "-A")
        self.test = test
        self.printed = []  # Everything the hook said to Claude Code, to check nothing is echoed.

    def hook(self, event_name, session="session-a", raw=None, script=None, env=None, **fields):
        event = dict({"hook_event_name": event_name, "session_id": session, "cwd": str(self.root),
                      "transcript_path": "/nonexistent/transcript.jsonl"}, **fields)
        data = raw if raw is not None else json.dumps(event).encode()
        result = subprocess.run([sys.executable, "-B", str(script or SCRIPTS / "hooks.py")], input=data,
                                capture_output=True, timeout=60, env=clean_env(**(env or {})))
        self.test.assertEqual(result.returncode, 0)
        self.test.assertEqual(result.stderr, b"")
        self.printed.append(result.stdout.decode())
        if not result.stdout.strip():
            return None
        output = json.loads(result.stdout)
        self.test.assertEqual(output["hookSpecificOutput"]["hookEventName"], event_name)
        return output["hookSpecificOutput"]

    def context(self, event_name, **fields):
        output = self.hook(event_name, **fields)
        return output.get("additionalContext", "") if output else ""

    def prompt(self, text, session="session-a"):
        return self.context("UserPromptSubmit", session=session, prompt=text)

    def edit(self, path, session="session-a", tool_use_id="toolu_1", tool="Edit"):
        return self.hook("PreToolUse", session=session, tool_name=tool, tool_use_id=tool_use_id,
                         tool_input={"file_path": str(self.root / path), "old_string": "a", "new_string": "b"})

    def bash(self, command, ok, session="session-a", **result):
        if ok:
            response = dict({"stdout": "", "stderr": "", "interrupted": False}, **result)
            return self.context("PostToolUse", session=session, tool_name="Bash",
                                tool_input={"command": command}, tool_response=response)
        return self.hook("PostToolUseFailure", session=session, tool_name="Bash",
                         tool_input={"command": command}, error="Exit code 1", **result)

    def mcp(self, project_dir=None):
        server = Mcp(project_dir or self.root)
        self.test.addCleanup(server.close)
        return server

    def ledger_text(self):
        found = list(self.root.glob(".git/accord/memory.json")) + list(self.root.glob(".accord/memory.json"))
        return found[0].read_text() if found else ""

    def write_env(self, text):
        (self.root / ".env").write_text(text)

    def read_result(self, path, content, session="session-a", **file):
        return self.hook("PostToolUse", session=session, tool_name="Read",
                         tool_input={"file_path": str(self.root / path)},
                         tool_response={"type": "text", "file": dict(
                             {"filePath": str(self.root / path), "content": content, "numLines": 1,
                              "startLine": 1, "totalLines": 1}, **file)})

    def remember_denied(self, session="session-a", **extra):
        output = self.hook("PreToolUse", session=session, tool_name=SERVER + "remember",
                           tool_input=dict(FREEZE), tool_use_id="remember-1", **extra)
        return bool(output) and output["permissionDecision"] == "deny"


class Mcp:
    def __init__(self, project_dir):
        self.process = subprocess.Popen(
            [sys.executable, "-B", str(SCRIPTS / "accord_mcp.py")], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd="/", env=clean_env(CLAUDE_PROJECT_DIR=str(project_dir)))
        self.next_id = 0

    def send(self, message):
        line = message if isinstance(message, bytes) else json.dumps(message).encode()
        self.process.stdin.write(line + b"\n")
        self.process.stdin.flush()

    def receive(self):
        return json.loads(self.process.stdout.readline())

    def request(self, method, params=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        reply = self.receive()
        assert reply["id"] == self.next_id
        return reply

    def call(self, name, **arguments):
        return self.request("tools/call", {"name": name, "arguments": arguments})["result"]

    def close(self):
        self.process.stdin.close()
        self.process.wait(timeout=10)
        self.process.stdout.close()
        stderr = self.process.stderr.read()
        self.process.stderr.close()
        assert stderr == b"", stderr


FREEZE = {"topic": "checkout-freeze", "summary": "Leave the checkout page alone until the redesign is merged.",
          "reason": "The redesign rewrites it.", "scope": "web/checkout", "speaker": "Dana",
          "cues": ["checkout", "payment"], "guard": "edit"}


class HookWireTests(unittest.TestCase):
    def test_session_start_teaches_curation_without_dumping_rules(self):
        project = Project(self)
        self.assertFalse(project.mcp().call("remember", **FREEZE)["isError"])
        context = project.context("SessionStart", source="startup")
        self.assertIn(SERVER + "remember", context)
        self.assertIn("without saying \"remember\"", context)
        self.assertIn("1 active decision", context)
        self.assertNotIn("rewrites it", context)

    def test_prompt_recall_is_relevant_and_never_echoes_the_prompt(self):
        project = Project(self)
        project.mcp().call("remember", **FREEZE)
        context = project.prompt("Please tweak the checkout button colour, ticket zebra-marker")
        self.assertIn("Leave the checkout page alone", context)
        self.assertIn("Dana", context)
        self.assertIn("The redesign rewrites it.", context)
        self.assertNotIn("zebra-marker", context)
        unrelated = project.prompt("Fix the typo in the docs guide")
        self.assertIn(SERVER + "remember", unrelated)
        self.assertNotIn("checkout", unrelated)
        self.assertNotIn("zebra-marker", project.ledger_text())
        self.assertNotIn("session-a", project.ledger_text())

    def test_read_gets_path_scoped_rules_once_per_session(self):
        project = Project(self)
        project.mcp().call("remember", **dict(FREEZE, guard="", topic="checkout-style",
                                              summary="Checkout uses the shared form styles."))
        read = {"tool_name": "Read", "tool_input": {"file_path": str(project.root / "web/checkout/page.tsx")}}
        self.assertIn("shared form styles", project.context("PreToolUse", **read))
        self.assertIsNone(project.hook("PreToolUse", **read))
        self.assertIn("shared form styles", project.context("PreToolUse", session="session-b", **read))
        other = {"tool_name": "Read", "tool_input": {"file_path": str(project.root / "docs/guide.md")}}
        self.assertIsNone(project.hook("PreToolUse", session="session-c", **other))
        # After compaction the earlier context is gone, so the rule may appear again.
        project.hook("SessionStart", source="compact")
        self.assertIn("shared form styles", project.context("PreToolUse", **read))

    def test_here_uses_cwd_and_unrelated_sessions_do_not_receive_stale_notes(self):
        project = Project(self)
        project.mcp().call("remember", **FREEZE)
        inside = project.context("UserPromptSubmit", prompt="What can I change here?",
                                 cwd=str(project.root / "web" / "checkout"))
        outside = project.context("UserPromptSubmit", prompt="What can I change here?",
                                  cwd=str(project.root / "docs"))
        self.assertIn(FREEZE["reason"], inside)
        self.assertNotIn(FREEZE["reason"], outside)
        (project.root / "web" / "checkout").rename(project.root / "web" / "cart")
        startup = project.context("SessionStart", source="startup", cwd=str(project.root / "docs"))
        self.assertIn("changed anchor", startup)
        self.assertNotIn(FREEZE["summary"], startup)

    def test_edit_guard_warns_twice_then_denies(self):
        project = Project(self)
        project.mcp().call("remember", **FREEZE)
        first, second = project.edit("web/checkout/page.tsx", tool_use_id="t1"), \
            project.edit("web/checkout/page.tsx", tool_use_id="t2")
        for output, label in ((first, "1/2"), (second, "2/2")):
            self.assertNotIn("permissionDecision", output)
            self.assertIn(label, output["additionalContext"])
        third = project.edit("web/checkout/page.tsx", tool_use_id="t3", tool="Write")
        self.assertEqual(third["permissionDecision"], "deny")
        self.assertIn("Leave the checkout page alone", third["permissionDecisionReason"])
        self.assertIsNone(project.edit("docs/guide.md", tool_use_id="t4"))

    def test_paths_outside_the_worktree_are_ignored(self):
        project = Project(self)
        project.mcp().call("remember", **FREEZE)
        with tempfile.TemporaryDirectory() as elsewhere:
            target = Path(elsewhere) / "web" / "checkout" / "page.tsx"
            output = project.hook("PreToolUse", tool_name="Edit", tool_use_id="t1",
                                  tool_input={"file_path": str(target), "old_string": "a", "new_string": "b"})
        self.assertIsNone(output)

    def test_met_condition_ends_the_rule_and_says_so(self):
        project = Project(self)
        project.mcp().call("remember", **dict(FREEZE, until_kind="file_exists", until_value="redesign.done"))
        self.assertIn("1/2", project.edit("web/checkout/page.tsx")["additionalContext"])
        (project.root / "redesign.done").touch()
        context = project.context("SessionStart", source="startup")
        self.assertIn("reached their end condition", context)
        self.assertNotIn("Leave the checkout page alone", context)
        self.assertIsNone(project.edit("web/checkout/page.tsx", tool_use_id="t2"))
        listing = project.mcp().call("recall", include_inactive=True)["content"][0]["text"]
        self.assertIn("RETIRED", listing)

    def test_sensitive_turns_cannot_capture(self):
        project = Project(self)
        remember = {"tool_name": SERVER + "remember", "tool_input": dict(FREEZE), "tool_use_id": "t9"}
        # No prompt seen yet in this session: fail closed.
        self.assertEqual(project.hook("PreToolUse", **remember)["permissionDecision"], "deny")
        context = project.prompt(f"We deploy with {FAKE_TOKEN}, please keep using the shared formatter")
        self.assertIn("nothing from it will be kept", context)
        self.assertNotIn(FAKE_TOKEN, context)
        denied = project.hook("PreToolUse", **remember)
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertNotIn(FAKE_TOKEN, json.dumps(denied))
        project.prompt("We keep using the shared formatter because it keeps diffs small")
        self.assertIsNone(project.hook("PreToolUse", **remember))
        # Reading a dotenv file in the same turn revokes capture until the next prompt.
        project.hook("PreToolUse", tool_name="Read", tool_input={"file_path": str(project.root / ".env")})
        self.assertEqual(project.hook("PreToolUse", **remember)["permissionDecision"], "deny")
        self.assertNotIn(FAKE_TOKEN, project.ledger_text())

    def test_failed_then_fixed_command_is_learned_and_guarded(self):
        project = Project(self)
        project.prompt("Run the tests please")
        self.assertIsNone(project.bash("make test", ok=False))
        learned = project.bash("npm run test", ok=True)
        self.assertIn("learned a command repair", learned)
        self.assertIn("npm run test", learned)
        warning = project.hook("PreToolUse", tool_name="Bash", tool_use_id="t5", tool_input={"command": "make test"})
        self.assertIn("npm run test", warning["additionalContext"])
        self.assertNotIn("Exit code", project.ledger_text())

    def test_interrupts_background_runs_and_flagged_turns_teach_nothing(self):
        project = Project(self)
        project.prompt("Run the tests please")
        project.bash("make test", ok=False, is_interrupt=True)
        self.assertEqual(project.bash("npm run test", ok=True), "")
        project.bash("make test", ok=False)
        self.assertEqual(project.bash("npm run test", ok=True, backgroundTaskId="bg1"), "")
        self.assertEqual(project.bash("npm run test", ok=True, interrupted=True), "")
        project.prompt(f"Use {FAKE_TOKEN} for the tests")
        project.bash("make test", ok=False)
        self.assertEqual(project.bash("npm run test", ok=True), "")
        self.assertNotIn("observed", project.ledger_text())

    def test_accord_tools_get_no_guidance_back(self):
        project = Project(self)
        project.mcp().call("remember", **FREEZE)
        for tool in ("recall", "forget"):
            self.assertIsNone(project.hook("PreToolUse", tool_name=SERVER + tool, tool_input={"query": "checkout"}))

    def test_malformed_events_stay_silent(self):
        project = Project(self)
        for raw in (b"not json", b"[]", b"\xff\xfe", json.dumps({"hook_event_name": "Unknown"}).encode()):
            self.assertIsNone(project.hook("SessionStart", raw=raw))
        for event, fields in (("PreToolUse", {"tool_name": "Edit", "tool_input": FAKE_TOKEN}),
                              ("PreToolUse", {"tool_name": "Edit", "tool_input": {"file_path": ["x"]}}),
                              ("UserPromptSubmit", {"prompt": ["list"]}),
                              ("PostToolUse", {"tool_name": "Bash", "tool_input": {"command": "make test"}}),
                              ("PostToolUseFailure", {"tool_name": "Bash", "tool_input": {"command": 7}})):
            self.assertIsNone(project.hook(event, **fields))
        self.assertIsNone(project.hook("SessionStart", cwd="relative/path", source="startup"))


CANARY = "maple-orchard-lantern"  # A dotenv value that looks like nothing in particular.


class ToolResultWireTests(unittest.TestCase):
    """Tool results and tool input are screened before anything can be kept or learned."""

    def clean_project(self, env=True):
        project = Project(self)
        if env:
            project.write_env(f"DB_PASSWORD={CANARY}\nAPP_NAME=orchard\n")
        project.prompt("Run the tests please")
        self.assertFalse(project.remember_denied())
        return project

    def assert_nothing_echoed(self, project):
        self.assertNotIn(CANARY, "".join(project.printed))
        self.assertNotIn(CANARY, project.ledger_text())
        self.assertNotIn("session-a", project.ledger_text())

    def test_ordinary_tool_use_keeps_capture_and_failure_learning(self):
        project = self.clean_project()
        project.hook("PreToolUse", tool_name="Read", tool_input={"file_path": str(project.root / "docs/guide.md")})
        # A file name or protocol field that merely looks private is not content.
        project.read_result("docs/guide.md", "# Guide\n")
        project.read_result(".env.example", "APP_NAME=\n", numLines=1)
        project.hook("PostToolUse", tool_name="Grep", tool_input={"pattern": "Guide"},
                     tool_response={"mode": "files_with_matches", "numFiles": 1, "durationMs": 3,
                                    "filenames": [str(project.root / "secrets.md"), ".env.local"]})
        self.assertEqual(project.bash("ls", ok=True, stdout="docs\nweb\n", durationMs=4,
                                      persistedOutputPath="/tmp/token.txt"), "")
        self.assertFalse(project.remember_denied())
        project.bash("make test", ok=False)
        project.read_result("docs/guide.md", "# Guide\n")
        self.assertIn("learned a command repair", project.bash("npm run test", ok=True, stdout="2 passed"))
        self.assert_nothing_echoed(project)

    def test_known_literal_in_an_ordinary_result_revokes_capture(self):
        shown = {
            "bash": lambda p, s: p.bash("cat notes.txt", ok=True, session=s, stdout=f"token is {CANARY}\n"),
            "bash stderr": lambda p, s: p.bash("make", ok=True, session=s, stderr=f"warning {CANARY}"),
            "read": lambda p, s: p.read_result("docs/guide.md", f"# Guide\nuse {CANARY}\n", session=s),
            "grep": lambda p, s: p.hook("PostToolUse", session=s, tool_name="Grep", tool_input={"pattern": "x"},
                                        tool_response={"mode": "content", "content": f"docs/guide.md:2:{CANARY}"}),
            "failure": lambda p, s: p.hook("PostToolUseFailure", session=s, tool_name="Bash",
                                           tool_input={"command": "make"}, error=f"Exit code 2\n{CANARY}"),
        }
        for label, action in shown.items():
            with self.subTest(label):
                project = self.clean_project()
                action(project, "session-a")
                self.assertTrue(project.remember_denied(), label)
                self.assertTrue(project.remember_denied(session="session-a"), label)
                project.prompt("We keep the shared formatter because it keeps diffs small")  # A new turn is clean.
                self.assertFalse(project.remember_denied(), label)
                self.assert_nothing_echoed(project)

    def test_credential_shaped_result_revokes_capture_without_a_dotenv_file(self):
        project = self.clean_project(env=False)
        url = "://".join(["https", "ci:hunter22@example.invalid/x.git"])  # Built here: no literal in the repo.
        project.bash("git remote -v", ok=True, stdout=f"origin {url} (fetch)")
        self.assertTrue(project.remember_denied())
        self.assertNotIn("hunter22", "".join(project.printed) + project.ledger_text())
        project.prompt("Run the tests please")
        project.bash("make test", ok=True, stdout="a1b2c3d4e5f60718293a4b5c6d7e8f9012345678 passed 1700000000")
        self.assertFalse(project.remember_denied())  # Commit ids and timestamps are ordinary output.

    def test_unreadable_dotenv_revokes_a_clean_turn_before_any_tool_runs(self):
        project = self.clean_project(env=False)
        (project.root / ".env").write_text('API_KEY="never closed\n')
        read = {"tool_name": "Read", "tool_input": {"file_path": str(project.root / "docs/guide.md")}}
        self.assertIsNone(project.hook("PreToolUse", **read))
        self.assertTrue(project.remember_denied())
        project.prompt("Run the tests please")  # The next prompt cannot be vetted either.
        self.assertTrue(project.remember_denied())
        (project.root / ".env").write_text("APP_NAME=orchard\n")
        project.prompt("Run the tests please")
        self.assertFalse(project.remember_denied())

    def test_dotenv_that_turns_unreadable_after_a_result_revokes_too(self):
        project = self.clean_project(env=False)
        (project.root / ".env").write_text('API_KEY="never closed\n')
        project.read_result("docs/guide.md", "# Guide\n")
        self.assertTrue(project.remember_denied())

    def test_tainted_failure_is_never_resurrected_by_a_later_clean_turn(self):
        for label, leak in (("result", lambda p: p.read_result("docs/guide.md", CANARY)),
                            ("input", lambda p: p.hook("PreToolUse", tool_name="Read",
                                                       tool_input={"file_path": str(p.root / ".env")}))):
            with self.subTest(label):
                project = self.clean_project()
                project.bash("make test", ok=False)
                leak(project)
                project.prompt("Run the tests please")
                self.assertEqual(project.bash("npm run test", ok=True), "")
                self.assertEqual(json.loads(project.ledger_text()).get("failures"), {})
                self.assertNotIn("observed", project.ledger_text())
                self.assert_nothing_echoed(project)

    def test_failure_whose_own_output_leaks_is_not_remembered(self):
        project = self.clean_project()
        project.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": "make test"},
                     error=f"Exit code 1\n{CANARY}")
        project.prompt("Run the tests please")
        self.assertEqual(project.bash("npm run test", ok=True), "")
        self.assertNotIn("observed", project.ledger_text())
        self.assert_nothing_echoed(project)

    def test_unsupported_results_cannot_bridge_unrelated_commands(self):
        for label, result in (("background", {"backgroundTaskId": "bg1"}), ("interrupted", {"interrupted": True}),
                              ("error", {"is_error": True}), ("not an object", None)):
            with self.subTest(label):
                project = self.clean_project(env=False)
                project.bash("make test", ok=False)
                if result is None:
                    project.hook("PostToolUse", tool_name="Bash", tool_input={"command": "sleep 1"},
                                 tool_response="done")
                else:
                    project.bash("npm run lint", ok=True, **result)
                self.assertEqual(project.bash("npm run test", ok=True), "", label)
                self.assertNotIn("observed", project.ledger_text())
        project = self.clean_project(env=False)
        project.bash("make test", ok=False)
        project.bash("npm run lint", ok=False, is_interrupt=True)
        self.assertEqual(project.bash("npm run test", ok=True), "")
        self.assertNotIn("observed", project.ledger_text())

    def test_nothing_derived_from_results_is_persisted(self):
        project = self.clean_project()
        project.bash("make test", ok=False)
        project.read_result("docs/guide.md", f"line one\n{CANARY}\n")
        project.bash("npm run test", ok=True, stdout=CANARY)
        state = json.loads(project.ledger_text())
        self.assertLessEqual(set(state), {"version", "rules", "failures", "clean_turns", "shown", "written_guards"})
        self.assertEqual((state["rules"], state["failures"], state.get("shown", {})), ([], {}, {}))
        self.assertNotIn(CANARY, json.dumps(state))
        # Only a clean flag exists per session, and it is gone for the tainted turn.
        self.assertEqual(state.get("clean_turns", []), [])

    def test_clean_session_keeps_working_after_other_sessions_are_tainted(self):
        project = self.clean_project()
        project.prompt("Run the tests please", session="session-b")
        project.read_result("docs/guide.md", CANARY, session="session-b")
        self.assertTrue(project.remember_denied(session="session-b"))
        self.assertFalse(project.remember_denied(session="session-a"))


class InstructionFileWireTests(unittest.TestCase):
    """Credentials are refused on their way into instruction files, whatever the turn's state."""

    def project(self, tainted=False):
        project = Project(self)
        project.write_env(f"DB_PASSWORD={CANARY}\nPORT=8123\n")
        project.prompt("Run the tests please")
        if tainted:
            project.read_result("docs/guide.md", CANARY)
            self.assertTrue(project.remember_denied())
        return project

    def doc_edit(self, project, path, new, old="", tool="Edit", edits=None):
        target = str(project.root / path)
        if tool == "Write":
            fields = {"file_path": target, "content": new}
        elif tool == "MultiEdit":
            fields = {"file_path": target, "edits": edits or [{"old_string": old, "new_string": new}]}
        else:
            fields = {"file_path": target, "old_string": old, "new_string": new}
        return project.hook("PreToolUse", tool_name=tool, tool_use_id="doc-1", tool_input=fields)

    def assert_denied(self, output, label=""):
        self.assertIsNotNone(output, label)
        self.assertEqual(output["permissionDecision"], "deny", label)
        reason = output["permissionDecisionReason"]
        for leak in (CANARY, FAKE_TOKEN, "hunter2", "Qx7", str(PLUGIN)):
            self.assertNotIn(leak, reason, label)

    def assert_allowed(self, output, label=""):
        self.assertTrue(output is None or "permissionDecision" not in output, (label, output))

    def test_known_value_and_provider_credentials_are_refused_in_every_instruction_file(self):
        leaks = {"canary in plain prose": f"Staging login uses {CANARY} for the demo.",
                 "provider key": f"Deploy with {FAKE_TOKEN} from CI.",
                 "dotenv literal": "DB_PASSWORD=hunter2",
                 "exported literal": "export API_TOKEN='swordfish'",
                 "prose label": "The staging admin password is hunter2",
                 "colon label": "Password: Tr0ub4dor&3",
                 "bearer": "Authorization: " + " ".join(["Bearer", "abcdefghijklmnopqrstuvwxyz012345"]),
                 "url": "Clone from " + "://".join(["https", "ci:hunter22@example.invalid/x.git"])}
        for tainted in (False, True):
            project = self.project(tainted)
            for path in ("CLAUDE.md", "CLAUDE.local.md", "docs/CLAUDE.md", ".claude/rules/style.md",
                         ".claude/CLAUDE.md"):
                for label, text in leaks.items():
                    with self.subTest(tainted=tainted, path=path, label=label):
                        self.assert_denied(self.doc_edit(project, path, "# Notes\n" + text + "\n", tool="Write"), label)
            self.assert_denied(self.doc_edit(project, "CLAUDE.md", leaks["provider key"], old="# Notes"))
            self.assert_denied(self.doc_edit(project, "CLAUDE.md", "", tool="MultiEdit", edits=[
                {"old_string": "a", "new_string": "fine"},
                {"old_string": "b", "new_string": leaks["canary in plain prose"]}]))
            self.assertNotIn(CANARY, "".join(project.printed))
            self.assertNotIn(CANARY, project.ledger_text())
            self.assertFalse((project.root / "CLAUDE.md").exists())

    def test_ordinary_maintenance_is_not_refused(self):
        project = self.project()
        fine = ["Run `npm run test` before pushing; never commit passwords or API keys.",
                "Credentials live in the team vault, ask the lead for access.",
                "Set `API_KEY=$API_KEY` and `export TOKEN=${TOKEN}` before running the app.",
                "API_KEY = os.getenv(\"API_KEY\")  # read from the environment",
                "MAX_TOKENS=4096 and PASSWORD_MIN_LENGTH=12 are the defaults.",
                "token = process.env.GITHUB_TOKEN",
                "The password is required and the token is single-use.",
                "DB_PASSWORD=<your password here>",
                "Commit a1b2c3d4e5f60718293a4b5c6d7e8f9012345678 fixed the build on 1700000000.",
                "Use [orchard-lantern](docs/guide.md) for layout; the maple branch is for demos."]
        for text in fine:
            for tool in ("Edit", "Write", "MultiEdit"):
                with self.subTest(text=text, tool=tool):
                    self.assert_allowed(self.doc_edit(project, "CLAUDE.md", text, old="# Notes", tool=tool), text)
        # Secrets are refused only in instruction files; elsewhere this is the host's own decision.
        self.assert_allowed(self.doc_edit(project, "web/checkout/page.tsx", f"const k = '{FAKE_TOKEN}'"))
        self.assert_allowed(self.doc_edit(project, "README.md", "DB_PASSWORD=hunter2", tool="Write"))
        self.assert_allowed(self.doc_edit(project, "docs/guide.md", "DB_PASSWORD=hunter2", tool="Write"))

    def test_corrections_and_removals_pass_even_beside_an_existing_secret(self):
        project = self.project(tainted=True)
        leaked = f"- Staging login: {CANARY}"
        old = f"- Run npm tets\n{leaked}\n- Ship on Fridays"
        fixed = old.replace("tets", "test")
        # The adjacent line is corrected and the secret line is carried through untouched.
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", fixed, old=old))
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "", tool="MultiEdit",
                                          edits=[{"old_string": old, "new_string": fixed}]))
        (project.root / "CLAUDE.md").write_text(old + "\n")
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", fixed + "\n", tool="Write"))
        # Removal, including of the secret itself, is unambiguous.
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "- Run npm test\n- Ship on Fridays", old=old))
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "", old=leaked))
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "- Run npm test\n", tool="Write"))
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "", tool="Write"))
        # Rewriting the secret line itself is new text.
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", leaked + " (again)", old=old))

    def test_each_old_line_vouches_for_one_new_line_only(self):
        project = self.project(tainted=True)
        leaked = f"- Staging login: {CANARY}"
        old = f"- first\n{leaked}\n- last"
        # A duplicated credential-bearing line is new text, however the edit is shaped.
        duplicated = f"- first\n{leaked}\n{leaked}\n- last"
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", duplicated, old=old), "edit")
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", "", tool="MultiEdit",
                                         edits=[{"old_string": old, "new_string": duplicated}]), "multiedit")
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", f"{leaked}\n{leaked}\n", old=leaked), "again")
        (project.root / "CLAUDE.md").write_text(old + "\n")
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", duplicated + "\n", tool="Write"), "write")
        # Moved lines and an adjacent correction still pass: one old line covers one new line.
        moved = f"- last, fixed\n{leaked}\n- first"
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", moved, old=old), "moved")
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", moved + "\n", tool="Write"), "moved write")
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", leaked, old=f"{leaked}\n{leaked}"), "dedupe")

    def test_what_cannot_be_inspected_is_refused_except_removal(self):
        project = self.project()
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "plain text", old="x"))
        project.write_env('API_KEY="never closed\n')
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", "plain text", old="x"))
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "", old="a long secret line"))
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "", tool="Write"))
        project.write_env("PORT=8123\n")
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "plain text", old="x"))
        for fields in ({"new_string": ["list"]}, {"new_string": None}, {}):
            output = project.hook("PreToolUse", tool_name="Edit", tool_input=dict(
                {"file_path": str(project.root / "CLAUDE.md"), "old_string": "x"}, **fields))
            self.assert_denied(output, fields)
        for edits in ("text", [None], [{"old_string": "x"}], [{"old_string": "x", "new_string": 5}]):
            output = project.hook("PreToolUse", tool_name="MultiEdit",
                                  tool_input={"file_path": str(project.root / "CLAUDE.md"), "edits": edits})
            self.assert_denied(output, edits)
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", "word " * 100_000, tool="Write"))
        # An unreadable ledger must not switch the check off.
        (project.root / ".git" / "accord" / "memory.json").write_text("{not json")
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", f"key {FAKE_TOKEN}"))
        self.assert_allowed(self.doc_edit(project, "CLAUDE.md", "plain text", old="x"))

    def test_a_refused_edit_is_not_counted_by_an_edit_guard(self):
        project = self.project()
        project.mcp().call("remember", **dict(FREEZE, scope="CLAUDE.md", topic="doc-hold", cues=["notes"]))
        for _ in range(3):
            self.assert_denied(self.doc_edit(project, "CLAUDE.md", FAKE_TOKEN, tool="Write"))
        self.assertIn("1/2", self.doc_edit(project, "CLAUDE.md", "plain", tool="Write")["additionalContext"])

    def test_turns_ignore_public_settings_but_instruction_writes_stay_strict(self):
        project = Project(self)
        project.write_env("NODE_ENV=production\nDB_PASSWORD=" + CANARY + "\n")
        project.prompt("Run the tests please")
        project.read_result("docs/guide.md", "We deploy to production on Fridays.")
        self.assertFalse(project.remember_denied())  # Turn screening skips the plain public setting.
        # Persistent instructions use every dotenv literal, so the same word is refused there.
        self.assert_denied(self.doc_edit(project, "CLAUDE.md", "Deploy to production on Fridays."))

    def test_reading_an_instruction_file_is_untouched(self):
        project = self.project()
        read = project.hook("PreToolUse", tool_name="Read", tool_input={"file_path": str(project.root / "CLAUDE.md")})
        self.assertIsNone(read)


class FailureLessonWireTests(unittest.TestCase):
    """A code fix between a failed command and a later success is not a command swap."""

    def ready(self):
        project = Project(self)
        project.prompt("Run the tests please")
        project.bash("make test", ok=False)
        return project

    def edit_done(self, project, tool="Edit", session="session-a", **response):
        field = "notebook_path" if tool == "NotebookEdit" else "file_path"
        return project.hook("PostToolUse", session=session, tool_name=tool, tool_use_id="e1",
                            tool_input={field: str(project.root / "web/checkout/page.tsx")},
                            tool_response=response or {"filePath": "x", "success": True})

    def test_a_successful_edit_ends_the_pending_repair(self):
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            with self.subTest(tool):
                project = self.ready()
                self.assertIsNone(self.edit_done(project, tool))
                self.assertEqual(json.loads(project.ledger_text()).get("failures"), {})
                self.assertEqual(project.bash("npm run test", ok=True), "")
                self.assertNotIn("observed", project.ledger_text())

    def test_reads_and_failed_or_foreign_edits_leave_the_repair_alone(self):
        project = self.ready()
        project.read_result("docs/guide.md", "# Guide\n")
        project.hook("PostToolUse", tool_name="Grep", tool_input={"pattern": "x"}, tool_response={"content": "x"})
        self.edit_done(project, is_error=True)
        self.edit_done(project, error="no match")
        self.edit_done(project, session="other-session")
        self.assertEqual(len(json.loads(project.ledger_text())["failures"]), 1)
        self.assertIn("learned a command repair", project.bash("npm run test", ok=True))

    def test_an_edit_before_the_failure_does_not_block_learning(self):
        project = Project(self)
        project.prompt("Run the tests please")
        self.edit_done(project)
        project.bash("make test", ok=False)
        self.assertIn("learned a command repair", project.bash("npm run test", ok=True))

    def test_the_curator_asks_for_verified_lessons_only(self):
        context = Project(self).context("SessionStart", source="startup")
        self.assertIn('source "observed"', context)
        self.assertIn("never an assumed cause", context)

    def test_the_curator_and_nudge_keep_the_exact_literal_scope(self):
        project = Project(self)
        context = project.context("SessionStart", source="startup")
        for phrase in ("exact literal path", "brackets and group markers", "never widen it to the parent",
                       "folder-wide rule is right only when the user said so", "scope (and anchor)",
                       "same exact scope", "package manager name", "General conventions"):
            self.assertIn(phrase, context)
        nudge = project.prompt("Please keep the shop page [id] as it is")
        self.assertIn("exact literal path", nudge)
        self.assertIn("never its parent unless they said so", nudge)
        self.assertNotIn("[id]", nudge)


class SessionStartIdentityWireTests(unittest.TestCase):
    def test_start_names_ended_and_stale_decisions_without_their_content(self):
        project = Project(self)
        server = project.mcp()
        server.call("remember", **dict(FREEZE, until_kind="file_exists", until_value="redesign.done"))
        server.call("remember", **dict(FREEZE, topic="docs-hold", scope="docs/guide.md",
                                       summary="Keep the guide wording as is.", reason="Legal reviewed it.",
                                       cues=["guide"], guard=""))
        rules = {rule["topic"]: rule["id"] for rule in json.loads(project.ledger_text())["rules"]}
        (project.root / "redesign.done").touch()
        (project.root / "docs" / "guide.md").rename(project.root / "docs" / "manual.md")
        away = project.context("SessionStart", source="startup", cwd=str(project.root / "web"))
        self.assertIn(rules["checkout-freeze"], away)
        self.assertIn(rules["docs-hold"], away)
        self.assertIn("/accord:memory", away)
        for private in ("Keep the guide", "Legal reviewed", "Leave the checkout", "Dana", "docs/guide.md"):
            self.assertNotIn(private, away)
        # The scope is shown only to a session working where it applies.
        near = project.context("SessionStart", source="startup", cwd=str(project.root / "docs"))
        self.assertIn(f"{rules['docs-hold']} (docs/guide.md)", near)
        self.assertNotIn("Keep the guide", near)


class StaleReferenceWireTests(unittest.TestCase):
    """CLAUDE.md names a backticked file that Git history shows existed and is gone.

    These run the real hook against the real project.missing_historical_files.
    """

    def repository(self, also_gone=(), root_note=""):
        project = Project(self)
        for path in ("web/old-api.py", "legacy.cfg", "web/checkout/helper.ts", *also_gone):
            (project.root / path).parent.mkdir(parents=True, exist_ok=True)
            (project.root / path).write_text("x\n")
        (project.root / "CLAUDE.md").write_text(
            "Root notes: `web/old-api.py` and `legacy.cfg` once existed.\n" + root_note)
        (project.root / "web" / "CLAUDE.md").write_text(
            "Use `old-api.py` sparingly. Write results to `build/report.txt`. See `checkout/helper.ts`.\n"
            "```\n`fenced.cfg`\n```\nVersion `3.11`, library `Next.js`, home `~/x.py`, link `https://x.test/a.js`.\n")
        commit = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm"]
        git(project.root, "add", "-A")
        git(project.root, *commit, "init")
        for path in ("web/old-api.py", "legacy.cfg", *also_gone):
            (project.root / path).unlink()
        git(project.root, "add", "-A")
        git(project.root, *commit, "prune")
        return project

    def read(self, project, path, **fields):
        return project.context("PreToolUse", tool_name="Read", tool_use_id="r1",
                               tool_input={"file_path": str(project.root / path)}, **fields)

    def test_reading_a_document_names_gone_files_once_per_session(self):
        project = self.repository()
        context = self.read(project, "web/CLAUDE.md")
        self.assertIn("`old-api.py`", context)
        self.assertIn("web/CLAUDE.md", context)
        for quiet in ("build/report.txt", "checkout/helper.ts", "fenced.cfg", "3.11", "Next.js", "~/x.py", "a.js"):
            self.assertNotIn(quiet, context)  # Never existed, still exists, fenced or not a project file.
        self.assertEqual(self.read(project, "web/CLAUDE.md"), "")
        self.assertIn("`old-api.py`", self.read(project, "web/CLAUDE.md", session="another"))
        self.assertNotIn("old-api", project.ledger_text())
        self.assertNotIn("legacy.cfg", project.ledger_text())

    def test_working_in_the_folder_surfaces_only_what_relates_to_it(self):
        project = self.repository()
        self.assertIn("`old-api.py`", self.read(project, "web/checkout/page.tsx"))
        self.assertEqual(self.read(project, "docs/guide.md", session="docs"), "")
        self.assertNotIn("legacy.cfg", self.read(project, "web/checkout/page.tsx", session="deep"))
        rooted = self.read(project, "setup.py", session="top")
        self.assertIn("`legacy.cfg`", rooted)
        self.assertNotIn("old-api", rooted)

    def test_a_reference_that_exists_in_either_base_is_not_reported(self):
        project = self.repository()
        (project.root / "old-api.py").write_text("x\n")  # Present at the root, absent beside web/CLAUDE.md.
        self.assertNotIn("old-api", self.read(project, "web/CLAUDE.md"))

    def test_a_name_containing_a_known_secret_is_never_shown_or_digested(self):
        hidden = "ember-quartz-lattice"  # A dotenv value that also happens to be a file name.
        project = self.repository(also_gone=(f"docs/{hidden}.txt", f"{hidden}/notes.md"),
                                  root_note=f"See `docs/{hidden}.txt` and `{hidden}/notes.md`.\n")
        project.write_env(f"DB_PASSWORD={hidden}\n")
        context = self.read(project, "CLAUDE.md")
        self.assertIn("`legacy.cfg`", context)  # Other evidence in the same document still counts.
        self.assertIn("`web/old-api.py`", context)
        # A document that lives in a folder with the secret in its name is skipped as a whole.
        (project.root / hidden).mkdir(exist_ok=True)
        (project.root / hidden / "CLAUDE.md").write_text("Old helper: `gone.py` was removed.\n")
        (project.root / hidden / "gone.py").write_text("x\n")
        git(project.root, "add", "-A")
        git(project.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "more")
        (project.root / hidden / "gone.py").unlink()
        context = self.read(project, f"{hidden}/CLAUDE.md", session="other")
        self.assertEqual(context, "")
        self.assertNotIn(hidden, context + "".join(project.printed) + project.ledger_text())

    def test_a_reference_not_yet_proven_gone_is_not_marked_as_told(self):
        project = self.repository()
        (project.root / "web" / "CLAUDE.md").write_text("Report goes to `report.txt`.\n")
        self.assertEqual(self.read(project, "web/CLAUDE.md"), "")
        self.assertNotIn("shown", json.loads(project.ledger_text() or "{}"))
        # Once the file existed in history and is gone, the same reference is reported.
        (project.root / "web" / "report.txt").write_text("x\n")
        git(project.root, "add", "-A")
        git(project.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "report")
        (project.root / "web" / "report.txt").unlink()
        self.assertIn("`report.txt`", self.read(project, "web/CLAUDE.md"))

    def test_nothing_is_reported_without_history_or_for_other_tools(self):
        project = Project(self)
        (project.root / "CLAUDE.md").write_text("Output goes to `out/report.txt`; see `missing.cfg`.\n")
        self.assertEqual(self.read(project, "CLAUDE.md"), "")
        git(project.root, "add", "-A")
        self.assertEqual(self.read(project, "CLAUDE.md", session="staged"), "")
        project = self.repository()
        self.assertEqual(project.context("PreToolUse", tool_name="Bash", tool_input={"command": "ls"}), "")


class RecallScopeWireTests(unittest.TestCase):
    def test_session_started_in_a_nested_console_still_recalls_scoped_rules(self):
        project = Project(self)
        project.mcp().call("remember", **FREEZE)
        for name in ("web", "docs", "web/checkout", "web/checkout/deep"):
            (project.root / name).mkdir(exist_ok=True)
        for name in ("web", "docs", "web/checkout", "web/checkout/deep"):
            with self.subTest(name):
                cwd = str(project.root / name)
                named = project.context("UserPromptSubmit", session="named-" + name, cwd=cwd,
                                        prompt="Please tweak the checkout button colour")
                self.assertIn("Leave the checkout page alone", named)
                self.assertIn("Dana", named)
                self.assertEqual(named.count("Leave the checkout page alone"), 1)
        # The folder is only a hint: an unrelated question in an unrelated folder gets no rule.
        quiet = project.context("UserPromptSubmit", cwd=str(project.root / "docs"), prompt="What can I change here?")
        self.assertNotIn("checkout", quiet)
        # Inside the scoped folder the hint still finds the rule without any named cue.
        inside = project.context("UserPromptSubmit", session="here", cwd=str(project.root / "web/checkout"),
                                 prompt="What can I change here?")
        self.assertIn("Leave the checkout page alone", inside)

    def test_each_worktree_keeps_its_own_ledger(self):
        project = Project(self)
        git(project.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "init")
        linked = project.root.parent / (project.root.name + "-linked")
        git(project.root, "worktree", "add", "-q", str(linked), "-b", "side")
        self.addCleanup(shutil.rmtree, linked, True)
        project.mcp().call("remember", **FREEZE)
        (linked / "web" / "checkout" / "deep").mkdir(parents=True)
        self.assertIn("1 active decision", project.context("SessionStart", source="startup"))
        beside = project.context("SessionStart", source="startup", cwd=str(linked / "web" / "checkout" / "deep"))
        self.assertNotIn("active decision", beside)
        prompt = project.context("UserPromptSubmit", cwd=str(linked / "web"), prompt="tweak the checkout button")
        self.assertNotIn("Leave the checkout page alone", prompt)


class CaptureGateWireTests(unittest.TestCase):
    """Accord's own capture tool is denied whenever the check cannot say yes."""

    def clean(self):
        project = Project(self)
        project.prompt("We keep using the shared formatter because it keeps diffs small")
        self.assertFalse(project.remember_denied())
        return project

    def test_denied_when_the_event_is_malformed_or_incomplete(self):
        project = self.clean()
        # A clean turn is let through whatever the arguments look like: the server validates them.
        self.assertIsNone(project.hook("PreToolUse", tool_name=SERVER + "remember", tool_input="text"))
        # Anything else is denied, including a payload too malformed to say which turn it belongs to.
        for fields in ({"tool_input": "text"}, {"tool_input": None}, {"tool_input": [1]}, {}):
            output = project.hook("PreToolUse", session="never-prompted", tool_name=SERVER + "remember", **fields)
            self.assertEqual(output["permissionDecision"], "deny", fields)
        output = project.hook("PreToolUse", tool_name=SERVER + "remember", cwd="relative", tool_input={})
        self.assertEqual(output["permissionDecision"], "deny")
        output = project.hook("PreToolUse", session="", tool_name=SERVER + "remember", tool_input={})
        self.assertEqual(output["permissionDecision"], "deny")

    def test_denied_when_the_ledger_cannot_be_read(self):
        project = self.clean()
        (project.root / ".git" / "accord" / "memory.json").write_text("{not json")
        self.assertTrue(project.remember_denied())
        project.hook("PostToolUse", tool_name="Read", tool_input={}, tool_response={"content": "x"})

    def test_denied_when_the_event_cannot_be_parsed(self):
        project = self.clean()
        name = SERVER + "remember"
        nested = b'{"tool_name": "' + name.encode() + b'", "tool_input": ' + b"[" * 200000
        for raw in (nested, ('{"tool_name": "%s", "tool_input": {' % name).encode(), b"\xff" + name.encode()):
            output = project.hook("PreToolUse", raw=raw)
            self.assertEqual(output["permissionDecision"], "deny")
        self.assertIsNone(project.hook("PreToolUse", raw=b"[" * 200000))

    def test_denied_when_accord_cannot_start(self):
        project = self.clean()
        lonely = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, lonely, True)
        shutil.copy(SCRIPTS / "hooks.py", lonely / "hooks.py")
        self.assertTrue(project.remember_denied(script=lonely / "hooks.py"))
        self.assertIsNone(project.hook("UserPromptSubmit", script=lonely / "hooks.py", prompt="hello"))
        self.assertIsNone(project.hook("PostToolUse", script=lonely / "hooks.py", tool_name="Bash",
                                       tool_input={"command": "make test"}, tool_response={"interrupted": False}))

    def test_denied_when_the_ledger_lock_is_stuck(self):
        project = self.clean()
        descriptor = os.open(project.root / ".git" / "accord" / "lock", os.O_RDWR)
        self.addCleanup(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        started = time.monotonic()
        self.assertTrue(project.remember_denied(env={"ACCORD_GATE_SECONDS": "1"}))
        self.assertLess(time.monotonic() - started, 8)
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        self.assertFalse(project.remember_denied())


class McpWireTests(unittest.TestCase):
    def test_handshake_ping_and_tool_list(self):
        server = Project(self).mcp()
        init = server.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "test", "version": "1"}})["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertEqual(init["serverInfo"]["name"], "accord")
        self.assertIn("tools", init["capabilities"])
        server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(server.request("ping")["result"], {})
        tools = {tool["name"]: tool for tool in server.request("tools/list")["result"]["tools"]}
        self.assertEqual(set(tools), {"remember", "recall", "retire", "forget"})
        for tool in tools.values():
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertIn("without saying", tools["remember"]["description"])
        future = server.request("initialize", {"protocolVersion": "2099-01-01"})["result"]
        self.assertEqual(future["protocolVersion"], "2025-11-25")

    def test_protocol_errors(self):
        server = Project(self).mcp()
        server.send(b"{not json")
        self.assertEqual(server.receive(), {"jsonrpc": "2.0", "id": None,
                                            "error": {"code": -32700, "message": "Parse error"}})
        server.send({"id": 5, "method": "ping"})
        self.assertEqual(server.receive()["error"]["code"], -32600)
        self.assertEqual(server.request("resources/list")["error"]["code"], -32601)
        self.assertEqual(server.request("tools/call", {"name": "shell"})["error"]["code"], -32602)
        self.assertEqual(server.request("ping")["result"], {})

    def test_remember_recall_replace_forget(self):
        project = Project(self)
        server = project.mcp()
        kept = server.call("remember", **FREEZE)
        self.assertFalse(kept["isError"])
        text = kept["content"][0]["text"]
        self.assertIn("Dana", text)
        self.assertIn("guard: edit web/checkout", text)
        rule_id = text.split("[", 1)[1][:12]
        again = server.call("remember", **dict(FREEZE, summary="Leave the checkout page alone until Friday."))
        self.assertFalse(again["isError"])
        renamed = server.call("remember", **dict(FREEZE, topic="checkout-hold", replaces=rule_id,
                                                 summary="Checkout changes wait for the design review."))
        self.assertFalse(renamed["isError"])
        listing = server.call("recall")["content"][0]["text"]
        self.assertIn("1 decision(s)", listing)
        self.assertIn("design review", listing)
        self.assertNotIn("until Friday", listing)
        self.assertIn("design review", server.call("recall", paths=["web/checkout/page.tsx"])["content"][0]["text"])
        self.assertIn("No matching", server.call("recall", paths=["docs/guide.md"])["content"][0]["text"])
        self.assertEqual(server.call("forget", id=rule_id)["content"][0]["text"], "Forgot that decision.")
        self.assertIn("No decision has that id", server.call("forget", id=rule_id)["content"][0]["text"])

    def test_invalid_or_private_input_is_refused_without_echo(self):
        project = Project(self)
        server = project.mcp()
        cases = [
            dict(FREEZE, summary=f"Deploy with {FAKE_TOKEN} from now on."),
            dict(FREEZE, scope="../outside-project"),
            dict(FREEZE, scope=str(project.root / "web")),
            dict(FREEZE, reason="Ask ada.lovelace@example.invalid first."),
            dict(FREEZE, until_kind="date", until_value="someday-soon"),
            dict(FREEZE, unexpected_field="zebra-marker"),
            dict(FREEZE, cues="checkout"),
            {"summary": "No topic given"},
        ]
        for arguments in cases:
            result = server.call("remember", **arguments)
            self.assertTrue(result["isError"], arguments)
            text = result["content"][0]["text"]
            for value in (FAKE_TOKEN, "outside-project", str(project.root), "ada.lovelace", "someday", "zebra"):
                self.assertNotIn(value, text)
        self.assertTrue(server.request("tools/call", {"name": "remember", "arguments": "text"})["result"]["isError"])
        self.assertNotIn(FAKE_TOKEN, project.ledger_text())
        self.assertNotIn("1 decision", server.call("recall")["content"][0]["text"])

    def test_human_milestone_retires_guard_and_retains_provenance(self):
        project = Project(self)
        server = project.mcp()
        result = server.call("remember", **dict(FREEZE, until_kind="milestone",
                                                 until_value="print review approved"))
        self.assertFalse(result["isError"])
        rule_id = json.loads(project.ledger_text())["rules"][0]["id"]
        self.assertIn("1/2", project.edit("web/checkout/page.tsx")["additionalContext"])
        self.assertFalse(server.call("retire", id=rule_id)["isError"])
        self.assertIsNone(project.edit("web/checkout/page.tsx", tool_use_id="next"))
        listing = server.call("recall", paths=["web/checkout/page.tsx"], include_inactive=True)
        self.assertIn("RETIRED", listing["content"][0]["text"])
        self.assertIn("Dana", listing["content"][0]["text"])

    def test_storage_is_private_and_per_checkout(self):
        project = Project(self)
        project.mcp(project.root / "web").call("remember", **FREEZE)  # started in a subfolder
        ledger = project.root / ".git" / "accord" / "memory.json"
        self.assertTrue(ledger.is_file())
        self.assertEqual(ledger.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(ledger.stat().st_mode & 0o077, 0)
        plain = Project(self, use_git=False)
        plain.mcp().call("remember", **FREEZE)
        self.assertTrue((plain.root / ".accord" / "memory.json").is_file())


class ManifestTests(unittest.TestCase):
    def test_manifests_and_hook_wiring_match(self):
        plugin = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
        market = json.loads((PLUGIN.parent / ".claude-plugin" / "marketplace.json").read_text())
        entry = market["plugins"][0]
        self.assertEqual((market["name"], entry["name"], entry["source"]), ("accord", plugin["name"], "./solution"))
        self.assertEqual((entry["version"], entry["description"]), (plugin["version"], plugin["description"]))
        server_name = next(iter(plugin["mcpServers"]))
        self.assertEqual(SERVER, f"mcp__plugin_{plugin['name']}_{server_name}__")
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "UserPromptSubmit", "PreToolUse",
                                      "PostToolUse", "PostToolUseFailure"})
        self.assertIn(SERVER + "remember", hooks["PreToolUse"][0]["matcher"].split("|"))
        # Results that carry file or command content are screened, and a successful edit ends a
        # pending command repair; failures only come from Bash.
        self.assertEqual(set(hooks["PostToolUse"][0]["matcher"].split("|")),
                         {"Bash", "Read", "Grep", "Edit", "Write", "MultiEdit", "NotebookEdit"})
        self.assertEqual(hooks["PostToolUseFailure"][0]["matcher"], "Bash")
        for groups in hooks.values():
            for hook in groups[0]["hooks"]:
                self.assertEqual(hook["command"], 'python3 -B "${CLAUDE_PLUGIN_ROOT}/scripts/hooks.py"')


if __name__ == "__main__":
    unittest.main()

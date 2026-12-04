import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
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


if __name__ == "__main__":
    unittest.main()

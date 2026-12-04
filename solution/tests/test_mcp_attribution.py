"""MCP remember keeps who decided and why across an ordinary shape retry (synthetic fixtures only)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "accord_mcp.py"
ROUTE = "app/(shop)/[id]/page.tsx"


def session(root, calls):
    lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}})
             for i, (n, a) in enumerate(calls, 1)]
    env = dict(os.environ, CLAUDE_PROJECT_DIR=root)
    out = subprocess.run([sys.executable, "-B", str(SCRIPT)], input="\n".join(lines) + "\n", env=env,
                         capture_output=True, text=True, timeout=60, cwd=root).stdout
    return [json.loads(x)["result"] for x in out.splitlines()]


class AttributionTests(unittest.TestCase):
    def test_retry_keeps_speaker_reason_scope(self):
        good = {"topic": "checkout-freeze", "summary": "Leave the route alone until the redesign.",
                "cues": ["checkout"], "speaker": "store lead", "reason": "Holiday sales", "scope": ROUTE}
        with tempfile.TemporaryDirectory() as root:
            bad, ok, found, plain = session(root, [
                ("remember", dict(good, extra="x")), ("remember", good), ("recall", {"paths": [ROUTE]}),
                ("remember", {"topic": "plain-note", "summary": "Use the shared formatter.", "cues": ["format"]})])
            self.assertTrue(bad["isError"])
            text = bad["content"][0]["text"]
            self.assertIn("keep the speaker, reason, exact scope", text)
            self.assertNotIn("store lead", text)
            self.assertFalse(ok["isError"])
            self.assertFalse(plain["isError"])
            shown = found["content"][0]["text"]
            self.assertIn("store lead", shown)
            self.assertIn("Holiday sales", shown)
            self.assertIn("[id]", shown)
            self.assertIn("(store lead, ", shown)
            everything = session(root, [("recall", {})])[0]["content"][0]["text"]
            self.assertRegex(everything, r"Use the shared formatter\. \(user, ")

    def test_private_rejection_offers_no_retry(self):
        secret = "sk-" + "a1b2c3d4e5f6a7b8c9d0e1f2"
        with tempfile.TemporaryDirectory() as root:
            (res,) = session(root, [("remember", {"topic": "key-note", "summary": "Use key " + secret,
                                                  "cues": ["key"], "speaker": "store lead"})])
            text = res["content"][0]["text"]
            self.assertTrue(res["isError"])
            self.assertNotIn(secret, text)
            self.assertNotIn("store lead", text)
            self.assertNotIn("To retry", text)
            self.assertNotIn("try again", text)


if __name__ == "__main__":
    unittest.main()

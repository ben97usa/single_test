"""Characterization tests for v22.session.send_and_expect_prompt using a
FakeSession - proves TIMEOUT and EOF are turned into inline markers exactly
like V21's send_and_expect_prompt, without ever spawning a real process.
"""

import unittest

from fake_session import FakeSession
from v22 import session as v22session


class SendAndExpectPromptTests(unittest.TestCase):
    def test_normal_match_returns_before_text(self):
        child = FakeSession([{"kind": "match", "index": 0, "before": "some output", "after": "RScmCli# "}])
        result = v22session.send_and_expect_prompt(child, "show system info -i 1", r"RScmCli#\s*", 30)
        self.assertEqual(result, "some output")
        self.assertEqual(child.sent, ["show system info -i 1"])

    def test_timeout_appends_marker_and_keeps_partial_output(self):
        child = FakeSession([{"kind": "timeout", "before": "partial output"}])
        result = v22session.send_and_expect_prompt(child, "show system info -i 1", r"RScmCli#\s*", 5, "show system info")
        self.assertIn("partial output", result)
        self.assertIn("[TIMEOUT waiting for prompt after show system info]", result)

    def test_eof_appends_marker_and_keeps_partial_output(self):
        child = FakeSession([{"kind": "eof", "before": "partial output"}])
        result = v22session.send_and_expect_prompt(child, "cmd", r"RScmCli#\s*", 5)
        self.assertIn("partial output", result)
        self.assertIn("[EOF waiting for prompt after cmd]", result)


if __name__ == "__main__":
    unittest.main()

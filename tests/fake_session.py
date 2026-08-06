"""Scripted stand-in for pexpect.spawn, for offline state-machine tests.

Used to test v22.session/v22.diagnostics/v22.runner without ever touching a
real PXE/RM/HOST/BMC. Faithfully reproduces the two calling conventions V21
uses against pexpect.spawn.expect():

  1. TIMEOUT/EOF are NOT in the patterns list -> real pexpect raises the
     exception; FakeSession does the same.
  2. TIMEOUT/EOF (the class objects, by identity) ARE in the patterns list
     -> real pexpect returns that entry's index instead of raising;
     FakeSession does the same.
"""

from __future__ import annotations

from typing import Any, List, Sequence

from helpers import install_fake_pexpect

install_fake_pexpect()
import pexpect  # noqa: E402 - must follow install_fake_pexpect()


class FakeSession:
    """Replays a pre-scripted list of expect() outcomes.

    Each script step is one of:
      {"kind": "match", "index": int, "before": str, "after": str}
      {"kind": "timeout", "before": str}
      {"kind": "eof", "before": str}
    """

    def __init__(self, script: Sequence[dict]):
        self._script: List[dict] = list(script)
        self.sent: List[str] = []
        self.controls: List[str] = []
        self.before = ""
        self.after = ""
        self.closed = False
        self.close_force = None
        self.delaybeforesend = None
        self.logfile = None
        self.calls: List[dict] = []

    def sendline(self, text: str = "") -> None:
        self.sent.append(text)

    def sendcontrol(self, char: str) -> None:
        self.controls.append(char)

    def expect(self, patterns: Any, timeout: int = None) -> int:
        if not self._script:
            raise AssertionError(
                f"FakeSession script exhausted - test did not provide enough "
                f"steps for patterns={patterns!r}"
            )
        step = self._script.pop(0)
        self.calls.append({"patterns": patterns, "timeout": timeout})
        kind = step["kind"]

        if kind == "match":
            self.before = step.get("before", "")
            self.after = step.get("after", "")
            return step["index"]

        pattern_list = patterns if isinstance(patterns, (list, tuple)) else [patterns]

        if kind == "timeout":
            self.before = step.get("before", "")
            self.after = None
            if pexpect.TIMEOUT in pattern_list:
                return pattern_list.index(pexpect.TIMEOUT)
            raise pexpect.TIMEOUT(step.get("before", ""))

        if kind == "eof":
            self.before = step.get("before", "")
            self.after = None
            if pexpect.EOF in pattern_list:
                return pattern_list.index(pexpect.EOF)
            raise pexpect.EOF(step.get("before", ""))

        raise ValueError(f"Unknown FakeSession step kind: {kind!r}")

    def close(self, force: bool = False) -> None:
        self.closed = True
        self.close_force = force


class FakeSessionFactory:
    """Hands out pre-built FakeSession objects in the order spawn_bash is called.

    Monkeypatch v22.session.spawn_bash (or the module-level alias imported
    into diagnostics.py/runner.py) with an instance of this class.
    """

    def __init__(self, sessions: Sequence[FakeSession]):
        self._sessions: List[FakeSession] = list(sessions)
        self.spawn_calls: List[dict] = []

    def __call__(self, cmd: str, timeout: int = 30) -> FakeSession:
        self.spawn_calls.append({"cmd": cmd, "timeout": timeout})
        if not self._sessions:
            raise AssertionError(f"FakeSessionFactory exhausted - unexpected spawn_bash({cmd!r})")
        return self._sessions.pop(0)

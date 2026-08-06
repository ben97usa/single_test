"""Timeout-bounded pexpect session wrapper.

This is the ONLY module in the v22 package that imports pexpect at module
level (see docs/V22_IMPLEMENTATION_PLAN.md, "Why this split"). diagnostics.py
and runner.py import `pexpect` from here rather than importing it directly,
so the import guard below only needs to live in one place, and so tests can
monkeypatch a single choke point (`spawn_bash`) to inject a fake session
instead of touching real hardware.

Ported from single_test_runner.py (V21): same spawn arguments
(encoding="utf-8", codec_errors="ignore", delaybeforesend=0.25), same
send_and_expect_prompt behavior distinguishing pexpect.TIMEOUT from
pexpect.EOF.
"""

from __future__ import annotations

import sys

try:
    import pexpect
except Exception as exc:  # pragma: no cover
    print("ERROR: python3 module 'pexpect' is required.", file=sys.stderr)
    print("Try: python3 -m pip install --user pexpect", file=sys.stderr)
    print(f"Import error: {exc}", file=sys.stderr)
    sys.exit(2)


def spawn_bash(cmd: str, timeout: int = 30) -> "pexpect.spawn":
    """Spawn `/bin/bash -lc <cmd>`, the same way V21 starts jumpin/BMC sessions."""
    child = pexpect.spawn(
        "/bin/bash", ["-lc", cmd], encoding="utf-8", codec_errors="ignore", timeout=timeout
    )
    child.delaybeforesend = 0.25
    return child


def send_and_expect_prompt(child: "pexpect.spawn", command: str, prompt_re: str, timeout: int, log_note: str = "") -> str:
    child.sendline(command)
    try:
        child.expect(prompt_re, timeout=timeout)
        return child.before or ""
    except pexpect.TIMEOUT:
        return (child.before or "") + f"\n[TIMEOUT waiting for prompt after {log_note or command}]\n"
    except pexpect.EOF:
        return (child.before or "") + f"\n[EOF waiting for prompt after {log_note or command}]\n"

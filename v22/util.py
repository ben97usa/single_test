"""Small leaf-level utilities shared across the V22 package.

Ported verbatim from single_test_runner.py (V21). No pexpect dependency, and
no dependency on any other v22 module, so both cli.py (top-level) and
runner.py/diagnostics.py (lower-level) can import it without circularity.
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path
from typing import Optional


def now_stamp() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def safe_stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def progress(args: argparse.Namespace, msg: str) -> None:
    """Small live status line so the user can see the script is still running."""
    if getattr(args, "quiet", False):
        return
    attempt = str(getattr(args, "attempt_label", "") or "").strip()
    attempt_prefix = f"[{attempt}] " if attempt else ""
    print(f"[{dt.datetime.now().strftime('%H:%M:%S')}] {attempt_prefix}{msg}", flush=True)


def read_file_text(path: Optional[str]) -> str:
    if not path:
        return ""
    try:
        return Path(path).read_text(errors="ignore")
    except Exception:
        return ""

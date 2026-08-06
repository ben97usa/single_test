"""Test-only bootstrap for importing the V21 production module offline.

single_test_runner.py hard-exits at import time (sys.exit(2)) if the real
`pexpect` package is not installed, because it needs pexpect.spawn/TIMEOUT/EOF
at runtime for live rack sessions. Characterization tests in this Phase never
call spawn/expect - they only exercise pure parsing/mapping functions - so a
minimal in-memory stub satisfies the import guard without installing anything
and without touching single_test_runner.py.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
V21_MODULE_NAME = "single_test_runner"


def install_fake_pexpect() -> types.ModuleType:
    """Insert a stub 'pexpect' module into sys.modules if not already present.

    Real pexpect stays authoritative if it is actually installed; this stub
    only fills the gap on machines (like this dev box) that do not have it.
    """
    if "pexpect" in sys.modules:
        return sys.modules["pexpect"]

    fake = types.ModuleType("pexpect")

    class TIMEOUT(Exception):
        pass

    class EOF(Exception):
        pass

    class spawn:  # pragma: no cover - characterization tests never spawn
        def __init__(self, *_args, **_kwargs):
            raise NotImplementedError(
                "Characterization tests must not spawn real pexpect sessions"
            )

    fake.TIMEOUT = TIMEOUT
    fake.EOF = EOF
    fake.spawn = spawn
    sys.modules["pexpect"] = fake
    return fake


def ensure_repo_root_on_path() -> None:
    """Make both single_test_runner.py and the v22 package importable."""
    repo_root_str = str(REPO_ROOT)
    if repo_root_str not in sys.path:
        sys.path.insert(0, repo_root_str)


ensure_repo_root_on_path()


def load_v21():
    """Import (or return the already-imported) V21 production module."""
    install_fake_pexpect()
    ensure_repo_root_on_path()
    if V21_MODULE_NAME in sys.modules:
        return sys.modules[V21_MODULE_NAME]
    return importlib.import_module(V21_MODULE_NAME)

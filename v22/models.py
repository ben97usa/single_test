"""Typed models and constants shared across the V22 package.

Ported from single_test_runner.py (V21) without behavior changes: same
physical rack sets, same NodePlan fields. See CLAUDE.md section 4, "Location
and PXE mapping," for the invariants these values encode.

This module has no pexpect dependency so it can be imported and tested on
any machine, including one without pexpect installed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PXE58_PHYSICAL_RACKS = {1, 3, 5, 7, 9, 11, 13, 15}
PXE50_PHYSICAL_RACKS = {21, 23, 25, 27, 29, 31, 33, 35}

# Console prompt / marker regexes (CLAUDE.md section 4, "Console state
# machine"). Do not narrow these without captured logs proving a new pattern.
ROOT_PROMPT_RE = r"root@quanta(?::[^#\r\n]*)?#\s*"
RSCM_PROMPT_RE = r"RScmCli#\s*"
MENU_PROMPT_RE = r"Please index of test item.*:"
MENU_ITEM_RE = re.compile(r"\((\d{1,3})\)\s+([A-Za-z0-9_]+)")
BMC_PROMPT_RE = r"(?:root|admin)@[^#\r\n]*#\s*|bash-[0-9.]+#\s*"
BMC_USER_PROMPT_RE = r"[A-Za-z0-9_.-]+@[^$#\r\n]*\$\s*"

# Technician-facing action strings (CLAUDE.md section 4, "Result contract").
BLUE_RED_ACTION = "Reseat sideband cable PDB - both Bianca, PDB-SWB, SWB-HMC, Replace SCM CARD"
MISSING_6_8_ACTION = "Missing cable 6-8; Reseat MCIO from SWB to Primary Bianca"
GP_RISER_ACTION = "Reseat GP / GP riser"

# Results that are safe/useful to retry once after a parallel pass.
# PASS, SKIP_RUNIN, BMC A1/S15, and confirmed Shell PCI diagnoses are not
# retried automatically because they are already actionable outcomes.
PARALLEL_RETRYABLE_RESULTS = {
    "FAIL",
    "NO_TEST_NAME",
    "MENU_TIMEOUT",
    "MENU_MAP_FAIL",
    "TIMEOUT",
    "UNKNOWN",
    "EXCEPTION",
    "SPAWN_FAIL",
    "JUMPIN_TIMEOUT",
    "JUMPIN_EOF",
    "HOST_FAIL",
    "BLUE_RED",
    "BMC_REG_FAIL",
    "SHELL_PCI_FAIL",
}


@dataclass
class NodePlan:
    location: str             # Q03116, Q04101, etc.
    virtual_rack: int         # 3, 4, 23, 24, etc.
    uut_slot: int              # 1-18 from Qxx101-Qxx118
    physical_rack: int        # even rack maps to previous odd rack
    physical_slot: int        # odd rack 1-18, even rack 31-48
    pxe_group: str            # PXE50 or PXE58


@dataclass
class RunResult:
    timestamp: str
    pxe_host: str
    pxe_group: str
    rm: int
    location: str
    physical_rack: str
    physical_slot: int
    sn: str
    mbsn: str
    test_name: str
    test_index: str
    result: str
    fail_message: str
    action: str
    log_file: str

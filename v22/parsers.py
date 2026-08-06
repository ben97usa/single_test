"""Log parsing, menu mapping, result classification, UEFI PCI diagnosis, and
BMC A1 register parsing.

Ported from single_test_runner.py (V21) verbatim: same regexes, same
precedence rules, same classification outcomes (CLAUDE.md section 4,
"Failed-test discovery and menu mapping" and "Result contract"). Behavior
must match V21 exactly - see tests/test_v21_v22_parsers_parity.py.

No pexpect dependency: pure text in, typed value out.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from v22.models import MENU_ITEM_RE, GP_RISER_ACTION, MISSING_6_8_ACTION


def extract_failed_test(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Return (failed_test_name, old_index_hint).

    V18/V19 fix a false match where timestamped messages such as
    ``ERROR:2026-07-11 ...`` were interpreted as test name ``2026``.

    Rules:
    - A valid test item must start with a letter/underscore and contain an
      underscore, for example ``pcie_gp_fw_chk`` or ``uut_reboot``.
    - Prefer explicit ``FAIL: test_name`` / ``ERROR: test_name`` lines.
    - Also support AssertionError and "failed with code" formats.
    - If only [START]/[END] plus [FAIL]/FAILED is available, use the closest
      START/END marker before the failure.
    """
    if not text:
        return None, None

    clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
    valid_token = r"[A-Za-z_][A-Za-z0-9_]*"

    def valid_name(name: str) -> bool:
        return bool(re.fullmatch(valid_token, name or "")) and "_" in name

    # Track START/END markers with position, index, and test name.
    markers: List[Tuple[int, str, str, str]] = []
    for m in re.finditer(rf"\[(START|END)\]\s*(\d{{1,3}})\s*-\s*({valid_token})", clean):
        name = m.group(3)
        if valid_name(name):
            markers.append((m.start(), m.group(1), m.group(2), name))

    fail_matches: List[Tuple[int, str]] = []

    # Explicit unittest/pytest summary lines. The line ending anchor prevents
    # ERROR:2026-... timestamp messages from becoming a test name.
    explicit_re = re.compile(
        rf"(?m)(?:^|\|\s*)(?:FAIL|ERROR):\s*({valid_token})\s*$"
    )
    for m in explicit_re.finditer(clean):
        name = m.group(1)
        if valid_name(name):
            fail_matches.append((m.start(1), name))

    for m in re.finditer(rf"AssertionError:\s*({valid_token})\s+failed\b", clean):
        name = m.group(1)
        if valid_name(name):
            fail_matches.append((m.start(1), name))

    for m in re.finditer(rf"\b({valid_token})\s+failed\s+with\s+code\s+\d+", clean):
        name = m.group(1)
        if valid_name(name):
            fail_matches.append((m.start(1), name))

    # Fallback for logs such as:
    #   [END] 9 - pcie_gp_fw_chk
    #   FAILED (errors=1)
    # or [START] ... followed by [FAIL] without a FAIL: test_name line.
    if not fail_matches:
        failure_re = r"\[FAIL\]|FAILED\s*\((?:failures|errors)=\d+\)|AssertionError:"
        failure_positions = [m.start() for m in re.finditer(failure_re, clean)]
        if failure_positions and markers:
            fail_pos = failure_positions[-1]
            before = [mk for mk in markers if mk[0] <= fail_pos]
            if before:
                _, _, idx, name = before[-1]
                return name, idx

    if not fail_matches:
        return None, None

    fail_matches.sort(key=lambda x: x[0])
    fail_pos, name = fail_matches[-1]

    old_index = None
    same_before = [mk for mk in markers if mk[3] == name and mk[0] <= fail_pos + 500]
    if same_before:
        old_index = same_before[-1][2]

    # Use a nearby marker only when it is reasonably close. This avoids using
    # an unrelated old test index from a much earlier section of a long log.
    if old_index is None:
        nearby = [mk for mk in markers if 0 <= fail_pos - mk[0] <= 3000]
        if nearby:
            old_index = nearby[-1][2]

    return name, old_index


def parse_menu(menu_text: str) -> Dict[str, List[str]]:
    menu: Dict[str, List[str]] = {}
    for idx, name in MENU_ITEM_RE.findall(menu_text or ""):
        menu.setdefault(name, [])
        if idx not in menu[name]:
            menu[name].append(idx)
    return menu


def choose_test_index(menu: Dict[str, List[str]], test_name: str, old_index_hint: Optional[str]) -> Tuple[Optional[str], str]:
    indexes = menu.get(test_name, [])
    if not indexes:
        return None, f"Test name '{test_name}' not found in current single-test menu"
    if old_index_hint and old_index_hint in indexes:
        return old_index_hint, "OK"
    if len(indexes) == 1:
        return indexes[0], "OK"

    # Some packages show the same test more than once, for example bmc_sdr_chk
    # can be shown as both (03) and (42). If the old log did not provide a
    # usable index hint, choose the highest index instead of failing the unit
    # as MENU_MAP_FAIL. This matches the later FAT block in the menu and avoids
    # getting stuck on duplicate names. The full log still records the warning.
    try:
        highest = sorted(indexes, key=lambda x: int(x))[-1]
    except Exception:
        highest = indexes[-1]
    return highest, f"DUPLICATE_USED_HIGHEST indexes={indexes}"


def parse_sn_from_system_info(text: str) -> str:
    # show system info usually prints SerialNumber: P... or Serial Number: P...
    patterns = [
        r"\bSerialNumber\s*:\s*([A-Za-z0-9_-]+)",
        r"\bSerial Number\s*:\s*([A-Za-z0-9_-]+)",
        r"\bCSN\s*[:=]\s*'?([A-Za-z0-9_-]+)'?",
        r"\bQCISN\s*[:=]\s*'?([A-Za-z0-9_-]+)'?",
    ]
    for pat in patterns:
        m = re.search(pat, text or "")
        if m:
            return m.group(1)
    return "UNKNOWN_SN"


def parse_sf_value(text: str, key: str) -> str:
    # Matches both dict style 'QCISN': 'P...' and simple KEY=value
    pats = [
        rf"'{re.escape(key)}'\s*:\s*'([^']+)'",
        rf'"{re.escape(key)}"\s*:\s*"([^"]+)"',
        rf"\b{re.escape(key)}\s*[=:]\s*([A-Za-z0-9_.-]+)",
    ]
    for pat in pats:
        m = re.search(pat, text or "")
        if m:
            return m.group(1)
    return ""


def clean_one_line(text: str, limit: int = 220) -> str:
    s = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text or "")
    s = re.sub(r"\s+", " ", s).strip()
    if limit and len(s) > limit:
        s = s[: limit - 3] + "..."
    return s


def clean_full_line(text: str) -> str:
    """Return one complete terminal line without truncating its message."""
    return clean_one_line(text, limit=0)


def extract_full_fail_line(text: str) -> str:
    """Return the complete, most useful ``[FAIL]...`` line from captured output.

    Test logs may later print an overall line such as ``===T6T FAT test FAIL===``.
    Prefer the detailed hardware/test failure line when both are present.
    Everything before ``[FAIL]`` (timestamps/DEBUG prefixes) is removed so the
    terminal and Excel output start exactly at the failure marker.
    """
    lines: List[str] = []
    for raw in (text or "").splitlines():
        pos = raw.find("[FAIL]")
        if pos < 0:
            continue
        line = clean_full_line(raw[pos:])
        if line and line not in lines:
            lines.append(line)

    if not lines:
        return ""

    detailed = [
        line for line in lines
        if not re.search(r"===.*\b(?:PRETEST|OOB|FAT|FDT|FRO|FFT|T6T)\b.*test FAIL===", line, re.I)
    ]
    return detailed[0] if detailed else lines[0]


def print_full_fail_line(line: str) -> None:
    """Print one exact FAIL line immediately and flush the terminal."""
    line = extract_full_fail_line(line) or clean_full_line(line)
    if line:
        print(line, flush=True)


def extract_result(run_text: str) -> Tuple[str, str, str]:
    """Return result, fail_message, action.

    - Detect normal failures: [FAIL], AssertionError, FAILED(failures=N).
    - Detect unittest errors too: ERROR: test_name and FAILED(errors=N).
    - [END] only means the test function ended. It is NOT a failure by itself,
      because passing tests also print [END]. The lines after [END] decide PASS/FAIL.
    """
    text = run_text or ""

    fail_patterns = (
        "[FAIL]",
        "AssertionError:",
        "FAILED (failures=",
        "FAILED (errors=",
    )

    # A full bracketed FAIL line is the preferred user-facing failure detail.
    # Do not truncate it; this exact line is copied into the final Excel row.
    fail_line = extract_full_fail_line(text)
    if not fail_line:
        for line in text.splitlines():
            stripped = line.strip()
            if any(token in stripped for token in fail_patterns) or re.search(r"ERROR:\s*[A-Za-z0-9_]+", stripped):
                fail_line = clean_full_line(stripped)
                break

    has_error_line = re.search(r"ERROR:\s*[A-Za-z0-9_]+", text) is not None
    has_failed_summary = re.search(r"FAILED \((?:failures|errors)=\d+\)", text) is not None

    if "[FAIL]" in text or "AssertionError:" in text or has_error_line or has_failed_summary:
        return "FAIL", clean_full_line(fail_line or "Single test ended with ERROR/FAILED"), "TE next action / send to debug"

    # Avoid treating sub-test PASS lines as final PASS unless there is no failure.
    if "[PASS]" in text or re.search(r"\bPASS(?:ED)?\b", text) or re.search(r"(?m)^OK\s*$", text):
        return "PASS", "", "Move to testing / TO reroute AO"

    if "TIMEOUT" in text:
        return "TIMEOUT", "Single test timeout", "TE check HOST or rerun manually"

    if re.search(r"\[END\]\s*\d+\s*-\s*[A-Za-z0-9_]+", text):
        return "UNKNOWN", "[END] detected but no final PASS/FAIL/ERROR summary found", "TE review log"

    return "UNKNOWN", "No PASS/FAIL detected", "TE review log"


def parse_uefi_pci_entries(text: str) -> List[Tuple[str, str, str, str]]:
    """Parse UEFI Shell `pci` output into (Seg, Bus, Dev, Func) entries.

    Example entry line:
        06   00   00    00 ==> Bridge Device - PCI/PCI bridge
    """
    clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text or "")
    entries: List[Tuple[str, str, str, str]] = []
    for line in clean.splitlines():
        m = re.match(r"^\s*([0-9A-Fa-f]{2})\s+([0-9A-Fa-f]{2})\s+([0-9A-Fa-f]{2})\s+([0-9A-Fa-f]{2})\s+==>", line)
        if m:
            entries.append(tuple(x.upper() for x in m.groups()))
    return entries


def _direct_seg_jump(entries: List[Tuple[str, str, str, str]], start_seg: str, next_seg: str) -> bool:
    """Return True when start_seg 00:00.0 is followed directly by next_seg 00:00.0.

    This means there are no child/device entries under start_seg before the next
    major segment appears. User debug mapping:
      06 -> 08 direct jump = Missing cable 6-8 / reseat MCIO SWB to Primary Bianca
      16 -> 18 direct jump = GP / GP riser path issue
    """
    start_seg = start_seg.upper()
    next_seg = next_seg.upper()
    for i, e in enumerate(entries):
        if e == (start_seg, "00", "00", "00"):
            j = i + 1
            has_same_seg_child = False
            while j < len(entries) and entries[j][0] == start_seg:
                has_same_seg_child = True
                j += 1
            if j < len(entries):
                return (not has_same_seg_child) and entries[j] == (next_seg, "00", "00", "00")
            return False
    return False


def analyze_uefi_shell_pci(pci_text: str) -> Tuple[str, str, str]:
    """Analyze UEFI Shell pci output for known stuck-in-Shell patterns."""
    entries = parse_uefi_pci_entries(pci_text)
    if not entries:
        return "SHELL_PCI_FAIL", "Cannot parse UEFI Shell pci output", "TE check manually"

    if _direct_seg_jump(entries, "06", "08"):
        return "MISSING_6_8", "Missing cable 6-8", MISSING_6_8_ACTION

    if _direct_seg_jump(entries, "16", "18"):
        return "GP_RISER", "16 to 18 direct jump / GP riser path", GP_RISER_ACTION

    return "SHELL_PCI_OK", "Shell> PCI checked; no missing 6-8 or GP riser pattern found", "TE check manually"


def parse_a1_register(text: str) -> str:
    """Parse A1 register from BMC 2200 output.

    Handles:
      __A1_VALUE__ 0x0f
      __A1_BEGIN__ ... 0x0f ... __A1_END__
      i2cdump row a0: where byte offset +1 is A1.
    """
    clean = text or ""
    clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", clean)

    m = re.search(r"__A1_VALUE__\s*(?:0x)?([0-9A-Fa-f]{2})", clean)
    if m:
        return m.group(1).lower()

    block = clean
    m = re.search(r"__A1_BEGIN__(.*?)__A1_END__", clean, flags=re.S)
    if m:
        block = m.group(1)

    # i2cget output often prints one line: 0x0f
    for line in block.splitlines():
        s = line.strip()
        m = re.fullmatch(r"(?:0x)?([0-9A-Fa-f]{2})", s)
        if m:
            return m.group(1).lower()

    # i2cdump row a0: a0: <A0> <A1> <A2> ...
    for line in block.splitlines():
        if re.match(r"^\s*a0\s*:", line, flags=re.I):
            vals = re.findall(r"\b[0-9A-Fa-f]{2}\b", line.split(":", 1)[1])
            if len(vals) >= 2:
                return vals[1].lower()
    return ""

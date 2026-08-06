"""Location ID normalization and rack/slot/PXE mapping.

Ported from single_test_runner.py (V21) verbatim: same regexes, same error
messages, same odd/even and PXE58/PXE50 mapping rules (CLAUDE.md section 4,
"Location and PXE mapping"). Behavior must match V21 exactly - see
tests/test_v21_v22_parity.py for the side-by-side compatibility contract.

No pexpect dependency: this module is pure text/int in, typed value out, so
it can be unit-tested on any machine.
"""

from __future__ import annotations

import re
import socket
from typing import List

from v22.models import PXE50_PHYSICAL_RACKS, PXE58_PHYSICAL_RACKS, NodePlan


def normalize_location(text: str) -> str:
    s = text.strip().upper()
    if not s.startswith("Q"):
        s = "Q" + s
    return s


def parse_location(text: str) -> NodePlan:
    loc = normalize_location(text)
    m = re.fullmatch(r"Q(\d{2})1(\d{2})", loc)
    if not m:
        raise ValueError(f"Invalid location '{text}'. Expected format like Q03116 or Q04101")

    virtual_rack = int(m.group(1))
    uut_slot = int(m.group(2))
    if not 1 <= uut_slot <= 18:
        raise ValueError(f"Invalid UUT slot in '{text}'. Expected Qxx101-Qxx118")

    if virtual_rack % 2 == 0:
        physical_rack = virtual_rack - 1
        physical_slot = 30 + uut_slot
    else:
        physical_rack = virtual_rack
        physical_slot = uut_slot

    if physical_rack in PXE58_PHYSICAL_RACKS:
        pxe_group = "PXE58"
    elif physical_rack in PXE50_PHYSICAL_RACKS:
        pxe_group = "PXE50"
    else:
        raise ValueError(f"Rack Q{virtual_rack:02d} maps to unsupported physical rack Q{physical_rack:02d}")

    return NodePlan(
        location=loc,
        virtual_rack=virtual_rack,
        uut_slot=uut_slot,
        physical_rack=physical_rack,
        physical_slot=physical_slot,
        pxe_group=pxe_group,
    )


def parse_range_list(text: str, min_v: int = 1, max_v: int = 18) -> List[int]:
    out: List[int] = []
    for part in text.split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            a, b = part.split('-', 1)
            start, end = int(a), int(b)
            step = 1 if start <= end else -1
            out.extend(range(start, end + step, step))
        else:
            out.append(int(part))
    seen: List[int] = []
    for x in out:
        if not min_v <= x <= max_v:
            raise ValueError(f"Slot {x} out of range {min_v}-{max_v}")
        if x not in seen:
            seen.append(x)
    return seen


def parse_rack_slot_spec(text: str) -> List[int]:
    """Parse rack slot input for option 3/4.

    Supports:
      - 1-18              => normal odd/selected virtual rack slots
      - 31,33,35,36      => physical paired rack slots, example Q10 = Q09 physical 31/33/35/36
      - 1-18,31,33       => mix one physical rack plus selected paired slots
      - all              => 1-18 and 31-48

    Valid physical slots are 1-18 and 31-48 only.
    """
    spec = (text or "1-18").strip().lower()
    if spec in {"all", "a", "*"}:
        return list(range(1, 19)) + list(range(31, 49))
    slots = parse_range_list(spec, 1, 48)
    bad = [s for s in slots if not (1 <= s <= 18 or 31 <= s <= 48)]
    if bad:
        raise ValueError(f"Invalid physical slot(s) {bad}. Valid slots are 1-18 and 31-48 only.")
    return slots


def build_rack_locations(rack_text: str, uut_slots: str, include_pair: bool) -> List[str]:
    """Build Qxx locations for rack mode.

    Backward compatible:
      --rack Q09 --uut-slots 1-18        => Q09101-Q09118
      --rack Q09 --pair --uut-slots 1-18 => Q09101-Q09118 + Q10101-Q10118
      --rack Q10 --uut-slots 1-18        => Q10101-Q10118

    Additional behavior:
      --rack Q09 --uut-slots 1-18,31,33,35,36 => Q09 slots 1-18 plus Q10 slots 1,3,5,6
      --rack Q09 --uut-slots all              => Q09 slots 1-18 plus Q10 slots 1-18
    """
    rack_text = normalize_location(rack_text)
    m = re.fullmatch(r"Q(\d{2})", rack_text)
    if not m:
        raise ValueError("--rack must look like Q03, Q04, Q09, Q10, Q23, Q24, etc.")
    rack = int(m.group(1))
    slots = parse_rack_slot_spec(uut_slots)

    base_odd = rack if rack % 2 == 1 else rack - 1
    paired_even = base_odd + 1
    locs: List[str] = []

    def add_loc(r: int, uut_slot: int) -> None:
        loc = f"Q{r:02d}1{uut_slot:02d}"
        if loc not in locs:
            locs.append(loc)

    for s in slots:
        if 1 <= s <= 18:
            if include_pair:
                # Treat 1-18 as UUT slot numbers and add both physical sides.
                add_loc(base_odd, s)
                add_loc(paired_even, s)
            else:
                # Preserve old behavior: Q09 1-18 means Q09, Q10 1-18 means Q10.
                add_loc(rack, s)
        elif 31 <= s <= 48:
            # Physical slot 31-48 always maps to the paired even virtual rack.
            add_loc(paired_even, s - 30)

    return locs


def detect_pxe_group() -> str:
    h = socket.gethostname().lower()
    # Common hostnames: B6-202-58-L10-PXE, B6-202-50-PXE-L10
    if "202-58" in h or "58-l10" in h or "pxe58" in h:
        return "PXE58"
    if "202-50" in h or "50-pxe" in h or "pxe50" in h:
        return "PXE50"
    return "UNKNOWN"

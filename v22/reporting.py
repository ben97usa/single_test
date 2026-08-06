"""TSV summary output and screen reporting.

Ported from single_test_runner.py (V21): identical TSV column names/order,
identical cell sanitization (only \\r/\\n replaced with spaces; embedded tabs
are preserved and rely on csv.writer's QUOTE_MINIMAL quoting rather than being
stripped - see tests/test_v22_reporting.py), identical screen bucketing in
print_results (CLAUDE.md section 4, "Logs and summary output").

Real behavior change from V21 (tracked as a known risk in
docs/V22_IMPLEMENTATION_PLAN.md section 2, finding #5): append_summary now
holds a module-level lock for the whole exists-check + write, so concurrent
--parallel workers can no longer interleave rows or double-write the header.
The TSV schema and cell content are unchanged.
"""

from __future__ import annotations

import csv
import threading
from pathlib import Path
from typing import List

from v22.models import PARALLEL_RETRYABLE_RESULTS, RunResult

_SUMMARY_LOCK = threading.Lock()

_TSV_HEADER = [
    "Time", "PXE Host", "PXE Group", "RM", "Location", "Physical Rack", "Physical Slot",
    "UUTSN", "MBSN", "Test Item", "Test Index", "Single Test Result", "Fail Message", "Action", "Log File"
]


def append_summary(path: Path, rr: RunResult) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _SUMMARY_LOCK:
        exists = path.exists()
        with path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, delimiter="\t")
            if not exists:
                writer.writerow(_TSV_HEADER)
            row = [
                rr.timestamp, rr.pxe_host, rr.pxe_group, rr.rm, rr.location, rr.physical_rack, rr.physical_slot,
                rr.sn, rr.mbsn, rr.test_name, rr.test_index, rr.result, rr.fail_message, rr.action, rr.log_file
            ]
            writer.writerow(["" if x is None else str(x).replace("\r", " ").replace("\n", " ").strip() for x in row])


def _cell(value) -> str:
    """Convert None or other values to safe TSV text."""
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def should_retry_after_parallel(rr: RunResult) -> bool:
    """Return True for first-pass outcomes that should get one clean sequential retry."""
    return rr.result in PARALLEL_RETRYABLE_RESULTS


def print_results(results: List[RunResult], full_output: bool = False) -> None:
    single_results = [r for r in results if r.result in {"PASS", "FAIL", "SKIP_RUNIN"}]
    bmc_manual = [r for r in results if r.result == "S15" or r.result.startswith("BMC_A1_") or r.result == "BMC_REG_FAIL"]
    shell_manual = [r for r in results if r.result in {"MISSING_6_8", "GP_RISER", "SHELL_PCI_OK", "SHELL_PCI_FAIL"}]
    blue_red = [r for r in results if r.result == "BLUE_RED"]
    host_fail = [r for r in results if r.result == "HOST_FAIL"]
    needs_review = [
        r for r in results
        if r not in single_results and r not in bmc_manual and r not in shell_manual and r not in blue_red and r not in host_fail
    ]

    print("\n===== SINGLE TEST RESULTS - copy/paste to Excel =====")
    print("Location\tUUTSN\tTest Item\tResult\tFAIL Line")
    for r in single_results:
        fail_line = r.fail_message if r.result == "FAIL" else ""
        print("\t".join(_cell(x) for x in [r.location, r.sn, r.test_name, r.result, fail_line]))

    if bmc_manual:
        print("\n===== MANUAL CHECK - HOST NOT LOGIN, BMC 2200 CHECK =====")
        print("Location\tUUTSN\tBMC Result\tAction")
        for r in bmc_manual:
            # For S15, user wants to see S15 clearly on screen.
            bmc_result = "S15" if r.result == "S15" else (r.fail_message or r.result)
            print("\t".join(_cell(x) for x in [r.location, r.sn, bmc_result, r.action]))

    if shell_manual:
        print("\n===== MANUAL CHECK - HOST STUCK IN SHELL PCI CHECK =====")
        print("Location\tUUTSN\tPCI Result\tAction")
        for r in shell_manual:
            pci_result = r.fail_message or r.result
            print("\t".join(_cell(x) for x in [r.location, r.sn, pci_result, r.action]))

    if blue_red:
        print("\n===== BLUE AND RED / CANNOT LOGIN HOST OR BMC =====")
        print("Location\tUUTSN\tResult\tAction")
        for r in blue_red:
            print("\t".join(_cell(x) for x in [r.location, r.sn, "BLUE_RED", r.action]))

    if host_fail:
        print("\n===== MANUAL CHECK - CANNOT LOGIN HOST =====")
        print("Location\tUUTSN\tReason")
        for r in host_fail:
            print("\t".join(_cell(x) for x in [r.location, r.sn, r.fail_message or "Cannot enter root@quanta"]))

    if needs_review:
        print("\n===== MANUAL CHECK - HOST OK BUT SCRIPT COULD NOT FINISH =====")
        print("Location\tUUTSN\tTest Item\tResult\tReason")
        for r in needs_review:
            print("\t".join(_cell(x) for x in [r.location, r.sn, r.test_name, r.result, r.fail_message]))

    if full_output:
        print("\n===== FULL DETAIL =====")
        headers = ["Location", "UUTSN", "MBSN", "Test Item", "Index", "Result", "Fail Message", "Action", "Log File"]
        print("\t".join(headers))
        for r in results:
            print("\t".join(_cell(x) for x in [
                r.location, r.sn, r.mbsn, r.test_name, r.test_index, r.result,
                r.fail_message, r.action, r.log_file
            ]))

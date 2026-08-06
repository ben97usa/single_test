"""Command-line interface: argument parsing, interactive mode, and the
sequential/parallel + retry orchestration in main().

Ported from single_test_runner.py (V21): identical flags, defaults,
hidden/suppressed flags (--host-retry legacy path), interactive wizard flow,
and the parallel-then-sequential-retry behavior (CLAUDE.md section 4,
"Result contract" and "Logs and summary output" - final screen summary shows
the retry result, TSV keeps both attempts).

Deliberate deviation from V21 (approved credential-migration task, not a
silent change): --bmc-password no longer hard-codes a real default. It reads
BMC_PASSWORD from the environment and falls back to an empty string, so this
source file never contains a live password. Set BMC_PASSWORD before running,
or pass --bmc-password explicitly.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import copy
import datetime as dt
import os
import re
import socket
import sys
from pathlib import Path
from typing import List

from v22.mapping import build_rack_locations, detect_pxe_group, normalize_location, parse_location
from v22.models import NodePlan, RunResult
from v22.reporting import _cell, print_results, should_retry_after_parallel
from v22.runner import run_one_node
from v22.util import progress


def parse_location_list_text(text: str) -> List[str]:
    """Parse pasted locations from commas, spaces, tabs, or new lines.

    Supports copy/paste like:
      Q09101
      Q09102
      Q09103

    Also supports one-line/comma formats like:
      Q09101,Q09102 Q09103
    """
    raw = (text or "").strip().upper()
    if not raw:
        return []

    # Prefer exact location tokens when present. This handles Excel/newline paste well.
    tokens = re.findall(r"\bQ?\d{5}\b", raw)
    if not tokens:
        tokens = re.split(r"[\s,;]+", raw)

    out: List[str] = []
    for tok in tokens:
        tok = tok.strip().upper()
        if not tok:
            continue
        loc = normalize_location(tok)
        if loc not in out:
            out.append(loc)
    return out


def read_multiline_locations() -> str:
    """Read locations line-by-line until the user presses ENTER on a blank line."""
    print("Paste locations one per line. Press ENTER on a blank line when done:")
    lines: List[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not line.strip():
            break
        lines.append(line)
    locs = parse_location_list_text("\n".join(lines))
    return ",".join(locs)


def interactive_fill_args(args: argparse.Namespace) -> None:
    print("\nSingle Test Runner V22")
    print("1) Single node")
    print("2) Multiple nodes / paste list")
    print("3) Rack nodes sequential / paste LocationIDs")
    print("4) Rack nodes parallel / paste LocationIDs")
    choice = input("Choose: ").strip()
    if choice == "1":
        args.loc = input("Location, example Q03113 or Q04101: ").strip()
    elif choice in {"2", "3", "4"}:
        if choice in {"3", "4"}:
            print("Paste ONLY occupied/connected LocationIDs for this rack.")
            print("The script will run exactly the locations you paste; it will not add empty slots.")
        args.locs = read_multiline_locations()
        if not args.locs:
            raise SystemExit("No locations entered")
        if choice == "4":
            args.parallel = True
            jobs = input("Parallel jobs, default 2: ").strip()
            if jobs:
                args.jobs = int(jobs)
    else:
        raise SystemExit("Invalid choice")

    rm = input(f"RM number 1-4, default {args.rm}: ").strip()
    if rm:
        args.rm = int(rm)
    test = input("Test name optional; blank = auto parse from HOST console.log: ").strip()
    if test:
        args.test = test

    run_rpd = input("If failed test is runin_partnerdiag_all, do you want to run it? (y/N): ").strip().lower()
    # Default is skip, because runin_partnerdiag_all can run for a long time.
    args.skip_runin_partnerdiag_all = run_rpd not in {"y", "yes"}


def make_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Run C4A14/T6T single test automatically by parsing live startup_m3 menu")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--loc", help="Single location, example Q03113 or Q04101")
    g.add_argument("--locs", help="Comma/space-separated locations, example Q03113,Q04101,Q07103")
    g.add_argument("--loc-file", help="File containing one location per line")
    g.add_argument("--rack", help="Virtual rack, example Q03, Q04, Q23, Q24")

    p.add_argument("--uut-slots", default="1-18", help="For --rack: slot range/list. Supports 1-18, physical 31-48, mixed like 1-18,31,33,35,36, or all")
    p.add_argument("--pair", action="store_true", help="For --rack: include paired odd/even virtual rack, example Q03+Q04")
    p.add_argument("--rm", type=int, default=1, choices=[1, 2, 3, 4], help="RM number for jumpin <rack>-<rm> rm. Default 1")
    p.add_argument("--test", help="Failed test item name, example bmc_chasis_intrusion_chk. If omitted, parse from HOST logs")
    p.add_argument("--log-file", help="Optional local log file to parse failed test name from database/exported log")
    p.add_argument("--no-auto-console", action="store_true", help="Do not read /test/console.log automatically from HOST")
    p.add_argument("--skip-runin-partnerdiag-all", action="store_true", help="Skip long runin_partnerdiag_all when it is the failed test item")
    p.add_argument("--run-runin-partnerdiag-all", dest="skip_runin_partnerdiag_all", action="store_false", help="Run runin_partnerdiag_all if it is the failed test item")

    p.add_argument("--parallel", action="store_true", help="Run locations in parallel. Use small --jobs to avoid PXE/RM busy")
    p.add_argument("--jobs", type=int, default=2, help="Parallel workers. Default 2")
    p.add_argument(
        "--retry-parallel-failures",
        dest="retry_parallel_failures",
        action="store_true",
        default=True,
        help="After a parallel pass, retry failed/incomplete slots sequentially once. Default enabled",
    )
    p.add_argument(
        "--no-retry-parallel-failures",
        dest="retry_parallel_failures",
        action="store_false",
        help="Do not run the automatic sequential retry pass after parallel mode",
    )
    p.add_argument(
        "--parallel-retry-host-timeout",
        type=int,
        default=20,
        help="HOST timeout used during the sequential retry pass. Default 20 sec",
    )
    p.add_argument("--dry-run", action="store_true", help="Only print plan; do not run jumpin")

    p.add_argument("--workdir", default="/test/C4A14", help="HOST test directory. Default /test/C4A14")
    p.add_argument("--startup-cmd", default="./startup_m3 -s", help="Command to open single-test menu. Default './startup_m3 -s'")
    p.add_argument("--log-dir", default="~/SINGLE_TEST_LOGS", help="Log directory on PXE")
    p.add_argument("--summary", default="", help="TSV summary path. Default ~/SINGLE_TEST_LOGS/summary_YYYYMMDD.tsv")

    p.add_argument("--jumpin-timeout", type=int, default=60, help="Timeout waiting for RScmCli prompt")
    p.add_argument("--system-info-timeout", type=int, default=90, help="Timeout for show system info")
    p.add_argument("--host-timeout", type=int, default=6, help="Quick timeout waiting for root@quanta after start serial. Default 6 sec")
    p.add_argument("--host-retry-timeout", type=int, default=0, help=argparse.SUPPRESS)
    p.add_argument("--host-retry", dest="host_retry", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--no-host-retry", dest="host_retry", action="store_false", help=argparse.SUPPRESS)
    p.set_defaults(host_retry=False)
    p.add_argument("--host-enter-interval", type=int, default=1, help="Press ENTER every N seconds while waiting for HOST prompt. Default 1 sec")
    p.add_argument("--bmc-timeout", type=int, default=20, help="Timeout waiting for BMC 2200 prompt after HOST fail. Default 20 sec")
    p.add_argument("--bmc-register-timeout", type=int, default=20, help="Timeout reading BMC A1 register. Default 20 sec")
    p.add_argument("--shell-pci-timeout", type=int, default=90, help="Timeout running pci when HOST is stuck at UEFI Shell>. Default 90 sec")
    p.add_argument(
        "--bmc-password",
        default=os.environ.get("BMC_PASSWORD", ""),
        help="BMC root password. Reads BMC_PASSWORD from the environment if set; "
             "no password is hard-coded in source. Override with this flag if needed.",
    )
    p.add_argument("--menu-timeout", type=int, default=420, help="Timeout waiting for single-test menu after startup_m3 -s. Default 420 sec")
    p.add_argument("--test-timeout", type=int, default=1800, help="Timeout for the selected single test. Default 1800 sec")
    p.add_argument("--early-fail-exit", action="store_true", default=True, help="After [FAIL] is detected, do not wait for long HMC/NV debug dump. Default enabled")
    p.add_argument("--no-early-fail-exit", dest="early_fail_exit", action="store_false", help="Wait for the test to return to menu even after [FAIL] is detected")
    p.add_argument("--early-fail-wait", type=int, default=15, help="Seconds to wait after [FAIL] before moving to next slot. Default 15")
    p.add_argument("--progress-interval", type=int, default=20, help="Print waiting status every N seconds. Default 20")
    p.add_argument("--quiet", action="store_true", help="Do not print live progress messages")
    p.add_argument("--full-output", action="store_true", help="Print full long summary instead of compact Excel summary")
    p.add_argument("--check-pxe", action="store_true", default=True, help="Check current PXE matches target rack group")
    p.add_argument("--no-check-pxe", dest="check_pxe", action="store_false", help="Disable PXE group check")
    return p


def main() -> int:
    parser = make_arg_parser()
    args = parser.parse_args()

    if not any([args.loc, args.locs, args.loc_file, args.rack]):
        interactive_fill_args(args)

    locs: List[str] = []
    if args.loc:
        locs = [args.loc]
    elif args.locs:
        locs = parse_location_list_text(args.locs)
    elif args.loc_file:
        locs = [x.strip() for x in Path(args.loc_file).read_text(errors="ignore").splitlines() if x.strip() and not x.strip().startswith('#')]
    elif args.rack:
        locs = build_rack_locations(args.rack, args.uut_slots, args.pair)

    plans = [parse_location(x) for x in locs]
    summary_path = Path(args.summary).expanduser() if args.summary else Path(args.log_dir).expanduser() / f"summary_{dt.datetime.now().strftime('%Y%m%d')}.tsv"

    print("===== PLAN =====")
    print(f"Current PXE host: {socket.gethostname()} detected group: {detect_pxe_group()}")
    print(f"RM: {args.rm} | Parallel: {args.parallel} | Jobs: {args.jobs if args.parallel else 1}")
    if args.parallel:
        print(f"Sequential retry after parallel failures: {'Enabled' if args.retry_parallel_failures else 'Disabled'}")
    print(f"Summary: {summary_path}")
    print("Location\tPXE\tJumpinRack\tPhysicalSlot")
    for p in plans:
        print(f"{p.location}\t{p.pxe_group}\t{p.physical_rack:02d}-{args.rm}\t{p.physical_slot}")

    if args.dry_run:
        return 0

    def run_batch(batch_plans: List[NodePlan], run_args: argparse.Namespace) -> List[RunResult]:
        batch_results: List[RunResult] = []
        if run_args.parallel and len(batch_plans) > 1:
            workers = max(1, min(run_args.jobs, len(batch_plans)))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(run_one_node, p, run_args, summary_path) for p in batch_plans]
                for fut in concurrent.futures.as_completed(futs):
                    try:
                        batch_results.append(fut.result())
                    except Exception as exc:
                        print(f"Worker exception: {exc}", file=sys.stderr)
        else:
            for p in batch_plans:
                batch_results.append(run_one_node(p, run_args, summary_path))
        return batch_results

    # First pass: use the user's selected sequential/parallel mode.
    results: List[RunResult] = run_batch(plans, args)

    # Parallel mode can temporarily overload the same RM/PXE. Keep the
    # first-pass result, finish every selected slot, then retry only failed or
    # incomplete outcomes sequentially once. The final screen summary uses the
    # retry result, while the TSV/log directory keeps both attempts.
    if args.parallel and args.retry_parallel_failures:
        first_by_loc = {r.location: r for r in results}
        retry_plans = [
            p for p in plans
            if first_by_loc.get(p.location) and should_retry_after_parallel(first_by_loc[p.location])
        ]
        if retry_plans:
            print("\n===== PARALLEL FIRST PASS COMPLETE =====")
            print("The following failed/incomplete slots will be retried sequentially once:")
            print("Location\tUUTSN\tTest Item\tFirst Result\tFAIL Line")
            for p in retry_plans:
                first = first_by_loc[p.location]
                print("\t".join(_cell(x) for x in [
                    first.location, first.sn, first.test_name, first.result,
                    first.fail_message if first.result == "FAIL" else ""
                ]))

            retry_results: List[RunResult] = []
            print("\n===== SEQUENTIAL RETRY PASS =====")
            for p in retry_plans:
                first = first_by_loc[p.location]
                retry_args = copy.copy(args)
                retry_args.parallel = False
                retry_args.attempt_label = "RETRY"
                retry_args.host_timeout = max(args.host_timeout, args.parallel_retry_host_timeout)

                # Reuse the already parsed target test when the first pass knew it.
                # This is especially useful for FAIL/MENU_TIMEOUT results and avoids
                # losing time parsing the same archived log again.
                if first.test_name and first.test_name != "UNKNOWN_TEST":
                    retry_args.test = first.test_name
                else:
                    retry_args.test = args.test

                progress(retry_args, f"{p.location}: retrying after first result {first.result}")
                retry_result = run_one_node(p, retry_args, summary_path)
                retry_results.append(retry_result)
                progress(
                    retry_args,
                    f"{p.location}: retry complete {first.result} -> {retry_result.result}",
                )

            print("\n===== RETRY PASS RESULTS =====")
            print("Location\tFirst Result\tRetry Result\tTest Item\tFAIL Line")
            retry_by_loc = {r.location: r for r in retry_results}
            for p in retry_plans:
                first = first_by_loc[p.location]
                final = retry_by_loc[p.location]
                print("\t".join(_cell(x) for x in [
                    p.location, first.result, final.result, final.test_name,
                    final.fail_message if final.result == "FAIL" else ""
                ]))

            results = [retry_by_loc.get(r.location, r) for r in results]

    # Legacy hidden HOST retry switch retained for command-line compatibility.
    elif args.host_retry:
        first_by_loc = {r.location: r for r in results}
        retry_plans = [p for p in plans if first_by_loc.get(p.location) and first_by_loc[p.location].result == "HOST_FAIL"]
        if retry_plans:
            print("\n===== HOST retry pass: retrying slots that could not enter HOST =====")
            print("Location\tPhysicalSlot")
            for p in retry_plans:
                print(f"{p.location}\t{p.physical_slot}")
            retry_args = copy.copy(args)
            retry_args.parallel = False
            retry_args.host_timeout = args.host_retry_timeout
            retry_args.attempt_label = "HOST_RETRY"
            retry_results = run_batch(retry_plans, retry_args)

            retry_by_loc = {r.location: r for r in retry_results}
            results = [retry_by_loc.get(r.location, r) for r in results]

    # Keep output ordered like input locations.
    order = {p.location: i for i, p in enumerate(plans)}
    results.sort(key=lambda r: order.get(r.location, 9999))
    print_results(results, args.full_output)
    print(f"\nSaved full TSV summary: {summary_path}")
    return 0

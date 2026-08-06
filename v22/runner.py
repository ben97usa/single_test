"""Single-node orchestration state machine: jumpin -> system info -> HOST
connect -> UEFI/BMC fallback -> failed-test discovery -> menu -> execute ->
classify -> cleanup.

Ported from single_test_runner.py (V21) verbatim: same commands, same prompt
handling order, same early-fail-exit behavior, same result strings
(CLAUDE.md section 4). The only real behavior changes are:
  - the raw `pexpect.spawn(...)` call is routed through `session.spawn_bash()`
    so tests can substitute a fake session instead of touching real hardware;
  - `append_summary` (in reporting.py) is now thread-safe under --parallel;
  - RACKLOG mount credentials are read from RACKLOG_USERNAME/RACKLOG_PASSWORD
    environment variables (approved credential-migration task) instead of
    being hard-coded, so this source file never contains a live password.

collect_until_menu_prompt and run_one_node are kept as single functions
(matching V21) rather than split further, so this phase stays a verbatim,
low-risk port; further decomposition is left to a later, explicitly-approved
phase per docs/V22_IMPLEMENTATION_PLAN.md.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import socket
import time
from pathlib import Path
from typing import List, Optional, Tuple

from v22 import diagnostics, session
from v22.mapping import detect_pxe_group
from v22.models import MENU_PROMPT_RE, NodePlan, ROOT_PROMPT_RE, RSCM_PROMPT_RE, RunResult
from v22.parsers import (
    choose_test_index,
    clean_full_line,
    clean_one_line,
    extract_failed_test,
    extract_full_fail_line,
    extract_result,
    parse_menu,
    parse_sf_value,
    parse_sn_from_system_info,
    print_full_fail_line,
)
from v22.reporting import append_summary
from v22.util import now_stamp, progress, read_file_text, safe_stamp

pexpect = session.pexpect


def collect_until_menu_prompt(child: "pexpect.spawn", timeout: int, args: argparse.Namespace, label: str) -> Tuple[bool, str]:
    """Wait for the single-test menu and print complete ``[FAIL]`` lines live.

    A failure can occur during ``startup_m3 -s`` before the menu appears, such
    as RM information validation. Those lines must be preserved so the caller
    can return FAIL instead of incorrectly returning only MENU_TIMEOUT.
    """
    chunks: List[str] = []
    printed_fail_lines = set()
    start = time.time()
    next_msg = 0
    patterns = [MENU_PROMPT_RE, r"\[FAIL\][^\r\n]*", pexpect.EOF]

    while True:
        elapsed = int(time.time() - start)
        remaining = timeout - elapsed
        if remaining <= 0:
            chunks.append(child.before or "")
            chunks.append("\n[TIMEOUT waiting for single-test menu prompt]\n")
            return False, "".join(chunks)

        if elapsed >= next_msg:
            progress(args, f"{label}: waiting for single-test menu / show manager info... {elapsed}s")
            next_msg += int(getattr(args, "progress_interval", 20))

        try:
            idx = child.expect(patterns, timeout=min(int(getattr(args, "progress_interval", 20)), remaining))
            chunks.append(child.before or "")
            if idx == 0:
                chunks.append(child.after or "")
                progress(args, f"{label}: single-test menu detected")
                return True, "".join(chunks)
            if idx == 1:
                fail_line = extract_full_fail_line(child.after or "") or clean_full_line(child.after or "")
                chunks.append((child.after or "") + "\n")
                if fail_line and fail_line not in printed_fail_lines:
                    print_full_fail_line(fail_line)
                    printed_fail_lines.add(fail_line)
                continue

            chunks.append("\n[EOF waiting for single-test menu prompt]\n")
            return False, "".join(chunks)
        except pexpect.TIMEOUT:
            chunks.append(child.before or "")
            continue
        except pexpect.EOF:
            chunks.append(child.before or "")
            chunks.append("\n[EOF waiting for single-test menu prompt]\n")
            return False, "".join(chunks)


def run_one_node(plan: NodePlan, args: argparse.Namespace, summary_path: Path) -> RunResult:
    timestamp = now_stamp()
    pxe_host = socket.gethostname()
    pxe_group = detect_pxe_group()
    rm = int(args.rm)
    physical_rack_str = f"{plan.physical_rack:02d}"
    log_dir = Path(args.log_dir).expanduser()
    log_dir.mkdir(parents=True, exist_ok=True)
    attempt_label = re.sub(r"[^A-Za-z0-9_-]+", "_", str(getattr(args, "attempt_label", "") or "")).strip("_")
    attempt_suffix = f"_{attempt_label.lower()}" if attempt_label else ""
    log_path = log_dir / f"{safe_stamp()}_{plan.location}_Q{physical_rack_str}_S{plan.physical_slot:02d}{attempt_suffix}.log"

    sn = "UNKNOWN_SN"
    mbsn = ""
    test_name = args.test or ""
    old_index_hint = None
    test_index = ""
    result = "UNKNOWN"
    fail_message = ""
    action = "TE review log"
    full_capture_for_parse = read_file_text(args.log_file)

    with log_path.open("w", encoding="utf-8", errors="ignore") as lf:
        def w(msg: str) -> None:
            lf.write(msg + "\n")
            lf.flush()

        w(f"===== START {plan.location} physical Q{physical_rack_str} slot {plan.physical_slot} rm {rm} =====")
        w(f"PXE host: {pxe_host} detected group: {pxe_group} target group: {plan.pxe_group}")

        if args.check_pxe and pxe_group != "UNKNOWN" and pxe_group != plan.pxe_group:
            result = "SKIP_WRONG_PXE"
            fail_message = f"Current PXE looks like {pxe_group}, but {plan.location} belongs to {plan.pxe_group}"
            action = "Run on correct PXE"
            w(fail_message)
            rr = RunResult(timestamp, pxe_host, plan.pxe_group, rm, plan.location, physical_rack_str,
                           plan.physical_slot, sn, mbsn, test_name, test_index, result, fail_message, action, str(log_path))
            append_summary(summary_path, rr)
            return rr

        jumpin_cmd = f"jumpin {physical_rack_str}-{rm} rm"
        w(f"CMD: {jumpin_cmd}")
        progress(args, f"{plan.location}: jumpin Q{physical_rack_str}-{rm}")

        try:
            child = session.spawn_bash(jumpin_cmd, timeout=30)
            child.logfile = lf
        except Exception as exc:
            result = "SPAWN_FAIL"
            fail_message = str(exc)
            action = "TE check jumpin command/PXE environment"
            rr = RunResult(timestamp, pxe_host, plan.pxe_group, rm, plan.location, physical_rack_str,
                           plan.physical_slot, sn, mbsn, test_name, test_index, result, fail_message, action, str(log_path))
            append_summary(summary_path, rr)
            return rr

        try:
            # Enter RScmCli.
            try:
                child.expect(RSCM_PROMPT_RE, timeout=args.jumpin_timeout)
                progress(args, f"{plan.location}: RM prompt OK")
            except pexpect.TIMEOUT:
                result = "JUMPIN_TIMEOUT"
                fail_message = "Cannot reach RScmCli prompt"
                action = "TE check RM/jumpin"
                w(fail_message)
                raise RuntimeError(fail_message)
            except pexpect.EOF:
                result = "JUMPIN_EOF"
                fail_message = "jumpin ended before RScmCli prompt"
                action = "TE check RM/jumpin"
                w(fail_message)
                raise RuntimeError(fail_message)

            # Capture system info / SN before entering host.
            progress(args, f"{plan.location}: show system info -i {plan.physical_slot}")
            sysinfo = session.send_and_expect_prompt(child, f"show system info -i {plan.physical_slot}", RSCM_PROMPT_RE, args.system_info_timeout, "show system info")
            sn = parse_sn_from_system_info(sysinfo)
            w(f"Parsed SN from show system info: {sn}")
            progress(args, f"{plan.location}: SN={sn}")

            # Start serial session.
            # Many RSCM serial sessions are already logged in but idle. In that case
            # HOST will not print a fresh prompt until we press ENTER. Do not treat
            # an old/echoed RScmCli# as failure immediately; keep waking the console.
            progress(args, f"{plan.location}: start serial session -i {plan.physical_slot}")
            child.sendline(f"start serial session -i {plan.physical_slot}")
            host_ready = False
            host_problem = ""
            deadline = time.time() + args.host_timeout
            last_enter = 0.0
            last_host_msg = 0.0
            child.sendline("")
            while time.time() < deadline and not host_ready:
                if time.time() - last_host_msg >= args.progress_interval:
                    waited = int(args.host_timeout - max(0, deadline - time.time()))
                    progress(args, f"{plan.location}: waiting HOST root@quanta... {waited}s")
                    last_host_msg = time.time()
                try:
                    idx = child.expect([
                        ROOT_PROMPT_RE,
                        r"login:\s*",
                        r"[Pp]assword:\s*",
                        r"Shell>\s*",
                        r"\r?\n>\s*",
                        r"start[_ ]serial[_ ]session.*(failed|fail|error)",
                        r"No route to host|Connection refused|timed out",
                        pexpect.TIMEOUT,
                        pexpect.EOF,
                    ], timeout=5)
                    if idx == 0:
                        host_ready = True
                        progress(args, f"{plan.location}: HOST prompt OK")
                        break
                    if idx == 1:
                        child.sendline("root")
                        continue
                    if idx == 2:
                        # Usually root has no password on HOST. Try blank first; if it
                        # does not work, the loop will continue and timeout with log.
                        child.sendline("")
                        continue
                    if idx == 3:
                        result, fail_message, action = diagnostics.check_uefi_shell_pci(child, plan, args, w)
                        raise RuntimeError(fail_message)
                    if idx == 4:
                        # HOST shell is waiting for a continued command, usually
                        # from a previous aborted run. Ctrl-C brings it back to root prompt.
                        child.sendcontrol("c")
                        child.sendline("")
                        continue
                    if idx == 5:
                        host_problem = "start serial session failed"
                        break
                    if idx == 6:
                        host_problem = clean_one_line(child.after or "serial connection error")
                        break
                    if idx == 7:
                        # Wake idle serial console. This fixes cases where manual works
                        # only after pressing ENTER a few times.
                        now = time.time()
                        if now - last_enter >= args.host_enter_interval:
                            child.sendline("")
                            last_enter = now
                        continue
                    if idx == 8:
                        host_problem = "EOF while waiting for HOST"
                        break
                except Exception as exc:
                    host_problem = f"Exception while waiting for HOST: {exc}"
                    break

            if not host_ready:
                # Do not retry HOST. If HOST is in Shell>, run pci and classify. Otherwise check BMC 2200.
                host_msg = host_problem or "Timeout waiting for root@quanta HOST prompt"
                w(f"HOST not ready: {host_msg}")
                try:
                    child.close(force=True)
                except Exception:
                    pass
                result, fail_message, action = diagnostics.check_bmc_2200(plan, args, physical_rack_str, rm, lf, w)
                w(f"BMC fallback result: {result} | {fail_message} | {action}")
                raise RuntimeError(fail_message)

            # Try to parse last failed test from HOST logs unless --test was given.
            if not test_name and not args.no_auto_console:
                progress(args, f"{plan.location}: reading HOST logs to find failed test")
                # Grep only failure-related lines instead of dumping huge logs.
                # This is more reliable when console.log/M3_testlog.log is very large.
                # Do NOT use: echo ### $f
                # In bash, ### after echo can become a comment and it comments out
                # the rest of the for-loop, leaving the HOST shell at the ">"
                # continuation prompt. Also avoid BEGIN/END markers because the
                # serial console echoes the command itself, so pexpect can match
                # the marker from the echoed input instead of the command output.
                log_cmd = (
                    "rm -f /tmp/auto_st_fail.log; "
                    "for f in /test/console.log /test/C4A14/log/M3_testlog.log /test/C4A14/log/*.log; do "
                    "[ -f \"$f\" ] || continue; "
                    "printf '%s\\n' \"__FILE__ $f\" >> /tmp/auto_st_fail.log; "
                    "grep -aE 'FAIL:[[:space:]]*[A-Za-z_]|ERROR:[[:space:]]*[A-Za-z_]|AssertionError:|failed with code|\\[FAIL\\]|FAILED \\((failures|errors)=|\\[START\\][[:space:]]*[0-9]+[[:space:]]*-[[:space:]]*[A-Za-z0-9_]+|\\[END\\][[:space:]]*[0-9]+[[:space:]]*-[[:space:]]*[A-Za-z0-9_]+' \"$f\" 2>/dev/null | tail -n 120 >> /tmp/auto_st_fail.log; "
                    "done"
                )
                host_log_text = ""
                try:
                    # First create a small parsed log file on HOST, then cat it.
                    # This is more reliable than trying to capture a huge grep
                    # output directly from an echoed serial command.
                    child.sendline(log_cmd)
                    child.expect(ROOT_PROMPT_RE, timeout=60)
                    child.sendline("cat /tmp/auto_st_fail.log 2>/dev/null")
                    child.expect(ROOT_PROMPT_RE, timeout=45)
                    host_log_text = child.before or ""
                    full_capture_for_parse += "\n" + host_log_text
                except Exception as exc:
                    w(f"WARN: cannot read HOST console log automatically: {exc}")
                    # Recover if a bad shell command left HOST at the continuation prompt.
                    try:
                        child.sendcontrol("c")
                        child.sendline("")
                        child.expect(ROOT_PROMPT_RE, timeout=10)
                    except Exception:
                        pass

            if not test_name:
                test_name, old_index_hint = extract_failed_test(full_capture_for_parse)
            else:
                # Even when --test is given, old index hint may help if --log-file exists.
                _, old_index_hint = extract_failed_test(full_capture_for_parse)

            # Fallback: some units have no /test/console.log or local M3_testlog.log yet.
            # In that case the previous PRETEST/FAT/FDT failure is normally stored on
            # the shared RACKLOG path. Mount RACKLOG and read the newest historical
            # log for this SN that actually contains a failure.
            if not test_name and not args.no_auto_console and sn and sn != "UNKNOWN_SN":
                progress(args, f"{plan.location}: no failure in local HOST logs; searching archived RACKLOG")
                sn_lc = sn.lower()
                # RACKLOG_USERNAME/RACKLOG_PASSWORD come from the environment,
                # not hard-coded, so no live credential lives in this source
                # file. Values are substituted directly into a comma-separated
                # `-o` mount option string (matching V21's format) and must
                # not contain ',', '"', or whitespace.
                racklog_username = os.environ.get("RACKLOG_USERNAME", "test")
                racklog_password = os.environ.get("RACKLOG_PASSWORD", "")
                racklog_cmd = (
                    "mkdir -p /mnt/test_log; "
                    "mountpoint -q /mnt/test_log || "
                    "mount -tcifs //10.0.3.254/RACKLOG /mnt/test_log "
                    f"-ousername={racklog_username},password={racklog_password},rw,cache=none,vers=2.0 >/dev/null 2>&1; "
                    "rm -f /tmp/auto_st_racklog.log; "
                    f"find /mnt/test_log/quanta/qmf/c4a14/l10 -type f -path '*/{sn_lc}/*.log' "
                    "-printf '%T@ %p\\n' 2>/dev/null | sort -nr | head -n 20 | cut -d' ' -f2- | "
                    "while IFS= read -r f; do "
                    "[ -f \"$f\" ] || continue; "
                    "if grep -aqE 'FAIL:[[:space:]]*[A-Za-z_]|ERROR:[[:space:]]*[A-Za-z_]|AssertionError:|failed with code|\\[FAIL\\]|FAILED \\((failures|errors)=' \"$f\"; then "
                    "printf '%s\\n' \"__FILE__ $f\" > /tmp/auto_st_racklog.log; "
                    "grep -aE 'FAIL:[[:space:]]*[A-Za-z_]|ERROR:[[:space:]]*[A-Za-z_]|AssertionError:|failed with code|\\[FAIL\\]|FAILED \\((failures|errors)=|\\[START\\][[:space:]]*[0-9]+[[:space:]]*-[[:space:]]*[A-Za-z0-9_]+|\\[END\\][[:space:]]*[0-9]+[[:space:]]*-[[:space:]]*[A-Za-z0-9_]+' \"$f\" 2>/dev/null | tail -n 240 >> /tmp/auto_st_racklog.log; "
                    "break; fi; done"
                )
                try:
                    child.sendline(racklog_cmd)
                    child.expect(ROOT_PROMPT_RE, timeout=120)
                    child.sendline("cat /tmp/auto_st_racklog.log 2>/dev/null")
                    child.expect(ROOT_PROMPT_RE, timeout=60)
                    racklog_text = child.before or ""
                    full_capture_for_parse += "\n" + racklog_text
                    test_name, old_index_hint = extract_failed_test(full_capture_for_parse)
                    if test_name:
                        progress(args, f"{plan.location}: archived RACKLOG target test = {test_name}")
                        w(f"Archived RACKLOG parsed target: {test_name}; old index: {old_index_hint or 'N/A'}")
                except Exception as exc:
                    w(f"WARN: cannot search archived RACKLOG automatically: {exc}")
                    try:
                        child.sendcontrol("c")
                        child.sendline("")
                        child.expect(ROOT_PROMPT_RE, timeout=10)
                    except Exception:
                        pass

            # Always preserve and display the complete bracketed FAIL line.
            # Some program-level failures (for example RM Info Check) do not have
            # a single-test function name/menu index. They are still real FAILs
            # and must not be downgraded to NO_TEST_NAME.
            source_fail_line = extract_full_fail_line(full_capture_for_parse)
            if source_fail_line:
                print_full_fail_line(source_fail_line)
                w(f"Full FAIL line: {source_fail_line}")

            if not test_name and source_fail_line:
                result = "FAIL"
                fail_message = source_fail_line
                action = "TE next action / send to debug"
                progress(args, f"{plan.location}: result FAIL")
                raise RuntimeError(fail_message)

            if not test_name:
                result = "NO_TEST_NAME"
                fail_message = (
                    "Cannot parse failed test name from local HOST logs or archived RACKLOG. "
                    "Use --test <test_name> or --log-file <path>."
                )
                action = "Manual check log/test name"
                w(fail_message)
                raise RuntimeError(fail_message)

            w(f"Target failed test: {test_name}; old index hint: {old_index_hint or 'N/A'}")

            # runin_partnerdiag_all can take a very long time. If the user
            # chose to skip it, stop here and move to the next slot. This still
            # records SN + test name in the summary.
            if getattr(args, "skip_runin_partnerdiag_all", False) and test_name == "runin_partnerdiag_all":
                result = "SKIP_RUNIN"
                fail_message = "Skipped runin_partnerdiag_all per user option"
                action = "Skipped long runin_partnerdiag_all"
                progress(args, f"{plan.location}: target test = runin_partnerdiag_all -> SKIP")
                w(fail_message)
                raise RuntimeError(fail_message)

            # Enter test directory and run startup_m3 -s.
            progress(args, f"{plan.location}: target test = {test_name}")
            session.send_and_expect_prompt(child, f"cd {shlex.quote(args.workdir)}", ROOT_PROMPT_RE, 20, "cd workdir")
            progress(args, f"{plan.location}: running {args.startup_cmd}")
            child.sendline(args.startup_cmd)

            got_menu, menu_text = collect_until_menu_prompt(child, args.menu_timeout, args, plan.location)
            full_capture_for_parse += "\n" + menu_text
            mbsn = parse_sf_value(menu_text, "MBSN") or parse_sf_value(full_capture_for_parse, "MBSN")
            sn_from_sf = parse_sf_value(menu_text, "QCISN") or parse_sf_value(menu_text, "CSN")
            if sn == "UNKNOWN_SN" and sn_from_sf:
                sn = sn_from_sf

            if not got_menu:
                startup_fail_line = extract_full_fail_line(menu_text)
                if startup_fail_line:
                    result = "FAIL"
                    fail_message = startup_fail_line
                    action = "TE next action / send to debug"
                    # collect_until_menu_prompt already printed this exact line live.
                    progress(args, f"{plan.location}: result FAIL")
                else:
                    result = "MENU_TIMEOUT"
                    fail_message = "single-test menu prompt not reached; show manager info/startup may be stuck or slow"
                    action = "TE check HOST/startup_m3; rerun with larger --menu-timeout if needed"
                w(fail_message)
                raise RuntimeError(fail_message)

            menu = parse_menu(menu_text)
            test_index_opt, msg = choose_test_index(menu, test_name, old_index_hint)
            if not test_index_opt:
                result = "MENU_MAP_FAIL"
                fail_message = msg
                action = "Manual single-test selection / package mismatch check"
                w(fail_message)
                raise RuntimeError(fail_message)

            test_index = test_index_opt
            w(f"Mapped {test_name} -> index {test_index}")
            progress(args, f"{plan.location}: mapped {test_name} -> {test_index}")

            # Run target single test.
            progress(args, f"{plan.location}: running single test index {test_index}")
            child.sendline(test_index)
            run_text_parts: List[str] = []
            finished = False
            early_fail_seen_at: Optional[float] = None
            early_exit_used = False
            deadline = time.time() + args.test_timeout

            # Watch for FAIL lines while the test is still running. Some tests
            # print [FAIL] quickly, then spend 5+ minutes dumping HMC/NV debug
            # before returning to the menu. Once FAIL/ERROR is seen, the result
            # can be marked as FAIL and move on after --early-fail-wait seconds.
            watch_patterns = [
                MENU_PROMPT_RE,
                r"\[FAIL\][^\r\n]*",
                r"AssertionError:[^\r\n]*",
                r"FAILED \((?:failures|errors)=\d+\)",
                r"ERROR:\s*[A-Za-z0-9_]+[^\r\n]*",
                r"\[END\]\s*\d+\s*-\s*[A-Za-z0-9_]+[^\r\n]*",
                pexpect.EOF,
                pexpect.TIMEOUT,
            ]
            end_seen_at: Optional[float] = None

            while time.time() < deadline and not finished:
                remaining = max(5, int(deadline - time.time()))
                wait_slice = 5 if early_fail_seen_at else min(60, remaining)
                try:
                    idx = child.expect(watch_patterns, timeout=min(wait_slice, remaining))
                    run_text_parts.append(child.before or "")
                    if idx == 0:
                        run_text_parts.append(child.after or "")
                        finished = True
                    elif idx in (1, 2, 3, 4):
                        # Explicit FAIL, AssertionError, FAILED(...), or ERROR: test_name.
                        matched_text = child.after or ""
                        run_text_parts.append(matched_text)
                        if idx == 1:
                            # Print the complete [FAIL] line immediately, exactly as requested.
                            print_full_fail_line(matched_text)
                        if early_fail_seen_at is None:
                            early_fail_seen_at = time.time()
                            progress(args, f"{plan.location}: FAIL/ERROR detected, waiting {args.early_fail_wait}s for cleanup/menu")
                        if args.early_fail_exit and time.time() - early_fail_seen_at >= args.early_fail_wait:
                            run_text_parts.append("\n[EARLY_FAIL_EXIT: FAIL/ERROR detected; moving to next slot before long dump completes]\n")
                            early_exit_used = True
                            finished = True
                    elif idx == 5:
                        # [END] is a completion marker, not automatically FAIL.
                        # Continue reading because ERROR:/FAILED(errors=1) often appears immediately after it.
                        run_text_parts.append(child.after or "")
                        if end_seen_at is None:
                            end_seen_at = time.time()
                            progress(args, f"{plan.location}: [END] detected, checking final PASS/FAIL/ERROR")
                    elif idx == 6:
                        finished = True
                    elif idx == 7:
                        waited = int(args.test_timeout - max(0, deadline - time.time()))
                        if early_fail_seen_at and args.early_fail_exit:
                            if time.time() - early_fail_seen_at >= args.early_fail_wait:
                                run_text_parts.append("\n[EARLY_FAIL_EXIT: FAIL/ERROR detected; moving to next slot before long dump completes]\n")
                                early_exit_used = True
                                finished = True
                            else:
                                progress(args, f"{plan.location}: FAIL/ERROR seen, waiting briefly for menu... {int(time.time() - early_fail_seen_at)}s")
                        else:
                            progress(args, f"{plan.location}: single test still running... {waited}s")
                            run_text_parts.append("\n[WAITING single test still running/no output]\n")
                except Exception as exc:
                    run_text_parts.append(f"\n[Exception while waiting test finish: {exc}]\n")
                    finished = True

            if not finished:
                run_text_parts.append("\n[TIMEOUT single test did not finish]\n")

            run_text = "\n".join(run_text_parts)
            result, fail_message, action = extract_result(run_text)
            if early_exit_used and result == "FAIL":
                fail_message = fail_message or "FAIL detected; exited early before long dump completed"
            progress(args, f"{plan.location}: result {result}")

            # Try to leave the HOST/session cleanly. If early fail exit was used,
            # Ctrl-C is best-effort only; the summary already captured FAIL.
            try:
                if early_exit_used:
                    child.sendcontrol("c")
                    try:
                        child.expect([MENU_PROMPT_RE, ROOT_PROMPT_RE, pexpect.TIMEOUT], timeout=8)
                    except Exception:
                        pass
                child.sendline("quit")
                time.sleep(1)
            except Exception:
                pass

        except RuntimeError:
            pass
        except Exception as exc:
            result = "EXCEPTION"
            fail_message = str(exc)
            action = "TE review script log"
            w(f"EXCEPTION: {exc}")
        finally:
            try:
                child.close(force=True)
            except Exception:
                pass

    sn = sn or "UNKNOWN_SN"
    mbsn = mbsn or ""
    test_name = test_name or "UNKNOWN_TEST"
    test_index = test_index or ""
    result = result or "UNKNOWN"
    fail_message = fail_message or ""
    action = action or ""

    rr = RunResult(timestamp, pxe_host, plan.pxe_group, rm, plan.location, physical_rack_str,
                   plan.physical_slot, sn, mbsn, test_name, test_index, result, fail_message, action, str(log_path))
    append_summary(summary_path, rr)
    return rr

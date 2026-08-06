"""UEFI Shell PCI diagnosis and BMC 2200 A1-register fallback.

Ported from single_test_runner.py (V21) verbatim: same commands, same
timeouts config surface (argparse.Namespace), same prompt-loop decision
order (CLAUDE.md section 4, "Console state machine" - UEFI Shell must be
checked before BMC fallback is invoked by the caller in runner.py).

Only real behavior change: the raw `pexpect.spawn("/bin/bash", [...])` call
is routed through `session.spawn_bash()` so tests can substitute a fake
session instead of touching real hardware.
"""

from __future__ import annotations

import argparse
import time
from typing import Tuple

from v22 import session
from v22.models import (
    BLUE_RED_ACTION,
    BMC_PROMPT_RE,
    BMC_USER_PROMPT_RE,
    NodePlan,
    RSCM_PROMPT_RE,
)
from v22.parsers import analyze_uefi_shell_pci, parse_a1_register
from v22.util import progress

pexpect = session.pexpect


def check_uefi_shell_pci(child: "pexpect.spawn", plan: NodePlan, args: argparse.Namespace, w) -> Tuple[str, str, str]:
    """HOST landed in UEFI Shell>. Run `pci` and classify known hardware patterns."""
    progress(args, f"{plan.location}: HOST is in Shell>; running pci check")
    w("===== UEFI SHELL PCI CHECK =====")
    try:
        child.sendline("")
        child.expect(r"Shell>\s*", timeout=5)
    except Exception:
        pass

    child.sendline("pci")
    try:
        child.expect(r"Shell>\s*", timeout=args.shell_pci_timeout)
        pci_text = child.before or ""
    except Exception as exc:
        return "SHELL_PCI_FAIL", f"Cannot run pci in UEFI Shell: {exc}", "TE check manually"

    result, message, action = analyze_uefi_shell_pci(pci_text)
    w(f"UEFI Shell PCI result: {result} | {message} | {action}")
    if result == "MISSING_6_8":
        progress(args, f"{plan.location}: Missing 6-8 -> reseat MCIO from SWB to Primary Bianca")
    elif result == "GP_RISER":
        progress(args, f"{plan.location}: 16->18 direct jump -> reseat GP / GP riser")
    else:
        progress(args, f"{plan.location}: {message}")
    return result, message, action


def check_bmc_2200(plan: NodePlan, args: argparse.Namespace, physical_rack_str: str, rm: int, lf, w) -> Tuple[str, str, str]:
    """When HOST is not reachable, try BMC serial port 2200 and read CPLD A1.

    No external helper-script dependency: read register directly by
    i2cget/i2cdump only. Returns (result, message, action).
    """
    jumpin_cmd = f"jumpin {physical_rack_str}-{rm} rm"
    progress(args, f"{plan.location}: HOST not ready -> try BMC 2200")
    w("===== BMC 2200 FALLBACK =====")
    w(f"CMD: {jumpin_cmd}")

    try:
        bmc = session.spawn_bash(jumpin_cmd, timeout=30)
        bmc.logfile = lf
    except Exception as exc:
        return "BLUE_RED", f"Cannot start jumpin for BMC 2200: {exc}", BLUE_RED_ACTION

    try:
        try:
            bmc.expect(RSCM_PROMPT_RE, timeout=args.jumpin_timeout)
        except Exception:
            return "BLUE_RED", "Cannot reach RScmCli for BMC 2200", BLUE_RED_ACTION

        progress(args, f"{plan.location}: start serial session -i {plan.physical_slot} -p 2200")
        bmc.sendline(f"start serial session -i {plan.physical_slot} -p 2200")
        bmc_ready = False
        bmc_problem = ""
        deadline = time.time() + args.bmc_timeout
        last_enter = 0.0
        bmc.sendline("")

        while time.time() < deadline and not bmc_ready:
            try:
                idx = bmc.expect([
                    BMC_PROMPT_RE,
                    BMC_USER_PROMPT_RE,
                    r"login:\s*",
                    r"[Pp]assword:\s*",
                    r"RScmCli#\s*",
                    r"Shell>\s*",
                    r"start[_ ]serial[_ ]session.*(failed|fail|error)",
                    pexpect.TIMEOUT,
                    pexpect.EOF,
                ], timeout=2)
                if idx == 0:
                    bmc_ready = True
                    break
                if idx == 1:
                    # BMC may land at a non-root shell. Become root before i2c read.
                    bmc.sendline("sudo -i")
                    continue
                if idx == 2:
                    bmc.sendline("root")
                    continue
                if idx == 3:
                    bmc.sendline(args.bmc_password)
                    continue
                if idx == 4:
                    # Probably still at RM prompt or session did not attach yet. Wake again.
                    bmc.sendline("")
                    continue
                if idx == 5:
                    bmc_problem = "BMC 2200 landed in Shell>, not OpenBMC Linux"
                    break
                if idx == 6:
                    bmc_problem = "start serial session -p 2200 failed"
                    break
                if idx == 7:
                    now = time.time()
                    if now - last_enter >= 1:
                        bmc.sendline("")
                        last_enter = now
                    continue
                if idx == 8:
                    bmc_problem = "EOF while waiting for BMC 2200"
                    break
            except Exception as exc:
                bmc_problem = f"Exception while waiting for BMC 2200: {exc}"
                break

        if not bmc_ready:
            return "BLUE_RED", bmc_problem or "Cannot login BMC 2200", BLUE_RED_ACTION

        progress(args, f"{plan.location}: BMC 2200 prompt OK, checking A1 register")
        # Read A1 directly if possible. Use explicit begin/end markers so
        # serial echo or prompt matching does not hide the i2cget result.
        reg_cmd = (
            "printf '\\n__A1_BEGIN__\\n'; "
            "v=$(i2cget -f -y 8 0x0b 0xa1 2>/dev/null || true); "
            "echo __A1_VALUE__ $v; "
            "echo __DUMP_A0__; "
            "i2cdump -f -y 8 0x0b 2>/dev/null | sed -n '/^a0:/p' || true; "
            "echo __A1_END__"
        )
        bmc.sendline(reg_cmd)
        try:
            bmc.expect("__A1_END__", timeout=args.bmc_register_timeout)
            reg_text = (bmc.before or "") + (bmc.after or "")
            # Best effort: consume prompt after marker, but do not fail if prompt is slow.
            try:
                bmc.expect(BMC_PROMPT_RE, timeout=5)
                reg_text += (bmc.before or "")
            except Exception:
                pass
        except Exception as exc:
            return "BMC_REG_FAIL", f"BMC 2200 login OK but cannot read A1 register: {exc}", "TE check manually"

        a1 = parse_a1_register(reg_text)
        if a1 == "0f":
            progress(args, f"{plan.location}: S15")
            return "S15", "A1=0f / S15", "TE check manually"
        if a1:
            progress(args, f"{plan.location}: BMC A1={a1}")
            return f"BMC_A1_{a1}", f"A1={a1}", "TE check manually"
        return "BMC_REG_FAIL", "BMC 2200 login OK but A1 register not parsed", "TE check manually"
    finally:
        try:
            bmc.close(force=True)
        except Exception:
            pass

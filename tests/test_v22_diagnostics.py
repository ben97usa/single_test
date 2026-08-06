"""Characterization tests for v22.diagnostics using FakeSession/FakeSessionFactory.

Covers the state transitions CLAUDE.md section 6 calls out as required
coverage for the session/diagnostic layer: login, password, continuation
prompt (Shell> landed), timeout-driven ENTER wake, and EOF - all without
touching a real PXE/RM/HOST/BMC.
"""

import argparse
import unittest

import fixtures as fx
from fake_session import FakeSession, FakeSessionFactory
from v22 import diagnostics
from v22 import models as v22models
from v22 import session as v22session


def make_args(**overrides):
    defaults = dict(
        shell_pci_timeout=90,
        jumpin_timeout=60,
        bmc_timeout=20,
        bmc_register_timeout=20,
        bmc_password="test-password-not-real",
        quiet=True,
        attempt_label="",
    )
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


class CheckUefiShellPciTests(unittest.TestCase):
    def test_missing_6_8_result(self):
        child = FakeSession([
            {"kind": "match", "index": 0, "before": "", "after": "Shell> "},
            {"kind": "match", "index": 0, "before": fx.PCI_MISSING_6_8, "after": "Shell> "},
        ])
        plan = argparse.Namespace(location="Q03116")
        result, message, action = diagnostics.check_uefi_shell_pci(child, plan, make_args(), lambda msg: None)
        self.assertEqual(result, "MISSING_6_8")
        self.assertEqual(action, v22models.MISSING_6_8_ACTION)

    def test_pci_command_exception_is_shell_pci_fail(self):
        child = FakeSession([
            {"kind": "timeout", "before": ""},
            {"kind": "timeout", "before": ""},
        ])
        plan = argparse.Namespace(location="Q03116")
        result, message, action = diagnostics.check_uefi_shell_pci(child, plan, make_args(), lambda msg: None)
        self.assertEqual(result, "SHELL_PCI_FAIL")
        self.assertIn("Cannot run pci in UEFI Shell", message)


class CheckBmc2200Tests(unittest.TestCase):
    def _run(self, script, args=None):
        factory = FakeSessionFactory([FakeSession(script)])
        original_spawn_bash = v22session.spawn_bash
        diagnostics.session.spawn_bash = factory
        try:
            plan = v22models.NodePlan(
                location="Q04101", virtual_rack=4, uut_slot=1,
                physical_rack=3, physical_slot=31, pxe_group="PXE58",
            )
            return diagnostics.check_bmc_2200(
                plan, args or make_args(), "03", 1, None, lambda msg: None
            ), factory
        finally:
            diagnostics.session.spawn_bash = original_spawn_bash

    def test_immediate_ready_then_a1_0f_is_s15(self):
        script = [
            {"kind": "match", "index": 0, "before": ""},  # RScmCli# reached
            {"kind": "match", "index": 0, "before": ""},  # BMC_PROMPT_RE immediately ready
            {"kind": "match", "index": 0, "before": fx.A1_MARKER_FORMAT, "after": ""},  # __A1_END__ read
            {"kind": "match", "index": 0, "before": ""},  # best-effort prompt consume
        ]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "S15")
        self.assertEqual(message, "A1=0f / S15")

    def test_a1_other_value_is_bmc_a1_prefixed(self):
        script = [
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "match", "index": 0, "before": fx.A1_I2CGET_BARE_HEX, "after": ""},
            {"kind": "match", "index": 0, "before": ""},
        ]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "BMC_A1_2a")

    def test_cannot_reach_rscmcli_is_blue_red(self):
        script = [{"kind": "timeout", "before": ""}]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "BLUE_RED")
        self.assertIn("Cannot reach RScmCli", message)
        self.assertEqual(action, v22models.BLUE_RED_ACTION)

    def test_login_then_password_then_ready(self):
        script = [
            {"kind": "match", "index": 0, "before": ""},  # RScmCli# reached
            {"kind": "match", "index": 2, "before": ""},  # login:
            {"kind": "match", "index": 3, "before": ""},  # password:
            {"kind": "match", "index": 0, "before": ""},  # BMC prompt ready
            {"kind": "match", "index": 0, "before": fx.A1_MARKER_FORMAT, "after": ""},
            {"kind": "match", "index": 0, "before": ""},
        ]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "S15")

    def test_landing_in_shell_is_blue_red(self):
        script = [
            {"kind": "match", "index": 0, "before": ""},  # RScmCli# reached
            {"kind": "match", "index": 5, "before": ""},  # Shell> - wrong session type
        ]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "BLUE_RED")
        self.assertIn("Shell>", message)

    def test_eof_while_waiting_is_blue_red(self):
        script = [
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "eof", "before": ""},
        ]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "BLUE_RED")
        self.assertIn("EOF while waiting for BMC 2200", message)

    def test_register_read_failure_is_bmc_reg_fail(self):
        script = [
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "timeout", "before": ""},  # __A1_END__ never arrives
        ]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "BMC_REG_FAIL")
        self.assertIn("cannot read A1 register", message)

    def test_unparseable_register_is_bmc_reg_fail(self):
        script = [
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "match", "index": 0, "before": fx.A1_UNPARSEABLE, "after": ""},
            {"kind": "match", "index": 0, "before": ""},
        ]
        (result, message, action), _ = self._run(script)
        self.assertEqual(result, "BMC_REG_FAIL")
        self.assertIn("A1 register not parsed", message)


if __name__ == "__main__":
    unittest.main()

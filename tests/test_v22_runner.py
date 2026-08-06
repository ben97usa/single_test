"""Characterization tests for v22.runner.run_one_node using FakeSession/
FakeSessionFactory - covers the key decision branches of the state machine
without ever touching a real PXE/RM/HOST/BMC.

This is representative coverage of the most important branches (CLAUDE.md
section 6: "prompt timeout, EOF, login... state transitions" and "retryable
vs non-retryable classification"), not an exhaustive walk of every line in
the ~450-line V21 run_one_node - see the final report for what is and is not
covered here.
"""

import argparse
import csv
import tempfile
import unittest
from pathlib import Path

import fixtures as fx
from fake_session import FakeSession, FakeSessionFactory
from v22 import runner
from v22.models import NodePlan


def make_args(tmpdir: str, **overrides):
    defaults = dict(
        rm=1,
        log_dir=tmpdir,
        attempt_label="",
        test="",
        log_file=None,
        check_pxe=True,
        jumpin_timeout=60,
        system_info_timeout=90,
        host_timeout=6,
        progress_interval=20,
        host_enter_interval=1,
        no_auto_console=False,
        skip_runin_partnerdiag_all=True,
        workdir="/test/C4A14",
        startup_cmd="./startup_m3 -s",
        menu_timeout=420,
        test_timeout=1800,
        early_fail_exit=True,
        early_fail_wait=15,
        quiet=True,
        shell_pci_timeout=90,
        bmc_timeout=20,
        bmc_register_timeout=20,
        bmc_password="test-password-not-real",
    )
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


PLAN_Q03116 = NodePlan(
    location="Q03116", virtual_rack=3, uut_slot=16,
    physical_rack=3, physical_slot=16, pxe_group="PXE58",
)


class RunnerScenarioTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.summary_path = Path(self.tmpdir.name) / "summary.tsv"
        self._original_spawn_bash = runner.session.spawn_bash
        self._original_sleep = runner.time.sleep
        runner.time.sleep = lambda _s: None  # no real delays in tests
        self.addCleanup(self._restore)

    def _restore(self):
        runner.session.spawn_bash = self._original_spawn_bash
        runner.time.sleep = self._original_sleep

    def _install_sessions(self, *sessions):
        factory = FakeSessionFactory(list(sessions))
        runner.session.spawn_bash = factory
        return factory

    def _read_tsv_rows(self):
        with self.summary_path.open(encoding="utf-8") as f:
            return list(csv.reader(f, delimiter="\t"))


class SkipWrongPxeTests(RunnerScenarioTestCase):
    def test_skip_wrong_pxe_never_spawns(self):
        original_detect = runner.detect_pxe_group
        runner.detect_pxe_group = lambda: "PXE50"
        self._install_sessions()  # empty: any spawn attempt raises AssertionError
        try:
            args = make_args(self.tmpdir.name)
            rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        finally:
            runner.detect_pxe_group = original_detect
        self.assertEqual(rr.result, "SKIP_WRONG_PXE")
        self.assertIn("belongs to PXE58", rr.fail_message)


class SpawnFailTests(RunnerScenarioTestCase):
    def test_spawn_exception_is_spawn_fail(self):
        def raising_spawn_bash(cmd, timeout=30):
            raise OSError("no pty available")

        runner.session.spawn_bash = raising_spawn_bash
        args = make_args(self.tmpdir.name)
        rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        self.assertEqual(rr.result, "SPAWN_FAIL")
        self.assertIn("no pty available", rr.fail_message)


class JumpinFailureTests(RunnerScenarioTestCase):
    def test_jumpin_timeout(self):
        self._install_sessions(FakeSession([{"kind": "timeout", "before": ""}]))
        args = make_args(self.tmpdir.name)
        rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        self.assertEqual(rr.result, "JUMPIN_TIMEOUT")

    def test_jumpin_eof(self):
        self._install_sessions(FakeSession([{"kind": "eof", "before": ""}]))
        args = make_args(self.tmpdir.name)
        rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        self.assertEqual(rr.result, "JUMPIN_EOF")


class HostFailToBmcFallbackTests(RunnerScenarioTestCase):
    def test_host_eof_falls_back_to_bmc_and_reports_blue_red(self):
        main_child = FakeSession([
            {"kind": "match", "index": 0, "before": ""},  # RScmCli#
            {"kind": "match", "index": 0, "before": ""},  # show system info
            {"kind": "eof", "before": ""},  # HOST wait loop: EOF
        ])
        bmc_child = FakeSession([
            {"kind": "timeout", "before": ""},  # BMC jumpin cannot reach RScmCli
        ])
        self._install_sessions(main_child, bmc_child)
        args = make_args(self.tmpdir.name)
        rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        self.assertEqual(rr.result, "BLUE_RED")


class NoTestNameTests(RunnerScenarioTestCase):
    def test_no_test_name_when_nothing_to_parse(self):
        main_child = FakeSession([
            {"kind": "match", "index": 0, "before": ""},  # RScmCli#
            {"kind": "match", "index": 0, "before": ""},  # show system info
            {"kind": "match", "index": 0, "before": ""},  # HOST ready
        ])
        self._install_sessions(main_child)
        args = make_args(self.tmpdir.name, no_auto_console=True)
        rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        self.assertEqual(rr.result, "NO_TEST_NAME")


class SkipRuninTests(RunnerScenarioTestCase):
    def test_skip_runin_partnerdiag_all(self):
        main_child = FakeSession([
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "match", "index": 0, "before": ""},
            {"kind": "match", "index": 0, "before": ""},
        ])
        self._install_sessions(main_child)
        args = make_args(self.tmpdir.name, test="runin_partnerdiag_all", skip_runin_partnerdiag_all=True)
        rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        self.assertEqual(rr.result, "SKIP_RUNIN")
        self.assertEqual(rr.test_name, "runin_partnerdiag_all")


class MenuTimeoutTests(RunnerScenarioTestCase):
    def test_menu_timeout_with_zero_timeout_budget(self):
        main_child = FakeSession([
            {"kind": "match", "index": 0, "before": ""},  # RScmCli#
            {"kind": "match", "index": 0, "before": ""},  # show system info
            {"kind": "match", "index": 0, "before": ""},  # HOST ready
            {"kind": "match", "index": 0, "before": ""},  # cd workdir
        ])
        self._install_sessions(main_child)
        # menu_timeout=0 forces collect_until_menu_prompt's very first
        # deadline check to fire before consuming any expect() step.
        args = make_args(self.tmpdir.name, test="pcie_gp_fw_chk", menu_timeout=0)
        rr = runner.run_one_node(PLAN_Q03116, args, self.summary_path)
        self.assertEqual(rr.result, "MENU_TIMEOUT")


class FullHappyPathTests(RunnerScenarioTestCase):
    def _run_to_menu_and_execute(self, final_before_text: str):
        main_child = FakeSession([
            {"kind": "match", "index": 0, "before": ""},  # RScmCli#
            {"kind": "match", "index": 0, "before": ""},  # show system info
            {"kind": "match", "index": 0, "before": ""},  # HOST ready
            {"kind": "match", "index": 0, "before": ""},  # cd workdir
            {"kind": "match", "index": 0, "before": "", "after": fx.MENU_TEXT_SIMPLE},  # menu detected
            {"kind": "match", "index": 0, "before": final_before_text, "after": ""},  # test finished
        ])
        self._install_sessions(main_child)
        args = make_args(self.tmpdir.name, test="pcie_gp_fw_chk")
        return runner.run_one_node(PLAN_Q03116, args, self.summary_path)

    def test_pass_path(self):
        rr = self._run_to_menu_and_execute(fx.PASS_TEXT)
        self.assertEqual(rr.result, "PASS")
        self.assertEqual(rr.test_name, "pcie_gp_fw_chk")
        self.assertEqual(rr.test_index, "02")

    def test_fail_path_captures_full_fail_line(self):
        rr = self._run_to_menu_and_execute(fx.DETAILED_FAIL_PLUS_SUITE_SUMMARY)
        self.assertEqual(rr.result, "FAIL")
        self.assertIn("link width x4 expected x8", rr.fail_message)

    def test_result_is_written_to_tsv_summary(self):
        self._run_to_menu_and_execute(fx.PASS_TEXT)
        rows = self._read_tsv_rows()
        result_col = rows[0].index("Single Test Result")
        self.assertEqual(rows[1][result_col], "PASS")


if __name__ == "__main__":
    unittest.main()

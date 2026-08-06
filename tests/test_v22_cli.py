"""Characterization tests for v22.cli - argument-parser parity with V21, and
proof that --dry-run never spawns a session or executes a rack command
(CLAUDE.md section 6: "Dry-run must not spawn a session or execute a rack
command"). All-offline: no PXE/RM/HOST/BMC/RACKLOG contact.
"""

import os
import sys
import unittest

from helpers import install_fake_pexpect, load_v21

install_fake_pexpect()  # v22.cli imports v22.runner, which needs pexpect

from v22 import cli as v22cli  # noqa: E402 - must follow install_fake_pexpect()

v21 = load_v21()


# --bmc-password is a deliberate, approved compatibility deviation: V21
# hard-codes a real password default; V22 reads BMC_PASSWORD from the
# environment and hard-codes no password at all (see v22/cli.py docstring).
# Every other flag/default must still match V21 exactly.
CREDENTIAL_MIGRATION_EXEMPT_KEYS = {"bmc_password"}


def _without_exempt_keys(namespace_dict):
    return {k: v for k, v in namespace_dict.items() if k not in CREDENTIAL_MIGRATION_EXEMPT_KEYS}


class ArgParserParityTests(unittest.TestCase):
    def test_no_argument_defaults_match_v21_exactly(self):
        v21_defaults = vars(v21.make_arg_parser().parse_args([]))
        v22_defaults = vars(v22cli.make_arg_parser().parse_args([]))
        self.assertEqual(_without_exempt_keys(v21_defaults), _without_exempt_keys(v22_defaults))

    def test_flag_backed_defaults_match_v21(self):
        argv = ["--loc", "Q03116", "--parallel", "--jobs", "4", "--no-early-fail-exit", "--no-check-pxe"]
        v21_ns = vars(v21.make_arg_parser().parse_args(argv))
        v22_ns = vars(v22cli.make_arg_parser().parse_args(argv))
        self.assertEqual(_without_exempt_keys(v21_ns), _without_exempt_keys(v22_ns))

    def test_bmc_password_has_no_hardcoded_secret_and_reads_env_var(self):
        original = os.environ.pop("BMC_PASSWORD", None)
        try:
            no_env_default = v22cli.make_arg_parser().parse_args(["--loc", "Q03116"]).bmc_password
            self.assertEqual(no_env_default, "")
            os.environ["BMC_PASSWORD"] = "test-only-value-not-real"
            with_env_default = v22cli.make_arg_parser().parse_args(["--loc", "Q03116"]).bmc_password
            self.assertEqual(with_env_default, "test-only-value-not-real")
        finally:
            if original is None:
                os.environ.pop("BMC_PASSWORD", None)
            else:
                os.environ["BMC_PASSWORD"] = original

    def test_hidden_host_retry_flag_still_present(self):
        # Suppressed from --help but must remain parseable for CLI compatibility.
        ns = v22cli.make_arg_parser().parse_args(["--loc", "Q03116", "--host-retry"])
        self.assertTrue(ns.host_retry)


class DryRunNeverSpawnsTests(unittest.TestCase):
    def test_dry_run_returns_zero_without_calling_run_one_node(self):
        def _forbidden_run_one_node(*_args, **_kwargs):
            raise AssertionError("run_one_node must not be called during --dry-run")

        original = v22cli.run_one_node
        original_argv = sys.argv
        v22cli.run_one_node = _forbidden_run_one_node
        sys.argv = ["single_test_runner_v22.py", "--loc", "Q03116", "--dry-run"]
        try:
            rc = v22cli.main()
        finally:
            v22cli.run_one_node = original
            sys.argv = original_argv
        self.assertEqual(rc, 0)

    def test_dry_run_works_for_rack_mode_too(self):
        def _forbidden_run_one_node(*_args, **_kwargs):
            raise AssertionError("run_one_node must not be called during --dry-run")

        original = v22cli.run_one_node
        original_argv = sys.argv
        v22cli.run_one_node = _forbidden_run_one_node
        sys.argv = ["single_test_runner_v22.py", "--rack", "Q09", "--dry-run"]
        try:
            rc = v22cli.main()
        finally:
            v22cli.run_one_node = original
            sys.argv = original_argv
        self.assertEqual(rc, 0)


class LocationListParsingTests(unittest.TestCase):
    def test_parity_with_v21_on_pasted_text(self):
        text = "Q09101,Q09102 Q09103\nq09104"
        self.assertEqual(v21.parse_location_list_text(text), v22cli.parse_location_list_text(text))


if __name__ == "__main__":
    unittest.main()

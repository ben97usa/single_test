"""Characterization tests for v22.parsers - the ported, standalone V22 module.

Mirrors tests/test_parsers.py's coverage but targets v22.parsers directly,
and imports it with NO pexpect stub installed - proving this module has no
pexpect dependency at all. All-offline: no PXE/RM/HOST/BMC/RACKLOG contact.
"""

import unittest

import fixtures as fx
import helpers  # noqa: F401 - imported for its sys.path side effect only

from v22 import parsers as v22parsers
from v22 import models as v22models


class ExtractFailedTestTests(unittest.TestCase):
    def test_explicit_fail_colon_name(self):
        name, _ = v22parsers.extract_failed_test(fx.EXPLICIT_FAIL_LINE)
        self.assertEqual(name, "pcie_gp_fw_chk")

    def test_explicit_error_colon_name(self):
        name, _ = v22parsers.extract_failed_test(fx.EXPLICIT_ERROR_LINE)
        self.assertEqual(name, "bmc_sdr_chk")

    def test_assertion_error_format(self):
        name, _ = v22parsers.extract_failed_test(fx.ASSERTION_ERROR_FORMAT)
        self.assertEqual(name, "uut_reboot")

    def test_failed_with_code_format(self):
        name, _ = v22parsers.extract_failed_test(fx.FAILED_WITH_CODE_FORMAT)
        self.assertEqual(name, "runin_partnerdiag_all")

    def test_start_end_fallback_with_bare_fail_marker(self):
        name, idx = v22parsers.extract_failed_test(fx.START_END_FALLBACK_NO_EXPLICIT_NAME)
        self.assertEqual(name, "pcie_gp_fw_chk")
        self.assertEqual(idx, "9")

    def test_timestamped_error_is_never_a_test_name(self):
        name, _ = v22parsers.extract_failed_test(fx.TIMESTAMPED_ERROR_FALSE_POSITIVE)
        self.assertIsNone(name)

    def test_timestamped_error_does_not_shadow_a_real_fail(self):
        name, _ = v22parsers.extract_failed_test(fx.TIMESTAMPED_ERROR_WITH_REAL_FAIL)
        self.assertEqual(name, "pcie_gp_fw_chk")

    def test_no_failure_returns_none(self):
        name, idx = v22parsers.extract_failed_test(fx.NO_FAILURE_AT_ALL)
        self.assertIsNone(name)
        self.assertIsNone(idx)


class ParseMenuTests(unittest.TestCase):
    def test_simple_menu_maps_name_to_single_index(self):
        menu = v22parsers.parse_menu(fx.MENU_TEXT_SIMPLE)
        self.assertEqual(menu["pcie_gp_fw_chk"], ["02"])

    def test_duplicate_name_collects_all_indexes(self):
        menu = v22parsers.parse_menu(fx.MENU_TEXT_DUPLICATE)
        self.assertEqual(menu["bmc_sdr_chk"], ["03", "42"])


class ChooseTestIndexTests(unittest.TestCase):
    def test_duplicate_without_valid_hint_selects_highest_index(self):
        menu = v22parsers.parse_menu(fx.MENU_TEXT_DUPLICATE)
        idx, msg = v22parsers.choose_test_index(menu, "bmc_sdr_chk", None)
        self.assertEqual(idx, "42")
        self.assertIn("DUPLICATE_USED_HIGHEST", msg)

    def test_old_index_hint_used_when_present(self):
        menu = v22parsers.parse_menu(fx.MENU_TEXT_DUPLICATE)
        idx, msg = v22parsers.choose_test_index(menu, "bmc_sdr_chk", "03")
        self.assertEqual(idx, "03")
        self.assertEqual(msg, "OK")


class ParseSnFromSystemInfoTests(unittest.TestCase):
    def test_serialnumber_colon_format(self):
        self.assertEqual(v22parsers.parse_sn_from_system_info(fx.SYSINFO_SERIALNUMBER_COLON), "P00TEST0001")

    def test_no_match_returns_unknown_sn(self):
        self.assertEqual(v22parsers.parse_sn_from_system_info(fx.SYSINFO_NO_MATCH), "UNKNOWN_SN")


class ParseSfValueTests(unittest.TestCase):
    def test_dict_style(self):
        self.assertEqual(v22parsers.parse_sf_value(fx.SF_DICT_STYLE_TEXT, "QCISN"), "P00TEST0005")


class ExtractFullFailLineTests(unittest.TestCase):
    def test_prefers_detailed_line_over_suite_summary_line(self):
        line = v22parsers.extract_full_fail_line(fx.DETAILED_FAIL_PLUS_SUITE_SUMMARY)
        self.assertIn("link width x4 expected x8", line)
        self.assertNotIn("===T6T FAT test FAIL===", line)

    def test_line_is_not_truncated(self):
        long_detail = "x" * 500
        text = f"[FAIL] pcie_gp_fw_chk: {long_detail}\n"
        line = v22parsers.extract_full_fail_line(text)
        self.assertIn(long_detail, line)


class ExtractResultClassificationTests(unittest.TestCase):
    def test_detailed_fail_line_classified_as_fail(self):
        result, fail_message, action = v22parsers.extract_result(fx.DETAILED_FAIL_PLUS_SUITE_SUMMARY)
        self.assertEqual(result, "FAIL")
        self.assertIn("link width x4 expected x8", fail_message)

    def test_pass_text_classified_as_pass(self):
        result, fail_message, action = v22parsers.extract_result(fx.PASS_TEXT)
        self.assertEqual(result, "PASS")

    def test_timeout_text_classified_as_timeout(self):
        result, _, _ = v22parsers.extract_result(fx.TIMEOUT_TEXT)
        self.assertEqual(result, "TIMEOUT")

    def test_end_only_is_unknown_not_pass_or_fail(self):
        result, _, _ = v22parsers.extract_result(fx.END_ONLY_NO_SUMMARY)
        self.assertEqual(result, "UNKNOWN")

    def test_no_markers_at_all_is_unknown(self):
        result, _, _ = v22parsers.extract_result(fx.UNKNOWN_TEXT_NO_MARKERS_AT_ALL)
        self.assertEqual(result, "UNKNOWN")


class UefiShellPciDiagnosisTests(unittest.TestCase):
    def test_missing_6_8_direct_jump(self):
        result, _, action = v22parsers.analyze_uefi_shell_pci(fx.PCI_MISSING_6_8)
        self.assertEqual(result, "MISSING_6_8")
        self.assertEqual(action, v22models.MISSING_6_8_ACTION)

    def test_gp_riser_direct_jump(self):
        result, _, action = v22parsers.analyze_uefi_shell_pci(fx.PCI_GP_RISER)
        self.assertEqual(result, "GP_RISER")
        self.assertEqual(action, v22models.GP_RISER_ACTION)

    def test_normal_topology_is_ok(self):
        result, _, _ = v22parsers.analyze_uefi_shell_pci(fx.PCI_NORMAL_TOPOLOGY)
        self.assertEqual(result, "SHELL_PCI_OK")

    def test_unparseable_output_is_shell_pci_fail(self):
        result, _, _ = v22parsers.analyze_uefi_shell_pci(fx.PCI_UNPARSEABLE)
        self.assertEqual(result, "SHELL_PCI_FAIL")


class A1RegisterParsingTests(unittest.TestCase):
    def test_marker_value_format(self):
        self.assertEqual(v22parsers.parse_a1_register(fx.A1_MARKER_FORMAT), "0f")

    def test_i2cget_bare_hex_format(self):
        self.assertEqual(v22parsers.parse_a1_register(fx.A1_I2CGET_BARE_HEX), "2a")

    def test_i2cdump_a0_row_format(self):
        self.assertEqual(v22parsers.parse_a1_register(fx.A1_I2CDUMP_ROW), "3f")

    def test_unparseable_returns_empty_string(self):
        self.assertEqual(v22parsers.parse_a1_register(fx.A1_UNPARSEABLE), "")


if __name__ == "__main__":
    unittest.main()

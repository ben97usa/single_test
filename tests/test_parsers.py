"""Characterization tests: log parsing, menu mapping, result classification,
UEFI PCI diagnosis, and BMC A1 register parsing in V21 (single_test_runner.py).

All-offline: fixtures are sanitized text captured/re-created to match V21's
documented formats (CLAUDE.md section 4). No PXE/RM/HOST/BMC/RACKLOG contact.
"""

import unittest

import fixtures as fx
from helpers import load_v21

v21 = load_v21()


class ExtractFailedTestTests(unittest.TestCase):
    def test_explicit_fail_colon_name(self):
        name, _ = v21.extract_failed_test(fx.EXPLICIT_FAIL_LINE)
        self.assertEqual(name, "pcie_gp_fw_chk")

    def test_explicit_error_colon_name(self):
        name, _ = v21.extract_failed_test(fx.EXPLICIT_ERROR_LINE)
        self.assertEqual(name, "bmc_sdr_chk")

    def test_assertion_error_format(self):
        name, _ = v21.extract_failed_test(fx.ASSERTION_ERROR_FORMAT)
        self.assertEqual(name, "uut_reboot")

    def test_failed_with_code_format(self):
        name, _ = v21.extract_failed_test(fx.FAILED_WITH_CODE_FORMAT)
        self.assertEqual(name, "runin_partnerdiag_all")

    def test_start_end_fallback_with_bare_fail_marker(self):
        name, idx = v21.extract_failed_test(fx.START_END_FALLBACK_NO_EXPLICIT_NAME)
        self.assertEqual(name, "pcie_gp_fw_chk")
        self.assertEqual(idx, "9")

    def test_timestamped_error_is_never_a_test_name(self):
        # Regression guard for the V18/V19 fix: "ERROR:2026-07-11 ..." must
        # never be interpreted as test name "2026".
        name, _ = v21.extract_failed_test(fx.TIMESTAMPED_ERROR_FALSE_POSITIVE)
        self.assertNotEqual(name, "2026")
        # No other valid failure marker exists in this fixture, so no name
        # should be extracted at all.
        self.assertIsNone(name)

    def test_timestamped_error_does_not_shadow_a_real_fail(self):
        name, _ = v21.extract_failed_test(fx.TIMESTAMPED_ERROR_WITH_REAL_FAIL)
        self.assertEqual(name, "pcie_gp_fw_chk")

    def test_no_failure_returns_none(self):
        name, idx = v21.extract_failed_test(fx.NO_FAILURE_AT_ALL)
        self.assertIsNone(name)
        self.assertIsNone(idx)

    def test_empty_text_returns_none(self):
        name, idx = v21.extract_failed_test("")
        self.assertIsNone(name)
        self.assertIsNone(idx)


class ParseMenuTests(unittest.TestCase):
    def test_simple_menu_maps_name_to_single_index(self):
        menu = v21.parse_menu(fx.MENU_TEXT_SIMPLE)
        self.assertEqual(menu["uut_reboot"], ["01"])
        self.assertEqual(menu["pcie_gp_fw_chk"], ["02"])
        self.assertEqual(menu["bmc_sdr_chk"], ["03"])

    def test_duplicate_name_collects_all_indexes(self):
        menu = v21.parse_menu(fx.MENU_TEXT_DUPLICATE)
        self.assertEqual(menu["bmc_sdr_chk"], ["03", "42"])


class ChooseTestIndexTests(unittest.TestCase):
    def test_single_match_uses_that_index(self):
        menu = v21.parse_menu(fx.MENU_TEXT_SIMPLE)
        idx, msg = v21.choose_test_index(menu, "pcie_gp_fw_chk", None)
        self.assertEqual(idx, "02")
        self.assertEqual(msg, "OK")

    def test_old_index_hint_used_when_present_in_live_menu(self):
        menu = v21.parse_menu(fx.MENU_TEXT_DUPLICATE)
        idx, msg = v21.choose_test_index(menu, "bmc_sdr_chk", "03")
        self.assertEqual(idx, "03")
        self.assertEqual(msg, "OK")

    def test_duplicate_without_valid_hint_selects_highest_index(self):
        menu = v21.parse_menu(fx.MENU_TEXT_DUPLICATE)
        idx, msg = v21.choose_test_index(menu, "bmc_sdr_chk", None)
        self.assertEqual(idx, "42")
        self.assertIn("DUPLICATE_USED_HIGHEST", msg)

    def test_stale_hint_not_in_live_menu_falls_back_to_highest(self):
        menu = v21.parse_menu(fx.MENU_TEXT_DUPLICATE)
        idx, msg = v21.choose_test_index(menu, "bmc_sdr_chk", "99")
        self.assertEqual(idx, "42")
        self.assertIn("DUPLICATE_USED_HIGHEST", msg)

    def test_name_not_in_menu_fails(self):
        menu = v21.parse_menu(fx.MENU_TEXT_SIMPLE)
        idx, msg = v21.choose_test_index(menu, "not_a_real_test", None)
        self.assertIsNone(idx)
        self.assertIn("not found", msg)


class ParseSnFromSystemInfoTests(unittest.TestCase):
    def test_serialnumber_colon_format(self):
        self.assertEqual(v21.parse_sn_from_system_info(fx.SYSINFO_SERIALNUMBER_COLON), "P00TEST0001")

    def test_serial_number_spaced_format(self):
        self.assertEqual(v21.parse_sn_from_system_info(fx.SYSINFO_SERIAL_NUMBER_SPACED), "P00TEST0002")

    def test_csn_equals_format(self):
        self.assertEqual(v21.parse_sn_from_system_info(fx.SYSINFO_CSN_EQUALS), "P00TEST0003")

    def test_qcisn_colon_format(self):
        self.assertEqual(v21.parse_sn_from_system_info(fx.SYSINFO_QCISN_COLON), "P00TEST0004")

    def test_no_match_returns_unknown_sn(self):
        self.assertEqual(v21.parse_sn_from_system_info(fx.SYSINFO_NO_MATCH), "UNKNOWN_SN")


class ParseSfValueTests(unittest.TestCase):
    """parse_sf_value is the separate parser run_one_node uses against the live
    startup_m3 menu text to recover MBSN/QCISN/CSN - it supports quoted
    dict-style and JSON-style keys that parse_sn_from_system_info does not."""

    def test_dict_style(self):
        self.assertEqual(v21.parse_sf_value(fx.SF_DICT_STYLE_TEXT, "QCISN"), "P00TEST0005")
        self.assertEqual(v21.parse_sf_value(fx.SF_DICT_STYLE_TEXT, "MBSN"), "M00TEST0005")

    def test_json_style(self):
        self.assertEqual(v21.parse_sf_value(fx.SF_JSON_STYLE_TEXT, "QCISN"), "P00TEST0006")
        self.assertEqual(v21.parse_sf_value(fx.SF_JSON_STYLE_TEXT, "MBSN"), "M00TEST0006")

    def test_keyvalue_style(self):
        self.assertEqual(v21.parse_sf_value(fx.SF_KEYVALUE_STYLE_TEXT, "QCISN"), "P00TEST0007")
        self.assertEqual(v21.parse_sf_value(fx.SF_KEYVALUE_STYLE_TEXT, "MBSN"), "M00TEST0007")

    def test_missing_key_returns_empty_string(self):
        self.assertEqual(v21.parse_sf_value(fx.SF_KEYVALUE_STYLE_TEXT, "NOTAKEY"), "")


class ExtractFullFailLineTests(unittest.TestCase):
    def test_prefers_detailed_line_over_suite_summary_line(self):
        line = v21.extract_full_fail_line(fx.DETAILED_FAIL_PLUS_SUITE_SUMMARY)
        self.assertIn("link width x4 expected x8", line)
        self.assertNotIn("===T6T FAT test FAIL===", line)

    def test_line_is_not_truncated(self):
        long_detail = "x" * 500
        text = f"[FAIL] pcie_gp_fw_chk: {long_detail}\n"
        line = v21.extract_full_fail_line(text)
        self.assertIn(long_detail, line)

    def test_ansi_codes_stripped(self):
        line = v21.extract_full_fail_line(fx.FAIL_LINE_WITH_ANSI_CODES)
        self.assertNotIn("\x1b", line)
        self.assertTrue(line.startswith("[FAIL]"))

    def test_no_fail_marker_returns_empty(self):
        self.assertEqual(v21.extract_full_fail_line(fx.PASS_TEXT), "")


class ExtractResultClassificationTests(unittest.TestCase):
    def test_detailed_fail_line_classified_as_fail(self):
        result, fail_message, action = v21.extract_result(fx.DETAILED_FAIL_PLUS_SUITE_SUMMARY)
        self.assertEqual(result, "FAIL")
        self.assertIn("link width x4 expected x8", fail_message)
        self.assertEqual(action, "TE next action / send to debug")

    def test_pass_text_classified_as_pass(self):
        result, fail_message, action = v21.extract_result(fx.PASS_TEXT)
        self.assertEqual(result, "PASS")
        self.assertEqual(fail_message, "")

    def test_timeout_text_classified_as_timeout(self):
        result, fail_message, action = v21.extract_result(fx.TIMEOUT_TEXT)
        self.assertEqual(result, "TIMEOUT")

    def test_end_only_is_unknown_not_pass_or_fail(self):
        result, fail_message, action = v21.extract_result(fx.END_ONLY_NO_SUMMARY)
        self.assertEqual(result, "UNKNOWN")
        self.assertNotEqual(result, "PASS")

    def test_no_markers_at_all_is_unknown(self):
        result, _, _ = v21.extract_result(fx.UNKNOWN_TEXT_NO_MARKERS_AT_ALL)
        self.assertEqual(result, "UNKNOWN")

    def test_error_colon_name_is_classified_as_fail(self):
        result, _, _ = v21.extract_result(fx.EXPLICIT_ERROR_LINE)
        self.assertEqual(result, "FAIL")


class UefiShellPciDiagnosisTests(unittest.TestCase):
    def test_missing_6_8_direct_jump(self):
        result, message, action = v21.analyze_uefi_shell_pci(fx.PCI_MISSING_6_8)
        self.assertEqual(result, "MISSING_6_8")
        self.assertEqual(action, v21.MISSING_6_8_ACTION)

    def test_gp_riser_direct_jump(self):
        result, message, action = v21.analyze_uefi_shell_pci(fx.PCI_GP_RISER)
        self.assertEqual(result, "GP_RISER")
        self.assertEqual(action, v21.GP_RISER_ACTION)

    def test_normal_topology_is_ok(self):
        result, message, action = v21.analyze_uefi_shell_pci(fx.PCI_NORMAL_TOPOLOGY)
        self.assertEqual(result, "SHELL_PCI_OK")

    def test_unparseable_output_is_shell_pci_fail(self):
        result, message, action = v21.analyze_uefi_shell_pci(fx.PCI_UNPARSEABLE)
        self.assertEqual(result, "SHELL_PCI_FAIL")


class A1RegisterParsingTests(unittest.TestCase):
    def test_marker_value_format(self):
        self.assertEqual(v21.parse_a1_register(fx.A1_MARKER_FORMAT), "0f")

    def test_i2cget_bare_hex_format(self):
        self.assertEqual(v21.parse_a1_register(fx.A1_I2CGET_BARE_HEX), "2a")

    def test_i2cdump_a0_row_format(self):
        # a0 row: byte offset +1 (second value after the "a0:" label) is A1.
        self.assertEqual(v21.parse_a1_register(fx.A1_I2CDUMP_ROW), "3f")

    def test_unparseable_returns_empty_string(self):
        self.assertEqual(v21.parse_a1_register(fx.A1_UNPARSEABLE), "")


if __name__ == "__main__":
    unittest.main()

"""Compatibility contract: v22.parsers must match V21 (single_test_runner.py)
output exactly, across every fixture used in the approved characterization
suite. All-offline: no PXE/RM/HOST/BMC/RACKLOG contact.
"""

import unittest

import fixtures as fx
from helpers import load_v21
from v22 import parsers as v22parsers

v21 = load_v21()

FAILED_TEST_FIXTURES = [
    fx.EXPLICIT_FAIL_LINE,
    fx.EXPLICIT_ERROR_LINE,
    fx.ASSERTION_ERROR_FORMAT,
    fx.FAILED_WITH_CODE_FORMAT,
    fx.START_END_FALLBACK_NO_EXPLICIT_NAME,
    fx.TIMESTAMPED_ERROR_FALSE_POSITIVE,
    fx.TIMESTAMPED_ERROR_WITH_REAL_FAIL,
    fx.NO_FAILURE_AT_ALL,
    "",
]

MENU_FIXTURES = [fx.MENU_TEXT_SIMPLE, fx.MENU_TEXT_DUPLICATE]

SYSINFO_FIXTURES = [
    fx.SYSINFO_SERIALNUMBER_COLON,
    fx.SYSINFO_SERIAL_NUMBER_SPACED,
    fx.SYSINFO_CSN_EQUALS,
    fx.SYSINFO_QCISN_COLON,
    fx.SYSINFO_NO_MATCH,
]

SF_VALUE_FIXTURES = [
    (fx.SF_DICT_STYLE_TEXT, "QCISN"),
    (fx.SF_DICT_STYLE_TEXT, "MBSN"),
    (fx.SF_JSON_STYLE_TEXT, "QCISN"),
    (fx.SF_KEYVALUE_STYLE_TEXT, "QCISN"),
]

FAIL_LINE_FIXTURES = [
    fx.DETAILED_FAIL_PLUS_SUITE_SUMMARY,
    fx.FAIL_LINE_WITH_ANSI_CODES,
    fx.PASS_TEXT,
]

RESULT_FIXTURES = [
    fx.DETAILED_FAIL_PLUS_SUITE_SUMMARY,
    fx.PASS_TEXT,
    fx.TIMEOUT_TEXT,
    fx.END_ONLY_NO_SUMMARY,
    fx.UNKNOWN_TEXT_NO_MARKERS_AT_ALL,
    fx.EXPLICIT_ERROR_LINE,
]

PCI_FIXTURES = [fx.PCI_MISSING_6_8, fx.PCI_GP_RISER, fx.PCI_NORMAL_TOPOLOGY, fx.PCI_UNPARSEABLE]

A1_FIXTURES = [fx.A1_MARKER_FORMAT, fx.A1_I2CGET_BARE_HEX, fx.A1_I2CDUMP_ROW, fx.A1_UNPARSEABLE]


class ParityTests(unittest.TestCase):
    def test_extract_failed_test_matches(self):
        for text in FAILED_TEST_FIXTURES:
            self.assertEqual(v21.extract_failed_test(text), v22parsers.extract_failed_test(text), msg=text)

    def test_parse_menu_matches(self):
        for text in MENU_FIXTURES:
            self.assertEqual(v21.parse_menu(text), v22parsers.parse_menu(text), msg=text)

    def test_choose_test_index_matches(self):
        menu = v21.parse_menu(fx.MENU_TEXT_DUPLICATE)
        for hint in (None, "03", "99"):
            self.assertEqual(
                v21.choose_test_index(menu, "bmc_sdr_chk", hint),
                v22parsers.choose_test_index(menu, "bmc_sdr_chk", hint),
                msg=hint,
            )

    def test_parse_sn_from_system_info_matches(self):
        for text in SYSINFO_FIXTURES:
            self.assertEqual(
                v21.parse_sn_from_system_info(text),
                v22parsers.parse_sn_from_system_info(text),
                msg=text,
            )

    def test_parse_sf_value_matches(self):
        for text, key in SF_VALUE_FIXTURES:
            self.assertEqual(
                v21.parse_sf_value(text, key),
                v22parsers.parse_sf_value(text, key),
                msg=f"{key} in {text}",
            )

    def test_extract_full_fail_line_matches(self):
        for text in FAIL_LINE_FIXTURES:
            self.assertEqual(
                v21.extract_full_fail_line(text),
                v22parsers.extract_full_fail_line(text),
                msg=text,
            )

    def test_extract_result_matches(self):
        for text in RESULT_FIXTURES:
            self.assertEqual(v21.extract_result(text), v22parsers.extract_result(text), msg=text)

    def test_analyze_uefi_shell_pci_matches(self):
        for text in PCI_FIXTURES:
            self.assertEqual(
                v21.analyze_uefi_shell_pci(text),
                v22parsers.analyze_uefi_shell_pci(text),
                msg=text,
            )

    def test_parse_a1_register_matches(self):
        for text in A1_FIXTURES:
            self.assertEqual(v21.parse_a1_register(text), v22parsers.parse_a1_register(text), msg=text)


if __name__ == "__main__":
    unittest.main()

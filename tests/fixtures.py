"""Sanitized text fixtures for V21 characterization tests.

All serial numbers, hostnames, and values below are fabricated for testing
and do not correspond to real units, racks, or credentials. Nothing here is
read from or written to real hardware.
"""

# --- extract_failed_test -----------------------------------------------

EXPLICIT_FAIL_LINE = """
[START] 12 - pcie_gp_fw_chk
some diagnostic output
FAIL: pcie_gp_fw_chk
[END] 12 - pcie_gp_fw_chk
"""

EXPLICIT_ERROR_LINE = """
[START] 7 - bmc_sdr_chk
ERROR: bmc_sdr_chk
[END] 7 - bmc_sdr_chk
"""

ASSERTION_ERROR_FORMAT = """
[START] 4 - uut_reboot
Traceback (most recent call last):
AssertionError: uut_reboot failed unexpectedly
[END] 4 - uut_reboot
"""

FAILED_WITH_CODE_FORMAT = """
[START] 9 - runin_partnerdiag_all
runin_partnerdiag_all failed with code 1
[END] 9 - runin_partnerdiag_all
"""

START_END_FALLBACK_NO_EXPLICIT_NAME = """
[START] 9 - pcie_gp_fw_chk
running sub-checks...
[FAIL]
[END] 9 - pcie_gp_fw_chk
FAILED (errors=1)
"""

# V18/V19 false-positive guard: a timestamped ERROR line must never be parsed
# as test name "2026".
TIMESTAMPED_ERROR_FALSE_POSITIVE = """
[START] 3 - bmc_chasis_intrusion_chk
ERROR:2026-07-11 10:22:03,551 some.module: connection reset
[END] 3 - bmc_chasis_intrusion_chk
"""

# Combination: a timestamped ERROR appears near a real explicit FAIL line;
# the real explicit test name must still be selected, not the timestamp.
TIMESTAMPED_ERROR_WITH_REAL_FAIL = """
[START] 5 - pcie_gp_fw_chk
ERROR:2026-07-11 10:22:03,551 some.module: connection reset
FAIL: pcie_gp_fw_chk
[END] 5 - pcie_gp_fw_chk
"""

NO_FAILURE_AT_ALL = """
[START] 2 - uut_reboot
[END] 2 - uut_reboot
[PASS]
"""

# --- startup_m3 single-test menu ----------------------------------------

MENU_TEXT_SIMPLE = """
Please index of test item you want to test:
(01) uut_reboot
(02) pcie_gp_fw_chk
(03) bmc_sdr_chk
(04) bmc_chasis_intrusion_chk
Please index of test item you want to test:
"""

# bmc_sdr_chk intentionally listed twice under two indexes.
MENU_TEXT_DUPLICATE = """
Please index of test item you want to test:
(01) uut_reboot
(03) bmc_sdr_chk
(30) pcie_gp_fw_chk
(42) bmc_sdr_chk
Please index of test item you want to test:
"""

# --- show system info / SN parsing ---------------------------------------

SYSINFO_SERIALNUMBER_COLON = "Board Info\nSerialNumber: P00TEST0001\nOther: x\n"
SYSINFO_SERIAL_NUMBER_SPACED = "Board Info\nSerial Number : P00TEST0002\nOther: x\n"
SYSINFO_CSN_EQUALS = "some line\nCSN=P00TEST0003\nmore\n"
# parse_sn_from_system_info's QCISN pattern matches "QCISN: value" / "QCISN=value",
# NOT the quoted dict-style key seen in parse_sf_value fixtures below.
SYSINFO_QCISN_COLON = "Board Info\nQCISN: P00TEST0004\nOther: x\n"
SYSINFO_NO_MATCH = "Board Info\nNothing useful here\n"

# --- parse_sf_value (used for MBSN/QCISN/CSN out of the live menu text) --

SF_DICT_STYLE_TEXT = "{'QCISN': 'P00TEST0005', 'MBSN': 'M00TEST0005'}\n"
SF_JSON_STYLE_TEXT = '{"QCISN": "P00TEST0006", "MBSN": "M00TEST0006"}\n'
SF_KEYVALUE_STYLE_TEXT = "QCISN=P00TEST0007 MBSN=M00TEST0007\n"

# --- complete [FAIL] line extraction / result classification -------------

DETAILED_FAIL_PLUS_SUITE_SUMMARY = """
[START] 6 - pcie_gp_fw_chk
[FAIL] pcie_gp_fw_chk: link width x4 expected x8 on slot 3, retimer 0x22 not detected
===T6T FAT test FAIL===
[END] 6 - pcie_gp_fw_chk
"""

FAIL_LINE_WITH_ANSI_CODES = (
    "\x1b[31m[FAIL]\x1b[0m pcie_gp_fw_chk: link training error on port 2\n"
)

PASS_TEXT = """
[START] 1 - uut_reboot
rebooting...
[END] 1 - uut_reboot
[PASS]
"""

TIMEOUT_TEXT = "waiting for response...\nTIMEOUT\n"

END_ONLY_NO_SUMMARY = """
[START] 8 - bmc_sdr_chk
some output with no final verdict
[END] 8 - bmc_sdr_chk
"""

UNKNOWN_TEXT_NO_MARKERS_AT_ALL = "random noise with no test markers\n"

# --- UEFI Shell `pci` diagnostic ------------------------------------------

# 06:00.0 followed directly by 08:00.0 with no child devices under 06 -> MISSING_6_8
PCI_MISSING_6_8 = """
Seg  Bus  Dev  Func
06   00   00    00 ==> Bridge Device - PCI/PCI bridge
08   00   00    00 ==> Bridge Device - PCI/PCI bridge
09   00   00    00 ==> Bridge Device - PCI/PCI bridge
"""

# 16:00.0 followed directly by 18:00.0 with no child devices under 16 -> GP_RISER
PCI_GP_RISER = """
Seg  Bus  Dev  Func
16   00   00    00 ==> Bridge Device - PCI/PCI bridge
18   00   00    00 ==> Bridge Device - PCI/PCI bridge
"""

# Normal topology: 06 has a child device before 08 appears -> SHELL_PCI_OK
PCI_NORMAL_TOPOLOGY = """
Seg  Bus  Dev  Func
06   00   00    00 ==> Bridge Device - PCI/PCI bridge
06   01   00    00 ==> Ethernet Controller
08   00   00    00 ==> Bridge Device - PCI/PCI bridge
16   00   00    00 ==> Bridge Device - PCI/PCI bridge
16   02   00    00 ==> Mass Storage Controller
18   00   00    00 ==> Bridge Device - PCI/PCI bridge
"""

PCI_UNPARSEABLE = "Shell> pci\nUnrecognized command or output format\n"

# --- BMC 2200 A1 register parsing -----------------------------------------

A1_MARKER_FORMAT = "__A1_BEGIN__\n__A1_VALUE__ 0x0f\n__DUMP_A0__\n__A1_END__\n"
A1_I2CGET_BARE_HEX = "__A1_BEGIN__\n0x2a\n__A1_END__\n"
A1_I2CDUMP_ROW = (
    "__A1_BEGIN__\n"
    "     0  1  2  3  4  5  6  7  8  9  a  b  c  d  e  f\n"
    "a0: 00 3f 11 22 33 44 55 66 77 88 99 aa bb cc dd ee\n"
    "__A1_END__\n"
)
A1_UNPARSEABLE = "__A1_BEGIN__\nno usable data here\n__A1_END__\n"

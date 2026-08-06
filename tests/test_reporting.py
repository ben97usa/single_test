"""Characterization tests: TSV summary schema/sanitization and parallel-retry
result classification in V21 (single_test_runner.py).

All-offline: writes go to a temporary directory only, never to a real
SINGLE_TEST_LOGS path. No PXE/RM/HOST/BMC/RACKLOG contact.
"""

import csv
import tempfile
import unittest
from pathlib import Path

from helpers import load_v21

v21 = load_v21()

EXPECTED_TSV_HEADER = [
    "Time", "PXE Host", "PXE Group", "RM", "Location", "Physical Rack", "Physical Slot",
    "UUTSN", "MBSN", "Test Item", "Test Index", "Single Test Result", "Fail Message",
    "Action", "Log File",
]


def make_run_result(**overrides) -> "v21.RunResult":
    defaults = dict(
        timestamp="2026-08-05 09:00:00",
        pxe_host="pxe-test-host",
        pxe_group="PXE58",
        rm=1,
        location="Q03116",
        physical_rack="03",
        physical_slot=16,
        sn="P00TEST0001",
        mbsn="M00TEST0001",
        test_name="pcie_gp_fw_chk",
        test_index="02",
        result="FAIL",
        fail_message="[FAIL] pcie_gp_fw_chk: link width x4 expected x8",
        action="TE next action / send to debug",
        log_file="/tmp/fake.log",
    )
    defaults.update(overrides)
    return v21.RunResult(**defaults)


class TsvSchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.summary_path = Path(self.tmpdir.name) / "summary_test.tsv"

    def test_header_written_on_first_append_only(self):
        v21.append_summary(self.summary_path, make_run_result())
        v21.append_summary(self.summary_path, make_run_result())
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        self.assertEqual(rows[0], EXPECTED_TSV_HEADER)
        # Header appears exactly once even though append_summary was called twice.
        self.assertEqual(rows.count(EXPECTED_TSV_HEADER), 1)
        self.assertEqual(len(rows), 3)  # header + 2 data rows

    def test_append_preserves_both_attempts(self):
        v21.append_summary(self.summary_path, make_run_result(result="FAIL"))
        v21.append_summary(self.summary_path, make_run_result(result="PASS"))
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        results_column = EXPECTED_TSV_HEADER.index("Single Test Result")
        data_rows_results = [r[results_column] for r in rows[1:]]
        self.assertEqual(data_rows_results, ["FAIL", "PASS"])

    def test_newlines_and_carriage_returns_are_replaced_with_spaces(self):
        dirty_message = "line one\nline two\r\nline three"
        v21.append_summary(self.summary_path, make_run_result(fail_message=dirty_message))
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        fail_col = EXPECTED_TSV_HEADER.index("Fail Message")
        stored = rows[1][fail_col]
        self.assertNotIn("\n", stored)
        self.assertNotIn("\r", stored)
        self.assertIn("line one", stored)
        self.assertIn("line two", stored)
        self.assertIn("line three", stored)

    def test_embedded_tab_is_preserved_via_csv_quoting_not_stripped(self):
        # append_summary only replaces \r and \n before writing
        # (str.replace("\r", " ").replace("\n", " ")); it does NOT strip tab
        # characters. csv.writer's default QUOTE_MINIMAL dialect quotes any
        # field containing the delimiter, so a literal tab inside a value is
        # preserved intact for a CSV-aware reader (like csv.reader here, or
        # Excel's "from text" import) rather than corrupting column count.
        # A plain-text viewer without CSV/quote awareness would still show an
        # extra-looking tab in that one cell - this is documented in
        # docs/V22_IMPLEMENTATION_PLAN.md as a behavior nuance to preserve
        # as-is, not a bug to silently fix in this phase.
        dirty_message = "left\tright"
        v21.append_summary(self.summary_path, make_run_result(fail_message=dirty_message))
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        fail_col = EXPECTED_TSV_HEADER.index("Fail Message")
        # Still exactly one row was produced (the embedded tab did not split
        # into an extra column) and the tab character itself survived.
        self.assertEqual(len(rows[1]), len(EXPECTED_TSV_HEADER))
        self.assertEqual(rows[1][fail_col], "left\tright")

    def test_long_fail_message_is_not_truncated(self):
        long_message = "[FAIL] pcie_gp_fw_chk: " + ("detail " * 100)
        v21.append_summary(self.summary_path, make_run_result(fail_message=long_message))
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        fail_col = EXPECTED_TSV_HEADER.index("Fail Message")
        self.assertEqual(rows[1][fail_col], long_message.strip())

    def test_none_like_values_become_empty_string_via_cell_helper(self):
        self.assertEqual(v21._cell(None), "")
        self.assertEqual(v21._cell("  spaced  "), "spaced")


class RetryableResultClassificationTests(unittest.TestCase):
    def _rr(self, result):
        return make_run_result(result=result)

    def test_fail_is_retryable(self):
        self.assertTrue(v21.should_retry_after_parallel(self._rr("FAIL")))

    def test_host_fail_is_retryable(self):
        self.assertTrue(v21.should_retry_after_parallel(self._rr("HOST_FAIL")))

    def test_blue_red_is_retryable(self):
        self.assertTrue(v21.should_retry_after_parallel(self._rr("BLUE_RED")))

    def test_shell_pci_fail_is_retryable(self):
        self.assertTrue(v21.should_retry_after_parallel(self._rr("SHELL_PCI_FAIL")))

    def test_pass_is_not_retryable(self):
        self.assertFalse(v21.should_retry_after_parallel(self._rr("PASS")))

    def test_skip_runin_is_not_retryable(self):
        self.assertFalse(v21.should_retry_after_parallel(self._rr("SKIP_RUNIN")))

    def test_s15_is_not_retryable(self):
        self.assertFalse(v21.should_retry_after_parallel(self._rr("S15")))

    def test_dynamic_bmc_a1_value_is_not_retryable(self):
        # PARALLEL_RETRYABLE_RESULTS only contains literal strings; a dynamic
        # "BMC_A1_xx" result never equals any set member.
        self.assertFalse(v21.should_retry_after_parallel(self._rr("BMC_A1_2a")))

    def test_shell_pci_ok_is_not_retryable(self):
        self.assertFalse(v21.should_retry_after_parallel(self._rr("SHELL_PCI_OK")))

    def test_missing_6_8_and_gp_riser_are_not_retryable(self):
        self.assertFalse(v21.should_retry_after_parallel(self._rr("MISSING_6_8")))
        self.assertFalse(v21.should_retry_after_parallel(self._rr("GP_RISER")))


if __name__ == "__main__":
    unittest.main()

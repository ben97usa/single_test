"""Characterization tests for v22.reporting - own coverage plus a genuine
concurrency test proving the new threading.Lock prevents the TSV interleaving
race that CLAUDE.md/docs/V22_IMPLEMENTATION_PLAN.md flag as a known V21 risk.
All-offline: writes go to a temporary directory only.
"""

import csv
import tempfile
import threading
import unittest
from pathlib import Path

import helpers  # noqa: F401 - imported for its sys.path side effect only

from v22 import reporting as v22reporting
from v22.models import RunResult

EXPECTED_TSV_HEADER = [
    "Time", "PXE Host", "PXE Group", "RM", "Location", "Physical Rack", "Physical Slot",
    "UUTSN", "MBSN", "Test Item", "Test Index", "Single Test Result", "Fail Message",
    "Action", "Log File",
]


def make_run_result(**overrides) -> RunResult:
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
    return RunResult(**defaults)


class TsvSchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.summary_path = Path(self.tmpdir.name) / "summary_test.tsv"

    def test_header_matches_v21_schema_exactly(self):
        v22reporting.append_summary(self.summary_path, make_run_result())
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        self.assertEqual(rows[0], EXPECTED_TSV_HEADER)

    def test_header_written_once_across_multiple_appends(self):
        v22reporting.append_summary(self.summary_path, make_run_result())
        v22reporting.append_summary(self.summary_path, make_run_result())
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        self.assertEqual(rows.count(EXPECTED_TSV_HEADER), 1)
        self.assertEqual(len(rows), 3)

    def test_long_fail_message_is_not_truncated(self):
        long_message = "[FAIL] pcie_gp_fw_chk: " + ("detail " * 100)
        v22reporting.append_summary(self.summary_path, make_run_result(fail_message=long_message))
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        fail_col = EXPECTED_TSV_HEADER.index("Fail Message")
        self.assertEqual(rows[1][fail_col], long_message.strip())

    def test_newlines_replaced_embedded_tab_preserved(self):
        v22reporting.append_summary(self.summary_path, make_run_result(fail_message="a\nb\tc"))
        with self.summary_path.open(encoding="utf-8") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        fail_col = EXPECTED_TSV_HEADER.index("Fail Message")
        self.assertEqual(len(rows[1]), len(EXPECTED_TSV_HEADER))
        self.assertNotIn("\n", rows[1][fail_col])
        self.assertEqual(rows[1][fail_col], "a b\tc")


class ConcurrentAppendTests(unittest.TestCase):
    """Proves the V22 fix for the known V21 TSV race (docs/V22_IMPLEMENTATION_PLAN.md
    section 2, finding #5): many threads appending simultaneously must still
    produce exactly one header and exactly one well-formed row per call."""

    def test_many_threads_produce_no_interleaved_or_corrupted_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            summary_path = Path(tmpdir) / "summary_concurrent.tsv"
            worker_count = 20

            def write_one(i: int) -> None:
                long_message = f"[FAIL] worker_{i}: " + ("x" * 300)
                v22reporting.append_summary(
                    summary_path,
                    make_run_result(location=f"Q0{i % 9 + 1}101", fail_message=long_message),
                )

            threads = [threading.Thread(target=write_one, args=(i,)) for i in range(worker_count)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            with summary_path.open(encoding="utf-8") as f:
                rows = list(csv.reader(f, delimiter="\t"))

            self.assertEqual(rows[0], EXPECTED_TSV_HEADER)
            self.assertEqual(rows.count(EXPECTED_TSV_HEADER), 1)
            data_rows = rows[1:]
            self.assertEqual(len(data_rows), worker_count)
            for row in data_rows:
                # A corrupted/interleaved write would produce a row with the
                # wrong number of columns.
                self.assertEqual(len(row), len(EXPECTED_TSV_HEADER))


class RetryableResultClassificationTests(unittest.TestCase):
    def _rr(self, result):
        return make_run_result(result=result)

    def test_fail_and_host_fail_and_blue_red_are_retryable(self):
        for result in ("FAIL", "HOST_FAIL", "BLUE_RED", "SHELL_PCI_FAIL"):
            self.assertTrue(v22reporting.should_retry_after_parallel(self._rr(result)), msg=result)

    def test_pass_skip_runin_s15_are_not_retryable(self):
        for result in ("PASS", "SKIP_RUNIN", "S15", "SHELL_PCI_OK", "MISSING_6_8", "GP_RISER"):
            self.assertFalse(v22reporting.should_retry_after_parallel(self._rr(result)), msg=result)

    def test_dynamic_bmc_a1_value_is_not_retryable(self):
        self.assertFalse(v22reporting.should_retry_after_parallel(self._rr("BMC_A1_2a")))


if __name__ == "__main__":
    unittest.main()

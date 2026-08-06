"""Compatibility contract: v22.mapping must produce output identical to V21
(single_test_runner.py) for the same inputs.

This is the explicit side-by-side comparison called for in
docs/V22_IMPLEMENTATION_PLAN.md section 5 ("Comparison testing") - it is
what proves the ported module is a verbatim behavioral copy, not a rewrite.
All-offline: no PXE/RM/HOST/BMC/RACKLOG contact.
"""

import dataclasses
import socket
import unittest

from helpers import load_v21
from v22 import mapping as v22map

v21 = load_v21()


def plan_as_dict(plan) -> dict:
    return dataclasses.asdict(plan)


class ParseLocationParityTests(unittest.TestCase):
    def _assert_same_plan(self, location_text: str):
        v21_plan = v21.parse_location(location_text)
        v22_plan = v22map.parse_location(location_text)
        self.assertEqual(plan_as_dict(v21_plan), plan_as_dict(v22_plan), msg=location_text)

    def test_every_pxe58_rack_all_boundary_slots(self):
        for rack in sorted(v22map.PXE58_PHYSICAL_RACKS):
            for slot in (1, 9, 18):
                self._assert_same_plan(f"Q{rack:02d}1{slot:02d}")
                # even-rack pairing: rack+1 with the same uut slot.
                self._assert_same_plan(f"Q{rack + 1:02d}1{slot:02d}")

    def test_every_pxe50_rack_all_boundary_slots(self):
        for rack in sorted(v22map.PXE50_PHYSICAL_RACKS):
            for slot in (1, 9, 18):
                self._assert_same_plan(f"Q{rack:02d}1{slot:02d}")
                self._assert_same_plan(f"Q{rack + 1:02d}1{slot:02d}")

    def test_lowercase_and_missing_q_input_variants(self):
        self._assert_same_plan("q03116")
        self._assert_same_plan("03116")
        self._assert_same_plan("  Q04101  ")

    def test_invalid_inputs_raise_the_same_error_message(self):
        bad_inputs = ["Q03119", "Q03100", "NOT_A_LOCATION", "Q123456", "Q17101"]
        for text in bad_inputs:
            with self.assertRaises(ValueError) as v21_ctx:
                v21.parse_location(text)
            with self.assertRaises(ValueError) as v22_ctx:
                v22map.parse_location(text)
            self.assertEqual(str(v21_ctx.exception), str(v22_ctx.exception), msg=text)


class NormalizeLocationParityTests(unittest.TestCase):
    def test_sample_inputs_match(self):
        for text in ("q03116", "03116", "Q03116", "  q04101  ", "Q24102"):
            self.assertEqual(v21.normalize_location(text), v22map.normalize_location(text), msg=text)


class ParseRangeListParityTests(unittest.TestCase):
    def test_sample_specs_match(self):
        specs = ["1-18", "5-3", "3,1,3,2", "1,2,3"]
        for spec in specs:
            self.assertEqual(
                v21.parse_range_list(spec, 1, 18),
                v22map.parse_range_list(spec, 1, 18),
                msg=spec,
            )

    def test_out_of_range_raises_in_both(self):
        with self.assertRaises(ValueError):
            v21.parse_range_list("19", 1, 18)
        with self.assertRaises(ValueError):
            v22map.parse_range_list("19", 1, 18)


class ParseRackSlotSpecParityTests(unittest.TestCase):
    def test_sample_specs_match(self):
        specs = ["1-18", "all", "a", "*", "1-18,31,33"]
        for spec in specs:
            self.assertEqual(
                v21.parse_rack_slot_spec(spec),
                v22map.parse_rack_slot_spec(spec),
                msg=spec,
            )

    def test_invalid_spec_raises_the_same_error_message(self):
        with self.assertRaises(ValueError) as v21_ctx:
            v21.parse_rack_slot_spec("19-25")
        with self.assertRaises(ValueError) as v22_ctx:
            v22map.parse_rack_slot_spec("19-25")
        self.assertEqual(str(v21_ctx.exception), str(v22_ctx.exception))


class BuildRackLocationsParityTests(unittest.TestCase):
    def _assert_same_locations(self, rack, uut_slots, include_pair):
        v21_locs = v21.build_rack_locations(rack, uut_slots, include_pair)
        v22_locs = v22map.build_rack_locations(rack, uut_slots, include_pair)
        self.assertEqual(v21_locs, v22_locs, msg=f"{rack} {uut_slots} pair={include_pair}")

    def test_docstring_examples(self):
        self._assert_same_locations("Q09", "1-18", False)
        self._assert_same_locations("Q09", "1-18", True)
        self._assert_same_locations("Q10", "1-18", False)
        self._assert_same_locations("Q09", "1-18,31,33,35,36", False)
        self._assert_same_locations("Q09", "all", False)

    def test_invalid_rack_raises_the_same_error_message(self):
        with self.assertRaises(ValueError) as v21_ctx:
            v21.build_rack_locations("NOTQRACK", "1-18", False)
        with self.assertRaises(ValueError) as v22_ctx:
            v22map.build_rack_locations("NOTQRACK", "1-18", False)
        self.assertEqual(str(v21_ctx.exception), str(v22_ctx.exception))


class DetectPxeGroupParityTests(unittest.TestCase):
    def test_sample_hostnames_match(self):
        original = socket.gethostname
        try:
            for hostname in (
                "B6-202-58-L10-PXE",
                "B6-202-50-PXE-L10",
                "pxe58box",
                "pxe50box",
                "random-dev-laptop",
            ):
                socket.gethostname = lambda hostname=hostname: hostname
                self.assertEqual(v21.detect_pxe_group(), v22map.detect_pxe_group(), msg=hostname)
        finally:
            socket.gethostname = original


if __name__ == "__main__":
    unittest.main()

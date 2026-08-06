"""Characterization tests: Location ID normalization and rack/slot/PXE mapping.

These tests lock in CURRENT V21 behavior (single_test_runner.py) from
CLAUDE.md section 4 "Location and PXE mapping". They do not judge whether the
mapping is "correct" from a hardware standpoint - only that it stays stable.
All-offline: no PXE/RM/HOST/BMC/RACKLOG contact.
"""

import unittest

from helpers import load_v21

v21 = load_v21()


class NormalizeLocationTests(unittest.TestCase):
    def test_lowercase_is_uppercased(self):
        self.assertEqual(v21.normalize_location("q03116"), "Q03116")

    def test_missing_leading_q_is_added(self):
        self.assertEqual(v21.normalize_location("03116"), "Q03116")

    def test_already_normalized_is_unchanged(self):
        self.assertEqual(v21.normalize_location("Q03116"), "Q03116")

    def test_surrounding_whitespace_is_stripped(self):
        self.assertEqual(v21.normalize_location("  Q03116  "), "Q03116")


class ParseLocationOddRackTests(unittest.TestCase):
    def test_odd_rack_physical_slot_equals_uut_slot(self):
        plan = v21.parse_location("Q03116")
        self.assertEqual(plan.virtual_rack, 3)
        self.assertEqual(plan.uut_slot, 16)
        self.assertEqual(plan.physical_rack, 3)
        self.assertEqual(plan.physical_slot, 16)
        self.assertEqual(plan.pxe_group, "PXE58")

    def test_odd_rack_boundary_slot_1(self):
        plan = v21.parse_location("Q03101")
        self.assertEqual(plan.physical_rack, 3)
        self.assertEqual(plan.physical_slot, 1)

    def test_odd_rack_boundary_slot_18(self):
        plan = v21.parse_location("Q03118")
        self.assertEqual(plan.physical_rack, 3)
        self.assertEqual(plan.physical_slot, 18)


class ParseLocationEvenRackTests(unittest.TestCase):
    def test_even_rack_maps_to_previous_odd_rack(self):
        plan = v21.parse_location("Q04101")
        self.assertEqual(plan.virtual_rack, 4)
        self.assertEqual(plan.physical_rack, 3)
        self.assertEqual(plan.physical_slot, 31)
        self.assertEqual(plan.pxe_group, "PXE58")

    def test_even_rack_boundary_slot_1_maps_to_31(self):
        plan = v21.parse_location("Q04101")
        self.assertEqual(plan.physical_slot, 31)

    def test_even_rack_boundary_slot_18_maps_to_48(self):
        plan = v21.parse_location("Q04118")
        self.assertEqual(plan.physical_slot, 48)

    def test_docstring_example_q24102(self):
        # CLAUDE.md/module docstring: Q24102 -> jumpin 23-1 rm -> slot 32
        plan = v21.parse_location("Q24102")
        self.assertEqual(plan.physical_rack, 23)
        self.assertEqual(plan.physical_slot, 32)
        self.assertEqual(plan.pxe_group, "PXE50")


class PxeGroupMappingTests(unittest.TestCase):
    def test_all_pxe58_physical_racks(self):
        for rack in (1, 3, 5, 7, 9, 11, 13, 15):
            plan = v21.parse_location(f"Q{rack:02d}101")
            self.assertEqual(plan.pxe_group, "PXE58", msg=f"rack {rack}")

    def test_all_pxe50_physical_racks(self):
        for rack in (21, 23, 25, 27, 29, 31, 33, 35):
            plan = v21.parse_location(f"Q{rack:02d}101")
            self.assertEqual(plan.pxe_group, "PXE50", msg=f"rack {rack}")

    def test_unsupported_physical_rack_raises(self):
        # Q17 is odd -> physical rack 17, not in PXE58 or PXE50 sets.
        with self.assertRaises(ValueError):
            v21.parse_location("Q17101")


class InvalidSlotAndFormatTests(unittest.TestCase):
    def test_uut_slot_19_is_invalid(self):
        with self.assertRaises(ValueError):
            v21.parse_location("Q03119")

    def test_uut_slot_00_is_invalid(self):
        with self.assertRaises(ValueError):
            v21.parse_location("Q03100")

    def test_malformed_location_raises(self):
        with self.assertRaises(ValueError):
            v21.parse_location("NOT_A_LOCATION")

    def test_wrong_digit_grouping_raises(self):
        # Must be Qxx1yy (rack, literal '1', uut_slot) - Q123456 does not match.
        with self.assertRaises(ValueError):
            v21.parse_location("Q123456")


class ParseRangeListTests(unittest.TestCase):
    def test_ascending_range(self):
        self.assertEqual(v21.parse_range_list("1-18", 1, 18), list(range(1, 19)))

    def test_descending_range(self):
        self.assertEqual(v21.parse_range_list("5-3", 1, 18), [5, 4, 3])

    def test_comma_list_dedup_preserves_order(self):
        self.assertEqual(v21.parse_range_list("3,1,3,2", 1, 18), [3, 1, 2])

    def test_out_of_range_raises(self):
        with self.assertRaises(ValueError):
            v21.parse_range_list("19", 1, 18)


class ParseRackSlotSpecTests(unittest.TestCase):
    def test_default_1_18(self):
        self.assertEqual(v21.parse_rack_slot_spec("1-18"), list(range(1, 19)))

    def test_all_keyword_gives_full_physical_range(self):
        expected = list(range(1, 19)) + list(range(31, 49))
        self.assertEqual(v21.parse_rack_slot_spec("all"), expected)
        self.assertEqual(v21.parse_rack_slot_spec("a"), expected)
        self.assertEqual(v21.parse_rack_slot_spec("*"), expected)

    def test_mixed_physical_and_paired_slots(self):
        self.assertEqual(v21.parse_rack_slot_spec("1-18,31,33"), list(range(1, 19)) + [31, 33])

    def test_invalid_middle_range_19_to_30_raises(self):
        with self.assertRaises(ValueError):
            v21.parse_rack_slot_spec("19-25")


class BuildRackLocationsTests(unittest.TestCase):
    def test_odd_rack_no_pair_default_slots(self):
        locs = v21.build_rack_locations("Q09", "1-18", include_pair=False)
        self.assertEqual(locs, [f"Q091{s:02d}" for s in range(1, 19)])

    def test_odd_rack_with_pair_adds_paired_even_rack(self):
        locs = v21.build_rack_locations("Q09", "1-18", include_pair=True)
        self.assertIn("Q09101", locs)
        self.assertIn("Q10101", locs)
        self.assertIn("Q09118", locs)
        self.assertIn("Q10118", locs)
        self.assertEqual(len(locs), 36)

    def test_even_rack_no_pair_preserves_legacy_meaning(self):
        # --rack Q10 --uut-slots 1-18 (no --pair) means Q10101-Q10118,
        # NOT the paired odd rack Q09.
        locs = v21.build_rack_locations("Q10", "1-18", include_pair=False)
        self.assertEqual(locs, [f"Q101{s:02d}" for s in range(1, 19)])

    def test_mixed_slots_one_physical_rack_plus_paired_slots(self):
        locs = v21.build_rack_locations("Q09", "1-18,31,33,35,36", include_pair=False)
        expected = [f"Q091{s:02d}" for s in range(1, 19)] + ["Q10101", "Q10103", "Q10105", "Q10106"]
        self.assertEqual(locs, expected)

    def test_all_keyword_gives_both_racks_without_pair_flag(self):
        locs = v21.build_rack_locations("Q09", "all", include_pair=False)
        expected = [f"Q091{s:02d}" for s in range(1, 19)] + [f"Q101{s:02d}" for s in range(1, 19)]
        self.assertEqual(locs, expected)

    def test_duplicate_locations_removed_preserving_first_occurrence_order(self):
        locs = v21.build_rack_locations("Q09", "1,1,2,31,31", include_pair=True)
        # 1 appears via both base_odd(1->Q09101) and paired_even(1->Q10101);
        # explicit dup "1,1" and "31,31" must not create duplicate entries.
        self.assertEqual(locs.count("Q09101"), 1)
        self.assertEqual(locs.count("Q10101"), 1)

    def test_invalid_rack_text_raises(self):
        with self.assertRaises(ValueError):
            v21.build_rack_locations("NOTQRACK", "1-18", include_pair=False)


class DetectPxeGroupTests(unittest.TestCase):
    def _with_hostname(self, hostname):
        import socket
        original = socket.gethostname
        socket.gethostname = lambda: hostname
        try:
            return v21.detect_pxe_group()
        finally:
            socket.gethostname = original

    def test_pxe58_hostname_patterns(self):
        self.assertEqual(self._with_hostname("B6-202-58-L10-PXE"), "PXE58")
        self.assertEqual(self._with_hostname("somehost-58-l10-x"), "PXE58")
        self.assertEqual(self._with_hostname("pxe58box"), "PXE58")

    def test_pxe50_hostname_patterns(self):
        self.assertEqual(self._with_hostname("B6-202-50-PXE-L10"), "PXE50")
        self.assertEqual(self._with_hostname("50-pxe-box"), "PXE50")
        self.assertEqual(self._with_hostname("pxe50box"), "PXE50")

    def test_unrecognized_hostname_is_unknown(self):
        self.assertEqual(self._with_hostname("random-dev-laptop"), "UNKNOWN")


if __name__ == "__main__":
    unittest.main()

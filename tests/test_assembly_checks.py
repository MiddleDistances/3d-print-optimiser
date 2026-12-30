"""Unit tests for reusable assembly clearance, insertion, tool-access, and seating checks."""

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import assembly_checks as ac
import assembly_search


class _Box:
    """Lightweight synthetic axis-aligned solid for CAD-independent unit testing."""

    def __init__(self, x0, y0, z0, x1, y1, z1):
        self.bb = (
            min(x0, x1),
            min(y0, y1),
            min(z0, z1),
            max(x0, x1),
            max(y0, y1),
            max(z0, z1),
        )

    def bounding_box(self):
        return self.bb

    def solids(self):
        return [self]

    @property
    def volume(self):
        x0, y0, z0, x1, y1, z1 = self.bb
        return max(0.0, x1 - x0) * max(0.0, y1 - y0) * max(0.0, z1 - z0)

    def __and__(self, other):
        a, b = self.bb, other.bb
        x0, x1 = max(a[0], b[0]), min(a[3], b[3])
        y0, y1 = max(a[1], b[1]), min(a[4], b[4])
        z0, z1 = max(a[2], b[2]), min(a[5], b[5])
        if x1 <= x0 or y1 <= y0 or z1 <= z0:
            return None
        return _Box(x0, y0, z0, x1, y1, z1)

    def distance_to(self, other):
        a, b = self.bb, other.bb
        dx = max(b[0] - a[3], a[0] - b[3], 0.0)
        dy = max(b[1] - a[4], a[1] - b[4], 0.0)
        dz = max(b[2] - a[5], a[2] - b[5], 0.0)
        return math.sqrt(dx * dx + dy * dy + dz * dz)


class _Compound:
    def __init__(self, items):
        self._items = list(items)

    def solids(self):
        return list(self._items)

    def bounding_box(self):
        bbs = [s.bounding_box() for s in self._items]
        return (
            min(b[0] for b in bbs),
            min(b[1] for b in bbs),
            min(b[2] for b in bbs),
            max(b[3] for b in bbs),
            max(b[4] for b in bbs),
            max(b[5] for b in bbs),
        )


def _box_sweep_builder(start_xyz, end_xyz, diameter_mm):
    r = 0.5 * diameter_mm
    x0, y0, z0 = start_xyz
    x1, y1, z1 = end_xyz
    return _Box(
        min(x0, x1) - r,
        min(y0, y1) - r,
        min(z0, z1) - r,
        max(x0, x1) + r,
        max(y0, y1) + r,
        max(z0, z1) + r,
    )


class AssemblyChecksTests(unittest.TestCase):
    def test_multi_solid_overlap_and_clearances(self):
        frame = _Compound([_Box(0, 0, 0, 10, 10, 10), _Box(20, 0, 0, 30, 10, 10)])
        clear_part = _Box(12, 0, 0, 18, 10, 10)
        clashing_part = _Box(8, 0, 0, 15, 10, 10)

        self.assertEqual(ac.overlap_volume(frame, clear_part), 0.0)
        self.assertAlmostEqual(ac.overlap_volume(frame, clashing_part), 200.0)

        rep_ok = ac.check_clearances({"frame": frame, "hub": clear_part})
        self.assertTrue(rep_ok["ok"])

        rep_tight = ac.check_clearances(
            {"frame": frame, "hub": clear_part}, min_gap_mm=3.0
        )
        self.assertFalse(rep_tight["ok"])
        self.assertEqual(len(rep_tight["tight_gaps"]), 1)

        rep_bad = ac.check_clearances({"frame": frame, "hub": clashing_part})
        self.assertFalse(rep_bad["ok"])
        self.assertEqual(len(rep_bad["clashes"]), 1)

    def test_insertion_sweep_catches_intervening_rib(self):
        # Bearing seats cleanly at x=0..7, y=-11..11, z=-11..11.
        # An intervening rib sits at x=15..18, y=-2..2, z=-5..5 along the insertion path!
        rib = _Box(15, -2, -5, 18, 2, 5)
        seated_bearing = _Box(0, -11, -11, 7, 11, 11)
        self.assertEqual(ac.overlap_volume(rib, seated_bearing), 0.0)

        sweep_res = ac.check_insertion_sweeps(
            {"rib": rib},
            [
                {
                    "name": "bearing_608_insert",
                    "start_xyz": (30, 0, 0),
                    "end_xyz": (3.5, 0, 0),
                    "diameter_mm": 22.0,
                }
            ],
            sweep_builder=_box_sweep_builder,
        )
        self.assertFalse(sweep_res["ok"])
        self.assertEqual(sweep_res["sweeps"][0]["clashes"][0]["obstacle"], "rib")

        # Move rib out of path -> insertion passes
        moved_rib = _Box(15, 25, -5, 18, 29, 5)
        sweep_ok = ac.check_insertion_sweeps(
            {"rib": moved_rib},
            [
                {
                    "name": "bearing_608_insert",
                    "start_xyz": (30, 0, 0),
                    "end_xyz": (3.5, 0, 0),
                    "diameter_mm": 22.0,
                }
            ],
            sweep_builder=_box_sweep_builder,
        )
        self.assertTrue(sweep_ok["ok"])

    def test_tool_access_and_seating_contacts(self):
        overhang = _Box(-5, -5, 20, 5, 5, 25)
        tool_blocked = ac.check_tool_access(
            {"overhang": overhang},
            [
                {
                    "name": "m3_mount",
                    "origin_xyz": (0, 0, 5),
                    "axis_xyz": (0, 0, 1),
                    "shaft_diameter_mm": 4.0,
                    "reach_mm": 40.0,
                    "head_diameter_mm": 7.0,
                    "head_length_mm": 6.0,
                }
            ],
            sweep_builder=_box_sweep_builder,
        )
        self.assertFalse(tool_blocked["ok"])

        boss = _Box(-4, -4, 0, 4, 4, 6)
        contact_probe = _Box(-3, -3, 5.5, 3, 3, 6.5)
        seat_ok = ac.check_seating_contacts(
            boss, [{"name": "screw_boss_face", "shape": contact_probe}]
        )
        self.assertTrue(seat_ok["ok"])

        cut_away_boss = _Box(-4, -4, 0, 4, 4, 3)
        seat_bad = ac.check_seating_contacts(
            cut_away_boss, [{"name": "screw_boss_face", "shape": contact_probe}]
        )
        self.assertFalse(seat_bad["ok"])

        packed = assembly_search.pack_interface_tests(
            {"ok": True}, seat_ok, {"ok": True}, tool_blocked
        )
        self.assertEqual(
            packed,
            {
                "clearance": True,
                "seating": True,
                "insertion": True,
                "tool_access": False,
            },
        )

    def test_single_solid_shapelist_overlap_and_unverified_gap(self):
        class _ShapeListResult(list):
            """Mimics a CAD backend returning a 1-solid ShapeList without .volume."""

            def solids(self):
                return list(self)

        class _BoxWithShapeList(_Box):
            def intersect(self, other):
                hit = self & other
                return _ShapeListResult([hit]) if hit is not None else _ShapeListResult()

        a = _BoxWithShapeList(0, 0, 0, 10, 10, 10)
        b = _BoxWithShapeList(5, 0, 0, 15, 10, 10)
        self.assertAlmostEqual(ac.overlap_volume(a, b), 500.0)

        class _NoDistanceBox:
            def __init__(self, bb):
                self._bb = bb

            def bounding_box(self):
                return self._bb

            def solids(self):
                return [self]

            def __and__(self, other):
                return None

        p1 = _NoDistanceBox((0, 0, 0, 5, 5, 5))
        p2 = _NoDistanceBox((10, 0, 0, 15, 5, 5))
        rep = ac.check_clearances({"p1": p1, "p2": p2}, min_gap_mm=2.0)
        self.assertFalse(rep["ok"])
        self.assertEqual(len(rep["gap_unverified"]), 1)
        self.assertEqual(rep["gap_unverified"][0]["pair"], ["p1", "p2"])


if __name__ == "__main__":
    unittest.main()

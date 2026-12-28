"""Small, solver-free tests for the optional stress-riser review branch.

The tests deliberately use synthetic fields and tiny CAD fixtures.  They check
the safety gates around the search, rather than trying to certify a part.
"""

from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

try:
    import riser_cad
except ImportError:
    riser_cad = None
try:
    import riser_fields
    import relieve
except ImportError as exc:
    if exc.name not in ("scipy", "scipy.spatial"):
        raise
    raise unittest.SkipTest("SciPy unavailable") from exc


class RiserFieldTests(unittest.TestCase):
    def test_layer_direction_separates_tension_compression_and_shear(self):
        # A uniaxial xx stress has tension for +X and compression for -X.
        s = np.array([[10.0, 0, 0, 0, 0, 0], [-10.0, 0, 0, 0, 0, 0]])
        opening, compression, shear = riser_fields.layer_components(s, [1, 0, 0])
        np.testing.assert_allclose(opening, [10, 0])
        np.testing.assert_allclose(compression, [0, 10])
        np.testing.assert_allclose(shear, [0, 0])

        # xy shear contributes no traction on a z-normal plane.
        s = np.array([[0.0, 0, 0, 4, 0, 0]])
        opening, compression, shear = riser_fields.layer_components(s, [0, 0, 1])
        np.testing.assert_allclose([opening, compression], 0)
        np.testing.assert_allclose(shear, [0])
        opening, compression, shear = riser_fields.layer_components(s, [1, 0, 0])
        np.testing.assert_allclose(shear, [4])
        opening, compression, shear = riser_fields.layer_components(s, [1, 1, 0])
        np.testing.assert_allclose(opening, [4])
        np.testing.assert_allclose(shear, [0], atol=1e-6)
        with self.assertRaises(ValueError):
            riser_fields.layer_components(s, [0, 0, 0])

    def test_fractional_volume_tail_and_hotspot_scan(self):
        # Each element has four integration-point values and a positive volume.
        pts = np.array([[0, 0, 0], [100, 0, 0], [0, 100, 0]], float)
        fields = {
            "vm": np.array([[10, 10, 10, 10], [2, 2, 2, 2], [4, 4, 4, 4]], float),
            "opening": np.array([[8, 8, 8, 8], [1, 1, 1, 1], [3, 3, 3, 3]], float),
            "shear": np.array([[5, 5, 5, 5], [4, 4, 4, 4], [1, 1, 1, 1]], float),
        }
        grid = {
            "pts": pts,
            "v": np.array([10.0, 10.0, 10.0]),
            "fields": fields,
            "tree": riser_fields.cKDTree(pts),
        }
        # Top 5 mm3 of a uniform 10 MPa element is exactly 10 MPa.
        self.assertAlmostEqual(riser_fields.values(grid, [0], 5)["vm"], 10.0)
        self.assertAlmostEqual(riser_fields.tail([10, 1], [5, 5], 5), 10.0)
        self.assertAlmostEqual(riser_fields.tail([9, 3], [2, 8], 5), 5.4)
        found = riser_fields.scan(grid, radius=6, size=5, limit=3)
        self.assertTrue(found)
        self.assertEqual(found[0][0].tolist(), [0.0, 0.0, 0.0])
        self.assertGreater(found[0][1]["vm"], found[1][1]["vm"])
        with self.assertRaises(ValueError):
            riser_fields.tail([1], [0], 1)


@unittest.skipIf(riser_cad is None, "CadQuery unavailable")
class CadRiserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import cadquery as cq
        except ImportError:
            cls.cq = None
            return
        cls.cq = cq

    def test_l_inside_corner_is_a_fillet_lead_and_fillet_adds_material(self):
        shape = (
            self.cq.Workplane("XY")
            .polyline([(0, 0), (20, 0), (20, 6), (6, 6), (6, 20), (0, 20)])
            .close()
            .extrude(10)
            .val()
        )
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "inside.step"
            self.cq.exporters.export(shape, str(path))
            report = riser_cad.scan(path)
        self.assertEqual(len(report["reentrant"]), 1)
        selector = report["reentrant"][0]["selector"]
        rounded = riser_cad.fillet(shape, [selector], 0.8)
        self.assertGreater(rounded.Volume(), shape.Volume())

    def test_box_has_no_reentrant_inside_corner(self):
        shape = self.cq.Workplane("XY").box(20, 20, 10).val()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "box.step"
            self.cq.exporters.export(shape, str(path))
            report = riser_cad.scan(path)
        self.assertEqual(report["reentrant"], [])

    def test_web_requires_root_overlap(self):
        shape = self.cq.Workplane("XY").box(20, 20, 10).val()
        with self.assertRaises(ValueError):
            riser_cad.web(shape, "YZ", [(30, 0), (35, 0), (30, 5)], 4)


def _grid(site_value=10.0, p99=5.0, peak=10.0, max_mm=1.0):
    return {
        "size": 5.0,
        "metrics": {
            "vm_p99_MPa": p99,
            "vm_peak_MPa": peak,
            "max_mm": max_mm,
            "force_error": 0.0,
            "moment_error": 0.0,
        },
        "sites": {
            "right": {
                "vm": site_value,
                "opening": 1.0,
                "shear": 1.0,
                "compression": 0.0,
            }
        },
        "global_tail": {"vm": 5.0, "opening": 1.0, "shear": 1.0, "compression": 0.0},
        "volume_mm3": 1000.0,
    }


def _report(site_vm=10.0, test=False, peak=10.0):
    g1 = _grid(site_vm, peak / 2, peak, 1.0)
    g2 = _grid(site_vm, peak / 2, peak, 1.0)
    g1["size"] = 5.0
    g2["size"] = 3.2
    case = {
        "config": {"fixed": [[0, 0, 0]], "pads": [[1, 1, 1]]},
        "gmsh": "x",
        "hotspots": [
            {
                "xyz": [72, 43, 9],
                "repeat": True,
                "at_boundary": False,
                "fine": {
                    "vm": site_vm,
                    "opening": 1.0,
                    "shear": 1.0,
                    "compression": 0.0,
                },
                "coarse": {
                    "vm": site_vm,
                    "opening": 1.0,
                    "shear": 1.0,
                    "compression": 0.0,
                },
            }
        ],
        "grids": [g1, g2],
    }
    return {
        "metrics": {
            "minutes": 100.0 if not test else 101.0,
            "grams": 10.0 if not test else 10.1,
            "volume_cm3": 1.0,
            "step_sha": "a" * 64,
        },
        "fields": {
            "step_sha": "a" * 64,
            "layer_normal": [0, 0, 1],
            "volume_mm3": 1000.0,
            "radius_mm": 10.0,
            "sites": {"right": [72, 43, 9]},
            "cases": {"twist": case},
        },
        "cad": {"step_sha": "a" * 64, "reentrant": []},
    }


class ReliefLogicTests(unittest.TestCase):
    def setUp(self):
        self.plan = {
            "checks": [],
            "match": [],
            "loads": ["twist"],
            "sites": {"right": [72, 43, 9]},
            "edits": {"right": {"fillet": [0.8]}},
            "reach_mm": 6.0,
            "min_concentration": 1.2,
            "global_tolerance": 0.05,
            "mesh_tolerance": 0.05,
            "peak_review": 0.15,
            "min_gain": 0.05,
            "caps": {"minutes": 0.03, "grams": 0.02},
        }

    def test_nominate_requires_repeated_nonboundary_concentration(self):
        report = _report(site_vm=10)
        report["fields"]["cases"]["twist"]["hotspots"][0]["fine"]["vm"] = 10
        report["fields"]["cases"]["twist"]["hotspots"][0]["coarse"]["vm"] = 10
        report["fields"]["cases"]["twist"]["grids"][0]["metrics"]["vm_p99_MPa"] = 5
        report["fields"]["cases"]["twist"]["grids"][1]["metrics"]["vm_p99_MPa"] = 5
        self.assertTrue(relieve.nominate(report, self.plan))
        report["fields"]["cases"]["twist"]["hotspots"][0]["at_boundary"] = True
        self.assertEqual(relieve.nominate(report, self.plan), [])
        report["fields"]["cases"]["twist"]["hotspots"][0]["at_boundary"] = False
        report["fields"]["cases"]["twist"]["hotspots"][0]["repeat"] = False
        self.assertEqual(relieve.nominate(report, self.plan), [])

    def test_compare_rejects_time_cap_and_warns_on_point_peak(self):
        base = _report()
        test = _report(test=True, peak=12.0)
        test["metrics"]["minutes"] = 104.0
        target = relieve.nominate(base, self.plan)[0]
        result = relieve.compare(base, test, target, self.plan)
        self.assertEqual(result["status"], "rejected")
        self.assertTrue(any("minutes" in r for r in result["rejections"]))
        self.assertTrue(result["peak_review"])

    def test_layer_objective(self):
        base = _report()
        test = _report(test=True)
        plan = dict(self.plan, objective="opening", min_concentration=0.1)
        target = relieve.nominate(base, plan)[0]
        for g in test["fields"]["cases"]["twist"]["grids"]:
            g["sites"]["right"]["opening"] = 0.7
        self.assertAlmostEqual(
            relieve.compare(base, test, target, plan)["stress_ratio"], 0.7
        )

    def test_input_mismatch_and_regional_migration(self):
        base = _report()
        test = _report(site_vm=7, test=True)
        target = relieve.nominate(base, self.plan)[0]
        test["fields"]["cases"]["twist"]["grids"][1]["sites"]["right"]["shear"] = 3
        self.assertNotEqual(
            relieve.compare(base, test, target, self.plan)["status"], "screened"
        )
        test["fields"]["layer_normal"] = [1, 0, 0]
        with self.assertRaises(ValueError):
            relieve.compare(base, test, target, self.plan)

    def test_missing_airflow_and_foreign_cad(self):
        report = _report()
        report["metrics"].update(geometry_ok=True, slice_ok=True, toolpaths_ok=True)
        plan = dict(self.plan, airflow=True)
        with self.assertRaises(ValueError):
            relieve.inspect_report(report, plan)
        report["metrics"]["airflow_ok"] = True
        relieve.inspect_report(report, plan)
        report["cad"]["step_sha"] = "b" * 64
        with self.assertRaises(ValueError):
            relieve.inspect_report(report, plan)

    def test_frontier_keeps_only_nondominated_candidates(self):
        rows = [
            {
                "id": "base",
                "status": "reference",
                "stress_ratio": 1.0,
                "minutes": 100,
                "grams": 10,
            },
            {
                "id": "fast",
                "status": "screened",
                "stress_ratio": 0.9,
                "minutes": 90,
                "grams": 9,
            },
            {
                "id": "dominated",
                "status": "screened",
                "stress_ratio": 1.0,
                "minutes": 110,
                "grams": 11,
            },
            {
                "id": "review",
                "status": "review",
                "stress_ratio": 0.7,
                "minutes": 80,
                "grams": 8,
            },
        ]
        self.assertEqual(relieve.frontier(rows), ["fast"])


if __name__ == "__main__":
    unittest.main()

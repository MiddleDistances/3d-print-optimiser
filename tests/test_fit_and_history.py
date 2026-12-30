"""Unit tests for tolerance/fit engineering, coupon STL generation, and print history."""

from collections import Counter
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fit
import history


def _verify_stl_manifold(stl_path: Path) -> tuple[int, int, int]:
    raw = stl_path.read_bytes()
    tri_count = struct.unpack_from("<I", raw, 80)[0]
    assert 84 + tri_count * 50 == len(raw)
    edges: Counter[tuple[tuple[float, float, float], tuple[float, float, float]]] = Counter()
    directed: Counter[tuple[tuple[float, float, float], tuple[float, float, float]]] = Counter()
    offset = 84
    for _ in range(tri_count):
        _, _, _, x1, y1, z1, x2, y2, z2, x3, y3, z3, _ = struct.unpack_from(
            "<12fH", raw, offset
        )
        offset += 50
        v1 = (round(x1, 4), round(y1, 4), round(z1, 4))
        v2 = (round(x2, 4), round(y2, 4), round(z2, 4))
        v3 = (round(x3, 4), round(y3, 4), round(z3, 4))
        for a, b in ((v1, v2), (v2, v3), (v3, v1)):
            edges[tuple(sorted((a, b)))] += 1
            directed[(a, b)] += 1
    nonmanifold = sum(c != 2 for c in edges.values())
    bad_winding = sum(c != 1 for c in directed.values())
    return tri_count, nonmanifold, bad_winding


class FitAndHistoryTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def test_bearing_fastener_insert_design(self):
        b608 = fit.design_feature("bearing", "608", fit="snug", material="PLA")
        self.assertEqual(b608["nominal_mm"], 22.0)
        self.assertAlmostEqual(b608["printed_mm"], 22.16, places=3)
        self.assertEqual(b608["basis"], "published_default")

        b608_horiz = fit.design_feature(
            "bearing", "608", fit="snug", orientation="horizontal", material="PETG"
        )
        self.assertGreater(b608_horiz["printed_mm"], b608["printed_mm"])
        self.assertEqual(b608_horiz["recommended_profile"], "teardrop_45deg_or_flat_top")

        m3 = fit.design_feature("fastener", "M3", fit="clearance")
        self.assertEqual(m3["nominal_mm"], 3.0)
        self.assertAlmostEqual(m3["printed_mm"], 3.4, places=3)

        ins = fit.design_feature("insert", "M3")
        self.assertAlmostEqual(ins["printed_mm"], 4.0, places=3)
        self.assertEqual(ins["min_boss_od_mm"], 8.0)

    def test_check_fit_flags_nominal_trap(self):
        bad = fit.check_fit(22.0, "bearing", "608", fit="snug")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["status"], "fail_nominal_equals_cad")

        good = fit.check_fit(22.18, "bearing", "608", fit="snug")
        self.assertTrue(good["ok"])
        self.assertEqual(good["status"], "pass")

        loose = fit.check_fit(22.50, "bearing", "608", fit="snug")
        self.assertFalse(loose["ok"])
        self.assertEqual(loose["status"], "loose_risk")

    def test_history_loop_and_fit_override(self):
        hpath = self.root / "print-history.jsonl"
        with self.assertRaises(ValueError):
            history.append_record(hpath, {"printer": "P2S", "access_code": "123456"})

        for pm, am, pg, ag, off in [
            (100, 108, 50.0, 51.0, 0.22),
            (60, 66, 30.0, 30.6, 0.24),
            (80, 86, 40.0, 41.2, 0.20),
        ]:
            history.append_record(
                hpath,
                {
                    "printer": "Bambu Lab P2S 0.4 nozzle",
                    "nozzle_mm": 0.4,
                    "filament": "Bambu PLA Basic @BBL P2S",
                    "predicted_minutes": pm,
                    "actual_minutes": am,
                    "predicted_grams": pg,
                    "actual_grams": ag,
                    "fit": {"bearing:608:snug": off},
                    "failures": ["tight bore"] if off < 0.21 else [],
                },
            )

        summary = history.summarize_history(
            hpath,
            printer="Bambu Lab P2S 0.4 nozzle",
            nozzle_mm=0.4,
            filament="Bambu PLA Basic @BBL P2S",
        )
        self.assertEqual(summary["matched_records"], 3)
        self.assertEqual(summary["confidence"], "medium")
        self.assertAlmostEqual(summary["time_ratio_median"], 1.08, places=2)
        self.assertAlmostEqual(summary["fit_offsets_mm"]["bearing:608:snug"]["median_offset_mm"], 0.22, places=3)
        self.assertEqual(summary["failure_counts"], {"tight bore": 1})

        adj = history.apply_bias(6000.0, 50.0, summary)
        self.assertGreater(adj["advisory_seconds"], 6400.0)
        self.assertGreater(adj["advisory_grams"], 50.5)

        # fit.design_feature picks up observed history offset automatically
        rec = fit.design_feature(
            "bearing",
            "608",
            fit="snug",
            history_path=hpath,
            printer="Bambu Lab P2S 0.4 nozzle",
            filament="Bambu PLA Basic @BBL P2S",
        )
        self.assertEqual(rec["basis"], "observed_history")
        self.assertAlmostEqual(rec["printed_mm"], 22.22, places=3)

    def test_coupon_generation_watertight_manifold(self):
        for kind, nom in (("bore", 22.0), ("shaft", 8.0)):
            out = self.root / f"{kind}_coupon.stl"
            manifest = fit.generate_coupon(out, nom, feature_kind=kind)
            self.assertTrue(out.is_file())
            self.assertTrue(Path(manifest["manifest"]).is_file())
            self.assertEqual(len(manifest["steps"]), 5)
            tris, nonmanifold, bad_winding = _verify_stl_manifold(out)
            self.assertGreater(tris, 1000)
            self.assertEqual(nonmanifold, 0)
            self.assertEqual(bad_winding, 0)


if __name__ == "__main__":
    unittest.main()

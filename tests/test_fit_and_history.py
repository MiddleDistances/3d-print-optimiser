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

    def test_shaft_fit_direction_and_nominal_trap(self):
        # 8.0 mm shaft snug in PLA recommends 7.85 mm (-0.15 mm allowance)
        nom = fit.check_fit(8.0, "shaft", 8.0, fit="snug")
        self.assertFalse(nom["ok"])
        self.assertEqual(nom["status"], "fail_nominal_equals_cad")

        oversized = fit.check_fit(7.96, "shaft", 8.0, fit="snug")
        self.assertFalse(oversized["ok"])
        self.assertEqual(oversized["status"], "tight_risk")
        self.assertIn("tighter", oversized["note"])

        good = fit.check_fit(7.85, "shaft", 8.0, fit="snug")
        self.assertTrue(good["ok"])
        self.assertEqual(good["status"], "pass")

        undersized = fit.check_fit(7.50, "shaft", 8.0, fit="snug")
        self.assertFalse(undersized["ok"])
        self.assertEqual(undersized["status"], "loose_risk")
        self.assertIn("looser", undersized["note"])

    def test_history_ignores_boolean_fit_values(self):
        hpath = self.root / "bool-history.jsonl"
        history.append_record(
            hpath,
            {
                "printer": "Bambu Lab P2S 0.4 nozzle",
                "nozzle_mm": 0.4,
                "filament": "Bambu PLA Basic @BBL P2S",
                "fit": {
                    "bearing:608:snug": True,
                    "m3_clearance": False,
                    "bore:8.0:snug": {"offset_mm": True},
                },
            },
        )
        history.append_record(
            hpath,
            {
                "printer": "Bambu Lab P2S 0.4 nozzle",
                "nozzle_mm": 0.4,
                "filament": "Bambu PLA Basic @BBL P2S",
                "fit": [{"key": "bearing:608:slip", "offset_mm": False}],
            },
        )
        summary = history.summarize_history(hpath)
        self.assertEqual(summary["fit_offsets_mm"], {})

    def test_horizontal_sag_preserved_over_vertical_history_and_cli_filament(self):
        import json
        import subprocess

        hpath = self.root / "orient-history.jsonl"
        history.append_record(
            hpath,
            {
                "printer": "Bambu Lab P2S 0.4 nozzle",
                "nozzle_mm": 0.4,
                "filament": "Bambu PLA Basic @BBL P2S",
                "fit": {"bearing:608:snug": 0.16},
            },
        )
        history.append_record(
            hpath,
            {
                "printer": "Bambu Lab P2S 0.4 nozzle",
                "nozzle_mm": 0.4,
                "filament": "Bambu PLA-CF @BBL P2S",
                "fit": {"bearing:608:snug": 0.24},
            },
        )
        horiz = fit.design_feature(
            "bearing",
            "608",
            fit="snug",
            orientation="horizontal",
            history_path=hpath,
            filament="Bambu PLA Basic @BBL P2S",
        )
        self.assertEqual(horiz["basis"], "observed_history")
        self.assertAlmostEqual(horiz["printed_mm"], 22.28, places=3)
        self.assertAlmostEqual(horiz["history_override"]["orientation_extra_mm"], 0.12, places=3)

        # Explicit horizontal key takes precedence without double-adding sag
        history.append_record(
            hpath,
            {
                "printer": "Bambu Lab P2S 0.4 nozzle",
                "nozzle_mm": 0.4,
                "filament": "Bambu PLA Basic @BBL P2S",
                "fit": {"bearing:608:snug:horizontal": 0.30},
            },
        )
        horiz_explicit = fit.design_feature(
            "bearing",
            "608",
            fit="snug",
            orientation="horizontal",
            history_path=hpath,
            filament="Bambu PLA Basic @BBL P2S",
        )
        self.assertAlmostEqual(horiz_explicit["printed_mm"], 22.30, places=3)

        # CLI --filament selects PLA-CF record cleanly
        fit_script = Path(__file__).resolve().parents[1] / "scripts/fit.py"
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(fit_script),
                "design",
                "bearing",
                "608",
                "--fit",
                "snug",
                "--history",
                str(hpath),
                "--filament",
                "Bambu PLA-CF @BBL P2S",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertAlmostEqual(payload["printed_mm"], 22.24, places=3)

    def test_nophead_polyhole_correction(self):
        import json
        import math
        import subprocess

        # Direct helper math: D / cos(pi / N)
        self.assertAlmostEqual(
            fit.polyhole_diameter(10.0, 8), 10.0 / math.cos(math.pi / 8), places=6
        )
        with self.assertRaises(ValueError):
            fit.polyhole_diameter(10.0, 2)

        # design_feature without segments keeps original keys (backwards-compatible)
        base = fit.design_feature("bearing", "608", fit="snug", material="PLA")
        self.assertNotIn("polyhole_segments", base)
        self.assertAlmostEqual(base["printed_mm"], 22.16, places=3)

        # With segments=16, internal hole is scaled up by 1 / cos(pi / 16)
        poly = fit.design_feature("bearing", "608", fit="snug", material="PLA", segments=16)
        expected = round(22.16 / math.cos(math.pi / 16), 3)
        self.assertEqual(poly["polyhole_segments"], 16)
        self.assertAlmostEqual(poly["pre_polyhole_mm"], 22.16, places=3)
        self.assertAlmostEqual(poly["printed_mm"], expected, places=3)
        self.assertGreater(poly["polyhole_extra_mm"], 0.4)

        # External shaft is NOT enlarged by polyhole correction
        shaft_poly = fit.design_feature("shaft", 8.0, fit="snug", segments=12)
        self.assertAlmostEqual(shaft_poly["printed_mm"], 7.85, places=3)
        self.assertEqual(shaft_poly["polyhole_extra_mm"], 0.0)

        # check_fit respects --segments
        chk_pass = fit.check_fit(expected, "bearing", "608", fit="snug", segments=16)
        self.assertTrue(chk_pass["ok"])
        chk_tight = fit.check_fit(22.16, "bearing", "608", fit="snug", segments=16)
        self.assertFalse(chk_tight["ok"])
        self.assertEqual(chk_tight["status"], "tight_risk")

        # CLI --segments works on design and check
        fit_script = Path(__file__).resolve().parents[1] / "scripts/fit.py"
        p_des = subprocess.run(
            [
                sys.executable,
                "-B",
                str(fit_script),
                "design",
                "bearing",
                "608",
                "--fit",
                "snug",
                "--segments",
                "16",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertAlmostEqual(json.loads(p_des.stdout)["printed_mm"], expected, places=3)


if __name__ == "__main__":
    unittest.main()

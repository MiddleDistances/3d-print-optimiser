"""Portable, synthetic checks. No user profiles, printer or Studio required."""

import sys
import tempfile
import unittest
from pathlib import Path
import json
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/gates"))
import defaults
import arcs
import bambu
import pipeline


class Gates(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.cfg = {k: "0" for k in bambu.FIELDS + defaults.FIELDS}
        self.cfg.update(
            printer_settings_id=defaults.LOCK[0],
            nozzle_volume_type=["Standard"],
            nozzle_diameter=["0.4"],
            filament_type=["PLA"],
            filament_settings_id=[defaults.LOCK[2]],
            enable_support="1",
            support_type="normal(auto)",
            version="test",
            different_settings_to_system=["wall_loops", "", ""],
            layer_height="0.28",
        )

    def test_lock(self):
        self.assertEqual(defaults.validate(self.cfg)["layer_height"], "0.28")
        for key, value in [
            ("nozzle_diameter", ["0.6"]),
            ("filament_type", ["PETG"]),
            ("nozzle_volume_type", ["High Flow"]),
            ("post_process", ["run"]),
        ]:
            with self.assertRaises(ValueError):
                defaults.validate({**self.cfg, key: value})

    def test_preset_resolution(self):
        root = self.root / "system/BBL/process"
        root.mkdir(parents=True)
        for name, c in [
            ("base", {"speed": 1, "a": 1}),
            ("extra", {"speed": 2, "b": 2}),
            ("child", {"inherits": "base", "include": ["extra"], "speed": 3}),
            ("loop", {"inherits": "loop"}),
        ]:
            (root / (name + ".json")).write_text(json.dumps(c))
        r = defaults.resolve(self.root, "process", "child")
        self.assertEqual([r[k] for k in ("a", "b", "speed")], [1, 2, 3])
        with self.assertRaises(ValueError):
            defaults.resolve(self.root, "process", "loop")

    def test_support_round_trip(self):
        src = self.root / "before.3mf"
        with zipfile.ZipFile(src, "w") as z:
            z.writestr(defaults.CFG, json.dumps(self.cfg))
            z.writestr(
                "Metadata/model_settings.config",
                '<config><object id="2"/><plate/></config>',
            )
            z.writestr("3D/3dmodel.model", "<model/>")
        dst = self.root / "after.3mf"
        bambu.patch_project(src, dst, [], [], [])
        self.assertEqual(
            bambu.inspect_project(src)[3]["gui_parity_missing"],
            ["enable_support", "support_type"],
        )
        self.assertEqual(bambu.inspect_project(dst)[3]["gui_parity_missing"], [])
        with zipfile.ZipFile(dst) as z:
            self.assertIn(
                "wall_loops",
                json.loads(z.read(defaults.CFG))["different_settings_to_system"][0],
            )

    def test_rank(self):
        self.assertFalse(pipeline.stable_rank({"bend": [-1, -1, 1]}))
        self.assertTrue(pipeline.stable_rank({"bend": [-1, -2, -1]}))

    def test_arc(self):
        points = arcs.points("G3 X0 Y1 I-1 J0 E1", 1, 0, 0, 1)
        self.assertEqual(points[-1], (0, 1))
        self.assertAlmostEqual(points[3][0], 2**-0.5)
        with self.assertRaises(ValueError):
            arcs.points("G3 X0 Y1 R1 E1", 1, 0, 0, 1)

    def test_doctor_preflight(self):
        rep = defaults.doctor()
        self.assertIn("capabilities", rep)
        self.assertTrue(rep["capabilities"]["printability_audit"])
        self.assertTrue(rep["capabilities"]["fit_and_coupons"])
        self.assertIn("python", rep)
        self.assertIn("bambu_studio", rep)

    def test_multifilament_validate_patch_and_verify(self):
        multi_cfg = dict(self.cfg)
        multi_cfg.update(
            filament_settings_id=[defaults.LOCK[2], defaults.LOCK[2]],
            filament_type=["PLA", "PLA"],
            filament_diameter=["1.75", "1.75"],
            filament_density=["1.26", "1.26"],
            filament_max_volumetric_speed=["21", "21"],
            different_settings_to_system=["wall_loops", "", "", ""],
        )
        s = defaults.validate(multi_cfg)
        self.assertEqual(s["filament_count"], 2)

        # Mixed invalid material must still be rejected
        bad_mix = dict(multi_cfg, filament_type=["PLA", "PETG"])
        with self.assertRaises(ValueError):
            defaults.validate(bad_mix)

        src = self.root / "multi.3mf"
        with zipfile.ZipFile(src, "w") as z:
            z.writestr(defaults.CFG, json.dumps(multi_cfg))
            z.writestr(
                "Metadata/model_settings.config",
                '<config><object id="2"><metadata key="extruder" value="2"/></object><plate/></config>',
            )
            z.writestr("3D/3dmodel.model", "<model/>")
        dst = self.root / "multi_patched.3mf"
        bambu.patch_project(src, dst, [], ["2:wall_loops=4"], [])
        _, _, objs, fmeta = bambu.inspect_project(dst)
        self.assertEqual(fmeta["filament_count"], 2)
        self.assertEqual(objs["2"]["extruder"], "2")
        self.assertEqual(objs["2"]["wall_loops"], "4")

        # Synthetic verify with multi-filament G-code config, printability, and history
        slice_dir = self.root / "slice_out"
        slice_dir.mkdir()
        gcode_lines = [
            "; HEADER_BLOCK_START",
            "; BambuStudio test",
        ]
        _, expected, _, _ = bambu.inspect_project(dst)
        for k, v in expected.items():
            if isinstance(v, list):
                gcode_lines.append(f"; {k} = " + ";".join(f'"{x}"' for x in v))
            else:
                gcode_lines.append(f'; {k} = "{v}"')
        gcode_lines += [
            "; CONFIG_BLOCK_END",
            "M83",
            "T0",
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.28",
            "; LAYER_HEIGHT:0.28",
            "; FEATURE: Outer wall",
            "G0 X10 Y10 F6000",
            "G1 X30 Y10 E1.0 F3000",
            "T1",
            "; FEATURE: Inner wall",
            "G1 X30 Y30 E1.2 F3000",
            "T65535",
        ]
        gcode_path = slice_dir / "plate_1.gcode"
        gcode_path.write_text("\n".join(gcode_lines) + "\n", encoding="utf-8")
        sha = bambu.digest(dst)
        gsha = bambu.digest(gcode_path)
        (slice_dir / "result.json").write_text(
            json.dumps(
                {
                    "return_code": 0,
                    "sliced_plates": [
                        {
                            "total_predication": 1200.0,
                            "filaments": [
                                {"id": 1, "type": "PLA", "total_used_g": 12.5},
                                {"id": 2, "type": "PLA", "total_used_g": 7.5},
                            ],
                            "feature_type_times": {
                                "Outer wall": 600.0,
                                "Prime tower": 90.0,
                                "Support": 30.0,
                            },
                        }
                    ],
                }
            )
        )
        (slice_dir / "slice.json").write_text(
            json.dumps(
                {
                    "input_sha256": sha,
                    "status": "sliced",
                    "process_returncode": 0,
                    "total_seconds": 1200.0,
                    "grams": 20.0,
                    "support_seconds": 30.0,
                    "gcode_sha256": gsha,
                    "warnings": [],
                }
            )
        )
        verified = bambu.verify(
            slice_dir,
            sha,
            bambu.inspect_project(dst),
            include_gcode_stats=True,
            include_printability=True,
            history_summary={
                "confidence": "medium",
                "matched_records": 4,
                "time_ratio_median": 1.1,
                "time_bias_pct": 10.0,
                "mass_ratio_median": 1.02,
                "mass_bias_pct": 2.0,
                "failure_counts": {},
            },
        )
        self.assertEqual(verified["filament_count"], 2)
        self.assertEqual(len(verified["filaments"]), 2)
        self.assertEqual(verified["prime_tower_seconds"], 90.0)
        self.assertEqual(verified["gcode_stats"]["filament_changes"], 1)
        self.assertIn("T0", verified["gcode_stats"]["extruder_grams"])
        self.assertIn("T1", verified["gcode_stats"]["extruder_grams"])
        self.assertTrue(verified["printability"]["ok"])
        self.assertAlmostEqual(
            verified["history_calibration"]["advisory_seconds"], 1320.0
        )

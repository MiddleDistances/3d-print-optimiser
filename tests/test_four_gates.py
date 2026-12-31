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
import archive
import bambu
import pipeline
import reliable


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

    def test_tool_sentinels_and_export_patched_preflight(self):
        gcode = self.root / "sentinels.gcode"
        gcode.write_text(
            "\n".join(
                [
                    "M83",
                    "T0",
                    "; CHANGE_LAYER",
                    "; FEATURE: Outer wall",
                    "G0 X0 Y0 F6000",
                    "G1 X20 Y0 E1.0 F3000",
                    "T255",
                    "T1000",
                    "T65535",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        stats = bambu.parse_gcode_stats(
            gcode,
            {
                "diameter_mm": 1.75,
                "density_g_cm3": 1.26,
                "layer_height": 0.2,
                "max_volumetric_speed": 21.0,
                "line_width": 0.42,
            },
        )
        self.assertEqual(stats["filament_changes"], 0)
        self.assertEqual(list(stats["extruder_grams"].keys()), ["T0"])

        existing = self.root / "already_there.3mf"
        existing.write_bytes(b"placeholder")
        with self.assertRaises(FileExistsError):
            bambu.evaluate(
                self.root / "unused.3mf",
                self.root / "cache",
                [],
                [],
                [],
                [],
                1,
                False,
                existing,
            )

    def test_pipeline_gate0_matches_stem_and_gate1_fails_unprintable(self):
        from unittest import mock

        # Minimal watertight cube 3MF with object named "part.stl"
        proj = self.root / "cube.3mf"
        obj_xml = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources><object id="1" type="model"><mesh>
    <vertices>
      <vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>
      <vertex x="10" y="10" z="0"/><vertex x="0" y="10" z="0"/>
      <vertex x="0" y="0" z="10"/><vertex x="10" y="0" z="10"/>
      <vertex x="10" y="10" z="10"/><vertex x="0" y="10" z="10"/>
    </vertices>
    <triangles>
      <triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>
      <triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>
      <triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>
      <triangle v1="3" v2="7" v3="6"/><triangle v1="3" v2="6" v3="2"/>
      <triangle v1="0" v2="4" v3="7"/><triangle v1="0" v2="7" v3="3"/>
      <triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/>
    </triangles>
  </mesh></object></resources>
</model>"""
        main_xml = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
       xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">
  <resources>
    <object id="2" type="model"><components>
      <component p:path="/3D/Objects/object_1.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>
    </components></object>
  </resources>
  <build><item objectid="2" transform="1 0 0 0 1 0 0 0 1 128 128 5"/></build>
</model>"""
        rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/Objects/object_1.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>"""
        model_cfg = """<config>
  <object id="2">
    <metadata key="name" value="part.stl"/>
    <part id="1" subtype="normal_part"/>
  </object>
  <plate>
    <model_instance>
      <metadata key="object_id" value="2"/>
      <metadata key="identify_id" value="101"/>
    </model_instance>
  </plate>
</config>"""
        with zipfile.ZipFile(proj, "w") as z:
            z.writestr(defaults.CFG, json.dumps(self.cfg))
            z.writestr("Metadata/model_settings.config", model_cfg)
            z.writestr("3D/3dmodel.model", main_xml)
            z.writestr("3D/_rels/3dmodel.model.rels", rels_xml)
            z.writestr("3D/Objects/object_1.model", obj_xml)

        audit = pipeline.gate0(proj, "part")
        self.assertEqual(audit["bed_origin_mm"], [128.0, 128.0, 0.0])

        # Gate 1 must raise when printability fails (unintended 22 mm unsupported roof)
        ev_dir = self.root / "ev"
        ev_dir.mkdir()
        bad_gcode = ev_dir / "plate_1.gcode"
        bad_gcode.write_text(
            "\n".join(
                [
                    "; HEADER_BLOCK_START",
                    "; line_width = 0.42",
                    "; CONFIG_BLOCK_END",
                    "M83",
                    "; CHANGE_LAYER",
                    "; Z_HEIGHT:0.20",
                    "; LAYER_HEIGHT:0.20",
                    "; FEATURE: Outer wall",
                    "G0 X0 Y0",
                    "G1 X4 Y0 E1",
                    "G1 X4 Y10 E1",
                    "G1 X0 Y10 E1",
                    "G1 X0 Y0 E1",
                    "G0 X26 Y0",
                    "G1 X30 Y0 E1",
                    "G1 X30 Y10 E1",
                    "G1 X26 Y10 E1",
                    "G1 X26 Y0 E1",
                    "; CHANGE_LAYER",
                    "; Z_HEIGHT:0.40",
                    "; LAYER_HEIGHT:0.20",
                    "; FEATURE: Internal solid infill",
                    "G0 X2 Y5",
                    "G1 X28 Y5 E2",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        fake_row = {
            "evidence": str(ev_dir),
            "gcode_sha256": bambu.digest(bad_gcode),
        }
        with mock.patch.object(pipeline, "slice_plate", return_value=fake_row):
            with self.assertRaisesRegex(ValueError, "Gate 1 printability failed"):
                pipeline.gate1(proj, "part", {}, self.root / "cache", 2.5)

    def test_mixed_scale_plate_detection_and_warning(self):
        def box_model(lx: float, ly: float, lz: float) -> str:
            return f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources><object id="1" type="model"><mesh>
    <vertices>
      <vertex x="0" y="0" z="0"/><vertex x="{lx}" y="0" z="0"/>
      <vertex x="{lx}" y="{ly}" z="0"/><vertex x="0" y="{ly}" z="0"/>
      <vertex x="0" y="0" z="{lz}"/><vertex x="{lx}" y="0" z="{lz}"/>
      <vertex x="{lx}" y="{ly}" z="{lz}"/><vertex x="0" y="{ly}" z="{lz}"/>
    </vertices>
    <triangles>
      <triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>
      <triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>
      <triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>
      <triangle v1="3" v2="7" v3="6"/><triangle v1="3" v2="6" v3="2"/>
      <triangle v1="0" v2="4" v3="7"/><triangle v1="0" v2="7" v3="3"/>
      <triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/>
    </triangles>
  </mesh></object></resources>
</model>"""

        def write_two_part_3mf(path: Path, small_xy: float, big_xy: float) -> Path:
            main_xml = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
       xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">
  <resources>
    <object id="2" type="model"><components>
      <component p:path="/3D/Objects/object_1.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>
    </components></object>
    <object id="3" type="model"><components>
      <component p:path="/3D/Objects/object_2.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>
    </components></object>
  </resources>
  <build>
    <item objectid="2" transform="1 0 0 0 1 0 0 0 1 20 20 0"/>
    <item objectid="3" transform="1 0 0 0 1 0 0 0 1 120 120 0"/>
  </build>
</model>"""
            rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/Objects/object_1.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
  <Relationship Target="/3D/Objects/object_2.model" Id="rel-2" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>"""
            model_cfg = """<config>
  <object id="2"><metadata key="name" value="key.stl"/><part id="1" subtype="normal_part"/></object>
  <object id="3"><metadata key="name" value="frame.stl"/><part id="1" subtype="normal_part"/></object>
  <plate>
    <model_instance><metadata key="object_id" value="2"/><metadata key="identify_id" value="11"/></model_instance>
    <model_instance><metadata key="object_id" value="3"/><metadata key="identify_id" value="12"/></model_instance>
  </plate>
</config>"""
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(defaults.CFG, json.dumps(self.cfg))
                z.writestr("Metadata/model_settings.config", model_cfg)
                z.writestr("3D/3dmodel.model", main_xml)
                z.writestr("3D/_rels/3dmodel.model.rels", rels_xml)
                z.writestr("3D/Objects/object_1.model", box_model(small_xy, small_xy, 5))
                z.writestr("3D/Objects/object_2.model", box_model(big_xy, big_xy, 10))
            return path

        mixed = write_two_part_3mf(self.root / "mixed.3mf", 10.0, 60.0)
        aud_mixed = archive.audit_archive(mixed)
        self.assertEqual(aud_mixed["smallest_xy_area_mm2"], 100.0)
        self.assertEqual(aud_mixed["largest_xy_area_mm2"], 3600.0)
        self.assertEqual(aud_mixed["xy_area_ratio"], 36.0)
        self.assertTrue(aud_mixed["mixed_scale_plate"])
        _, _, _, fmeta = bambu.inspect_project(mixed)
        self.assertTrue(fmeta["mixed_scale_plate"])

        balanced = write_two_part_3mf(self.root / "balanced.3mf", 30.0, 50.0)
        aud_bal = archive.audit_archive(balanced)
        self.assertFalse(aud_bal["mixed_scale_plate"])

    def test_reliable_audit_and_patch_multifilament_and_precision(self):
        import subprocess

        stock_cfg = dict(self.cfg)
        stock_cfg.update(
            printer_model="Bambu Lab P2S",
            filament_settings_id=[defaults.LOCK[2], defaults.LOCK[2]],
            filament_type=["PLA", "PLA"],
            filament_max_volumetric_speed=["21", "21"],
            layer_height="0.28",
            sparse_infill_speed="270",
            internal_solid_infill_speed="250",
            gap_infill_speed="200",
            initial_layer_speed="50",
            initial_layer_infill_speed="105",
            outer_wall_speed="200",
            inner_wall_speed="300",
            top_surface_speed="200",
            sparse_infill_pattern="grid",
            top_shell_layers="3",
            different_settings_to_system=["wall_loops", "", "", ""],
        )
        # Read-only audit flags violations without mutating config
        snapshot = json.dumps(stock_cfg, sort_keys=True)
        aud = reliable.audit_config(stock_cfg, precision=False)
        self.assertFalse(aud["ok"])
        self.assertEqual(aud["mode"], "reliable")
        vkeys = {v["key"] for v in aud["violations"]}
        self.assertTrue(
            {
                "layer_height",
                "sparse_infill_speed",
                "filament_max_volumetric_speed",
                "sparse_infill_pattern",
                "top_shell_layers",
            }
            <= vkeys
        )
        self.assertEqual(json.dumps(stock_cfg, sort_keys=True), snapshot)

        src = self.root / "stock_multi.3mf"
        model_cfg = (
            '<config><object id="2">'
            '<metadata key="sparse_infill_speed" value="250"/>'
            '<metadata key="top_shell_layers" value="3"/>'
            "</object><plate/></config>"
        )
        with zipfile.ZipFile(src, "w") as z:
            z.writestr(defaults.CFG, json.dumps(stock_cfg))
            z.writestr("Metadata/model_settings.config", model_cfg)
            z.writestr("3D/3dmodel.model", "<model/>")
            z.writestr("Metadata/plate_1.gcode", "; stale gcode")
            z.writestr("Metadata/slice_info.config", "<config/>")

        dst = self.root / "derated.3mf"
        rep = reliable.patch(src, dst, precision=False)
        self.assertTrue(rep["audit"]["ok"])
        with zipfile.ZipFile(dst) as z:
            names = set(z.namelist())
            self.assertNotIn("Metadata/plate_1.gcode", names)
            self.assertNotIn("Metadata/slice_info.config", names)
            patched_cfg = json.loads(z.read(defaults.CFG))
            patched_model = z.read("Metadata/model_settings.config").decode("utf-8")
        self.assertEqual(patched_cfg["layer_height"], "0.24")
        self.assertEqual(patched_cfg["sparse_infill_pattern"], "gyroid")
        self.assertEqual(patched_cfg["top_shell_layers"], "5")
        self.assertEqual(patched_cfg["filament_max_volumetric_speed"], ["14", "14"])
        groups = patched_cfg["different_settings_to_system"]
        self.assertEqual(len(groups), 4)
        self.assertIn("sparse_infill_speed", groups[0].split(";"))
        self.assertIn("filament_max_volumetric_speed", groups[1].split(";"))
        self.assertIn("filament_max_volumetric_speed", groups[2].split(";"))
        self.assertIn('key="sparse_infill_speed" value="120"', patched_model)
        self.assertIn('key="top_shell_layers" value="5"', patched_model)

        # Precision mode converts rectilinear -> zig-zag and caps flow/speeds tighter
        rect_cfg = dict(stock_cfg, sparse_infill_pattern="rectilinear")
        src_p = self.root / "stock_rect.3mf"
        with zipfile.ZipFile(src_p, "w") as z:
            z.writestr(defaults.CFG, json.dumps(rect_cfg))
            z.writestr("Metadata/model_settings.config", "<config><object id='2'/><plate/></config>")
            z.writestr("3D/3dmodel.model", "<model/>")
        dst_p = self.root / "precision.3mf"
        rep_p = reliable.patch(src_p, dst_p, precision=True)
        self.assertTrue(rep_p["audit"]["ok"])
        self.assertEqual(rep_p["mode"], "precision")
        with zipfile.ZipFile(dst_p) as z:
            pcfg = json.loads(z.read(defaults.CFG))
        self.assertEqual(pcfg["layer_height"], "0.16")
        self.assertEqual(pcfg["sparse_infill_pattern"], "zig-zag")
        self.assertEqual(pcfg["initial_layer_speed"], "25")
        self.assertEqual(pcfg["outer_wall_speed"], "45")
        self.assertEqual(pcfg["filament_max_volumetric_speed"], ["10", "10"])

        # CLI audit exits 1 on stock, 0 on derated
        rel_script = Path(__file__).resolve().parents[1] / "scripts/gates/reliable.py"
        r_bad = subprocess.run(
            [sys.executable, "-B", str(rel_script), "audit", str(src)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_bad.returncode, 1)
        r_ok = subprocess.run(
            [sys.executable, "-B", str(rel_script), "audit", str(dst)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_ok.returncode, 0)

    def test_beads_stress_alignment_diagnostic(self):
        import numpy as np
        import beads

        # Build a clean 5x2x2 voxel bar along X (50 x 20 x 20 mm, h=10 mm)
        # Fixed at x=0, pulled in +X at x=50 -> uniaxial sigma_x tension!
        nx, ny, nz, h = 5, 2, 2, 10.0
        coords = np.array(
            [
                [ix * h, iy * h, iz * h]
                for ix in range(nx + 1)
                for iy in range(ny + 1)
                for iz in range(nz + 1)
            ],
            dtype=float,
        )

        def nid(ix, iy, iz):
            return ix * (ny + 1) * (nz + 1) + iy * (nz + 1) + iz

        elems = []
        for ix in range(nx):
            for iy in range(ny):
                for iz in range(nz):
                    elems.append(
                        [
                            nid(ix, iy, iz),
                            nid(ix + 1, iy, iz),
                            nid(ix + 1, iy + 1, iz),
                            nid(ix, iy + 1, iz),
                            nid(ix, iy, iz + 1),
                            nid(ix + 1, iy, iz + 1),
                            nid(ix + 1, iy + 1, iz + 1),
                            nid(ix, iy + 1, iz + 1),
                        ]
                    )
        elems_arr = np.asarray(elems, dtype=int)
        card = json.loads(beads.PLA_CARD.read_text())["cases"]["nominal"]
        loads_cfg = {
            "fixed": [[-1, -1, -1, 1, 21, 21]],
            "pads": [[49, -1, -1, 51, 21, 21]],
            "loads_N": {"pull_x": [100.0, 0.0, 0.0]},
        }

        # Case 1: beads aligned along X (theta = 0 -> 0 deg) -> aligned_pct ~ 100%, weak_alignment=False
        vox_x = {
            "nodes": coords,
            "elems": elems_arr,
            "fill": np.ones(len(elems_arr)),
            "theta": np.zeros(len(elems_arr), dtype=int),
            "pitch": h,
        }
        res_x = beads._solve_generic_loads(vox_x, card, loads_cfg)
        ba_x = res_x["pull_x"]["bead_alignment"]
        self.assertGreater(ba_x["peak_voxels"], 0)
        self.assertGreaterEqual(ba_x["aligned_pct"], 90.0)
        self.assertFalse(ba_x["weak_alignment"])

        # Case 2: beads aligned along Y (theta = 6 -> 90 deg) under X tension -> cross_bead_pct ~ 100%, weak_alignment=True
        vox_y = dict(vox_x, theta=np.full(len(elems_arr), 6, dtype=int))
        res_y = beads._solve_generic_loads(vox_y, card, loads_cfg)
        ba_y = res_y["pull_x"]["bead_alignment"]
        self.assertGreaterEqual(ba_y["cross_bead_pct"], 90.0)
        self.assertTrue(ba_y["weak_alignment"])

        # Case 3: Z-opening pull on a vertical stub fixed at z=0, pulled +Z at z=20 -> z_opening_pct dominant, weak_alignment=True
        loads_z = {
            "fixed": [[-1, -1, -1, 51, 21, 1]],
            "pads": [[-1, -1, 19, 51, 21, 21]],
            "loads_N": {"pull_z": [0.0, 0.0, 100.0]},
        }
        res_z = beads._solve_generic_loads(vox_x, card, loads_z)
        ba_z = res_z["pull_z"]["bead_alignment"]
        self.assertGreaterEqual(ba_z["z_opening_pct"], 90.0)
        self.assertTrue(ba_z["weak_alignment"])

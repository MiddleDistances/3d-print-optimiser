"""Unit tests for Gate 1 G-code printability diagnostics."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/gates"))
import printability


def _rect_loop(x0, y0, x1, y1, e=1.0):
    return [
        f"G0 X{x0:.2f} Y{y0:.2f}",
        f"G1 X{x1:.2f} Y{y0:.2f} E{e:.3f}",
        f"G1 X{x1:.2f} Y{y1:.2f} E{e:.3f}",
        f"G1 X{x0:.2f} Y{y1:.2f} E{e:.3f}",
        f"G1 X{x0:.2f} Y{y0:.2f} E{e:.3f}",
    ]


def _write_gcode(path: Path, body_lines: list[str]) -> Path:
    header = [
        "; HEADER_BLOCK_START",
        "; BambuStudio test",
        "; line_width = 0.42",
        "; CONFIG_BLOCK_END",
        "M83",
    ]
    path.write_text("\n".join(header + body_lines) + "\n", encoding="utf-8")
    return path


class PrintabilityTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def test_clean_supported_box_passes(self):
        lines = []
        for idx in range(1, 5):
            z = idx * 0.20
            lines += [
                "; CHANGE_LAYER",
                f"; Z_HEIGHT:{z:.2f}",
                "; LAYER_HEIGHT:0.20",
                "; FEATURE: Outer wall",
                *_rect_loop(10, 10, 30, 30),
                "; FEATURE: Inner wall",
                *_rect_loop(10.5, 10.5, 29.5, 29.5),
            ]
        g = _write_gcode(self.root / "clean.gcode", lines)
        rep = printability.analyze_gcode(g, cad_size_mm=(20.4, 20.4, 0.8))
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["unsupported"]["max_unintended_span_mm"], 0.0)
        self.assertEqual(rep["walls"]["single_perimeter_count"], 0)
        self.assertEqual(rep["supports"]["trapped_support_layers"], [])

    def test_unintended_unsupported_roof_fails(self):
        # Layer 0 has only two distant pillars at x=0..4 and x=26..30.
        # Layer 1 tries to print an Internal solid infill roof across x=4..26 (22 mm span).
        lines = [
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.20",
            "; LAYER_HEIGHT:0.20",
            "; FEATURE: Outer wall",
            *_rect_loop(0, 0, 4, 10),
            *_rect_loop(26, 0, 30, 10),
            "; FEATURE: Inner wall",
            *_rect_loop(0.5, 0.5, 3.5, 9.5),
            *_rect_loop(26.5, 0.5, 29.5, 9.5),
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.40",
            "; LAYER_HEIGHT:0.20",
            "; FEATURE: Outer wall",
            *_rect_loop(0, 0, 4, 10),
            *_rect_loop(26, 0, 30, 10),
            "; FEATURE: Inner wall",
            *_rect_loop(0.5, 0.5, 3.5, 9.5),
            *_rect_loop(26.5, 0.5, 29.5, 9.5),
            "; FEATURE: Internal solid infill",
            "G0 X2.00 Y5.00",
            "G1 X28.00 Y5.00 E2.000",
        ]
        g = _write_gcode(self.root / "roof.gcode", lines)
        rep = printability.analyze_gcode(g)
        self.assertFalse(rep["ok"])
        self.assertGreater(rep["unsupported"]["max_unintended_span_mm"], 15.0)
        codes = {f["code"]: f["severity"] for f in rep["flags"]}
        self.assertEqual(codes.get("unsupported_roof_or_wall"), "fail")

    def test_anchored_vs_unanchored_bridge(self):
        # Anchored bridge between pillars at x=0..4 and x=14..18 (10 mm span)
        anchored_lines = [
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.20",
            "; LAYER_HEIGHT:0.20",
            "; FEATURE: Outer wall",
            *_rect_loop(0, 0, 4, 10),
            *_rect_loop(14, 0, 18, 10),
            "; FEATURE: Inner wall",
            *_rect_loop(0.5, 0.5, 3.5, 9.5),
            *_rect_loop(14.5, 0.5, 17.5, 9.5),
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.40",
            "; LAYER_HEIGHT:0.20",
            "; FEATURE: Bridge",
            "G0 X3.50 Y5.00",
            "G1 X14.50 Y5.00 E1.000",
        ]
        rep_ok = printability.analyze_gcode(
            _write_gcode(self.root / "bridge_ok.gcode", anchored_lines)
        )
        self.assertTrue(rep_ok["ok"])
        self.assertEqual(rep_ok["bridges"]["count"], 1)
        self.assertEqual(rep_ok["bridges"]["unanchored_count"], 0)

        # Unanchored bridge floating in mid-air (starts at x=6, ends at x=12)
        floating_lines = anchored_lines[:-2] + [
            "G0 X6.00 Y5.00",
            "G1 X12.00 Y5.00 E0.800",
        ]
        rep_bad = printability.analyze_gcode(
            _write_gcode(self.root / "bridge_bad.gcode", floating_lines)
        )
        self.assertEqual(rep_bad["bridges"]["unanchored_count"], 1)
        self.assertIn("unanchored_bridge", {f["code"] for f in rep_bad["flags"]})

    def test_trapped_support_vs_open_top_support(self):
        # Sealed box: layer 0 solid floor, layers 1-2 perimeter + enclosed support, layer 3 solid roof
        def solid_fill(x0, y0, x1, y1, step=1.0):
            out = []
            y = y0
            while y <= y1 + 1e-6:
                out += [f"G0 X{x0:.2f} Y{y:.2f}", f"G1 X{x1:.2f} Y{y:.2f} E1.000"]
                y += step
            return out

        base = [
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.20",
            "; LAYER_HEIGHT:0.20",
            "; FEATURE: Outer wall",
            *_rect_loop(0, 0, 20, 20),
            "; FEATURE: Inner wall",
            *_rect_loop(0.5, 0.5, 19.5, 19.5),
            "; FEATURE: Bottom surface",
            *solid_fill(1, 1, 19, 19, 1.0),
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.40",
            "; LAYER_HEIGHT:0.20",
            "; FEATURE: Outer wall",
            *_rect_loop(0, 0, 20, 20),
            "; FEATURE: Inner wall",
            *_rect_loop(0.5, 0.5, 19.5, 19.5),
            "; FEATURE: Support",
            "G0 X8.00 Y10.00",
            "G1 X12.00 Y10.00 E0.500",
        ]
        # Open-top cavity: horizontally enclosed, NOT capped above -> warning only, still ok=True
        rep_open = printability.analyze_gcode(
            _write_gcode(self.root / "open_sup.gcode", base)
        )
        self.assertEqual(rep_open["supports"]["trapped_support_layers"], [])
        self.assertEqual(rep_open["supports"]["horizontally_enclosed_layers"], [1])
        self.assertIn("enclosed_supports", {f["code"] for f in rep_open["flags"]})

        # Add solid roof at layer 2 -> trapped support!
        sealed = base + [
            "; CHANGE_LAYER",
            "; Z_HEIGHT:0.60",
            "; LAYER_HEIGHT:0.20",
            "; FEATURE: Outer wall",
            *_rect_loop(0, 0, 20, 20),
            "; FEATURE: Inner wall",
            *_rect_loop(0.5, 0.5, 19.5, 19.5),
            "; FEATURE: Top surface",
            *solid_fill(1, 1, 19, 19, 1.0),
        ]
        rep_trapped = printability.analyze_gcode(
            _write_gcode(self.root / "trapped_sup.gcode", sealed)
        )
        self.assertFalse(rep_trapped["ok"])
        self.assertEqual(rep_trapped["supports"]["trapped_support_layers"], [1])
        codes = {f["code"]: f["severity"] for f in rep_trapped["flags"]}
        self.assertEqual(codes.get("trapped_supports"), "fail")

    def test_single_perimeter_cad_loss_seams_and_tool_changes(self):
        lines = ["T0"]
        for i in range(1, 13):
            z = i * 0.20
            if i == 6:
                lines.append("T1")
            if i == 9:
                lines.append("T0")
            lines += [
                "; CHANGE_LAYER",
                f"; Z_HEIGHT:{z:.2f}",
                "; LAYER_HEIGHT:0.20",
                "; FEATURE: Outer wall",
                *_rect_loop(10, 10, 20, 20),
            ]
        lines.append("T65535")  # end-sequence diagnostic, not a real filament change
        g = _write_gcode(self.root / "seam_thin.gcode", lines)
        rep = printability.analyze_gcode(g, cad_size_mm=(15.0, 10.4, 2.4))
        self.assertEqual(rep["filament_changes"], 2)
        self.assertEqual(rep["walls"]["single_perimeter_count"], 12)
        flag_codes = {f["code"] for f in rep["flags"]}
        self.assertIn("single_perimeter_layers", flag_codes)
        self.assertIn("missing_cad_feature_or_size_loss", flag_codes)
        self.assertIn("aligned_vertical_seam", flag_codes)

    def test_percentage_line_widths_and_ams_tool_sentinels(self):
        path = self.root / "pct_and_sentinels.gcode"
        path.write_text(
            "\n".join(
                [
                    "; HEADER_BLOCK_START",
                    "; BambuStudio test",
                    "; line_width = 105%",
                    "; initial_layer_line_width = 120%",
                    "; initial_layer_print_height = 0.2",
                    "; CONFIG_BLOCK_END",
                    "M83",
                    "T0",
                    "; CHANGE_LAYER",
                    "; Z_HEIGHT:0.20",
                    "; LAYER_HEIGHT:0.20",
                    "; FEATURE: Outer wall",
                    *_rect_loop(10, 10, 30, 30),
                    "; FEATURE: Inner wall",
                    *_rect_loop(10.5, 10.5, 29.5, 29.5),
                    "T255",
                    "T1000",
                    "T65535",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        rep = printability.analyze_gcode(path)
        self.assertTrue(rep["ok"])
        self.assertAlmostEqual(rep["line_width_mm"], 0.42, places=3)
        self.assertAlmostEqual(rep["adhesion"]["nominal_first_line_mm"], 0.42, places=3)
        self.assertEqual(rep["filament_changes"], 0)

    def test_first_transition_undercut_and_safe_overlap(self):
        # Layer 0 shrunk inward by 0.50 mm vs Layer 1 outer wall (w0=0.50, w1=0.42 -> overlap = -0.04 mm)
        bad_path = self.root / "l1_l2_undercut.gcode"
        bad_path.write_text(
            "\n".join(
                [
                    "; HEADER_BLOCK_START",
                    "; BambuStudio test",
                    "; line_width = 0.42",
                    "; outer_wall_line_width = 0.42",
                    "; initial_layer_line_width = 0.50",
                    "; initial_layer_print_height = 0.20",
                    "; elefant_foot_compensation = 0.20",
                    "; CONFIG_BLOCK_END",
                    "M83",
                    "; CHANGE_LAYER",
                    "; Z_HEIGHT:0.20",
                    "; LAYER_HEIGHT:0.20",
                    "; FEATURE: Outer wall",
                    *_rect_loop(10.50, 10.50, 29.50, 29.50),
                    "; FEATURE: Inner wall",
                    *_rect_loop(11.00, 11.00, 29.00, 29.00),
                    "; CHANGE_LAYER",
                    "; Z_HEIGHT:0.40",
                    "; LAYER_HEIGHT:0.20",
                    "; FEATURE: Outer wall",
                    *_rect_loop(10.00, 10.00, 30.00, 30.00),
                    "; FEATURE: Inner wall",
                    *_rect_loop(10.45, 10.45, 29.55, 29.55),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        rep_bad = printability.analyze_gcode(bad_path)
        self.assertTrue(rep_bad["ok"])
        ft = rep_bad["adhesion"]["first_transition"]
        self.assertIsNotNone(ft)
        self.assertGreaterEqual(ft["max_shift_mm"], 0.49)
        self.assertLess(ft["min_overlap_mm"], 0.0)
        self.assertGreater(ft["undercut_mm"], 50.0)
        self.assertIn("first_transition_undercut", {f["code"] for f in rep_bad["flags"]})

        # Smaller 0.15 mm shift leaves ample +0.31 mm bead overlap -> no undercut warning
        good_path = self.root / "l1_l2_safe.gcode"
        good_path.write_text(
            "\n".join(
                [
                    "; HEADER_BLOCK_START",
                    "; BambuStudio test",
                    "; line_width = 0.42",
                    "; outer_wall_line_width = 0.42",
                    "; initial_layer_line_width = 0.50",
                    "; initial_layer_print_height = 0.20",
                    "; CONFIG_BLOCK_END",
                    "M83",
                    "; CHANGE_LAYER",
                    "; Z_HEIGHT:0.20",
                    "; LAYER_HEIGHT:0.20",
                    "; FEATURE: Outer wall",
                    *_rect_loop(10.15, 10.15, 29.85, 29.85),
                    "; FEATURE: Inner wall",
                    *_rect_loop(10.65, 10.65, 29.35, 29.35),
                    "; CHANGE_LAYER",
                    "; Z_HEIGHT:0.40",
                    "; LAYER_HEIGHT:0.20",
                    "; FEATURE: Outer wall",
                    *_rect_loop(10.00, 10.00, 30.00, 30.00),
                    "; FEATURE: Inner wall",
                    *_rect_loop(10.45, 10.45, 29.55, 29.55),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        rep_good = printability.analyze_gcode(good_path)
        self.assertGreater(rep_good["adhesion"]["first_transition"]["min_overlap_mm"], 0.25)
        self.assertEqual(rep_good["adhesion"]["first_transition"]["undercut_mm"], 0.0)
        self.assertNotIn("first_transition_undercut", {f["code"] for f in rep_good["flags"]})

    def test_crossing_infill_high_speed_advisory(self):
        def make_case(name: str, pattern: str, speed: int, flow: float) -> dict:
            p = self.root / f"{name}.gcode"
            p.write_text(
                "\n".join(
                    [
                        "; HEADER_BLOCK_START",
                        "; BambuStudio test",
                        "; line_width = 0.42",
                        f"; sparse_infill_pattern = {pattern}",
                        f"; sparse_infill_speed = {speed}",
                        f"; filament_max_volumetric_speed = {flow}",
                        "; CONFIG_BLOCK_END",
                        "M83",
                        "; CHANGE_LAYER",
                        "; Z_HEIGHT:0.20",
                        "; LAYER_HEIGHT:0.20",
                        "; FEATURE: Outer wall",
                        *_rect_loop(10, 10, 30, 30),
                        "; FEATURE: Inner wall",
                        *_rect_loop(10.5, 10.5, 29.5, 29.5),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            return printability.analyze_gcode(p)

        fast_grid = make_case("fast_grid", "grid", 270, 21.0)
        self.assertIn(
            "crossing_infill_high_speed", {f["code"] for f in fast_grid["flags"]}
        )

        fast_gyroid = make_case("fast_gyroid", "gyroid", 270, 21.0)
        self.assertNotIn(
            "crossing_infill_high_speed", {f["code"] for f in fast_gyroid["flags"]}
        )

        derated_grid = make_case("derated_grid", "grid", 120, 14.0)
        self.assertNotIn(
            "crossing_infill_high_speed", {f["code"] for f in derated_grid["flags"]}
        )

    def test_thermal_fast_and_cold_weld_checks(self):
        # 4 layers: L0 + L1 + L2 + L3; L1 & L2 are tiny fast tips (20 mm at 60 mm/s = 0.33 s < 6 s)
        fast_lines = ["M106 S255"]
        for i in range(1, 5):
            z = i * 0.20
            fast_lines += [
                "; CHANGE_LAYER",
                f"; Z_HEIGHT:{z:.2f}",
                "; LAYER_HEIGHT:0.20",
                "; FEATURE: Outer wall",
                "G0 X10.00 Y10.00 F6000",
                "G1 X15.00 Y10.00 E0.2 F3600",
                "G1 X15.00 Y15.00 E0.2 F3600",
                "G1 X10.00 Y15.00 E0.2 F3600",
                "G1 X10.00 Y10.00 E0.2 F3600",
            ]
        rep_fast = printability.analyze_gcode(
            _write_gcode(self.root / "fast_tip.gcode", fast_lines)
        )
        self.assertEqual(rep_fast["thermal"]["fast_layers"], [1, 2])
        self.assertLess(rep_fast["thermal"]["min_layer_time_s"], 6.0)
        fast_flags = [f for f in rep_fast["flags"] if f["code"] == "thermal_layer_too_fast"]
        self.assertEqual(len(fast_flags), 1)
        self.assertIsNotNone(fast_flags[0]["location_xyz"])

        # Slow large layer (>55 s) at 100% fan -> cold_weld_risk
        # 4000 mm at 50 mm/s = 80 s (>55 s) with M106 S255 (100% fan)
        cold_lines = ["M106 S255", "M106 P2 S0"]  # aux fan P2 must be ignored
        for i in range(1, 3):
            z = i * 0.20
            cold_lines += [
                "; CHANGE_LAYER",
                f"; Z_HEIGHT:{z:.2f}",
                "; LAYER_HEIGHT:0.20",
                "; FEATURE: Outer wall",
                "G0 X0.00 Y0.00 F6000",
            ]
            for row in range(20):
                y = float(row)
                cold_lines += [
                    f"G1 X100.00 Y{y:.2f} E2.0 F3000",
                    f"G1 X0.00 Y{y + 0.5:.2f} E2.0 F3000",
                ]
        rep_cold = printability.analyze_gcode(
            _write_gcode(self.root / "cold_weld.gcode", cold_lines)
        )
        self.assertGreater(rep_cold["thermal"]["max_layer_time_s"], 55.0)
        self.assertTrue(rep_cold["thermal"]["slow_high_fan_layers"])
        cold_flags = [f for f in rep_cold["flags"] if f["code"] == "cold_weld_risk"]
        self.assertEqual(len(cold_flags), 1)
        self.assertIsNotNone(cold_flags[0]["location_xyz"])

    def test_stability_com_tip_over_check(self):
        # Tall leaning tower: Layer 0 base at X=0..10, Y=0..10; upper layers shift to X=15..25 up to Z=16 mm
        lines = []
        for idx in range(1, 81):
            z = idx * 0.20
            x0 = 0.0 if idx == 1 else (15.0 if idx > 10 else 0.0 + idx * 1.0)
            lines += [
                "; CHANGE_LAYER",
                f"; Z_HEIGHT:{z:.2f}",
                "; LAYER_HEIGHT:0.20",
                "; FEATURE: Outer wall",
                *_rect_loop(x0, 0.0, x0 + 10.0, 10.0),
                "; FEATURE: Inner wall",
                *_rect_loop(x0 + 0.5, 0.5, x0 + 9.5, 9.5),
            ]
        rep = printability.analyze_gcode(
            _write_gcode(self.root / "leaning_tower.gcode", lines)
        )
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["stability"]["com_inside_hull"])
        self.assertLess(rep["stability"]["com_margin_mm"], -1.0)
        self.assertGreaterEqual(rep["stability"]["l0_hull_vertices"], 4)
        tip = [f for f in rep["flags"] if f["code"] == "stability_tip_risk"]
        self.assertEqual(len(tip), 1)
        self.assertEqual(tip[0]["severity"], "fail")
        self.assertEqual(tip[0]["location_xyz"], rep["stability"]["com_xyz_mm"])

    def test_fan_bridge_low_and_slow_layer_overcooling_and_preview_html(self):
        import json
        import subprocess

        # 6 slow layers (<35 mm/s -> F1500 = 25 mm/s) at 100% fan + a 12 mm bridge at 30% fan (M106 S76)
        lines = ["M106 S255", "M106 P2 S0"]
        for idx in range(1, 7):
            z = idx * 0.20
            lines += [
                "; CHANGE_LAYER",
                f"; Z_HEIGHT:{z:.2f}",
                "; LAYER_HEIGHT:0.20",
                "M106 S255",
                "; FEATURE: Outer wall",
                "G0 X0.00 Y0.00 F6000",
                "G1 X10.00 Y0.00 E1.0 F1500",
                "G1 X10.00 Y10.00 E1.0 F1500",
                "G1 X0.00 Y10.00 E1.0 F1500",
                "G1 X0.00 Y0.00 E1.0 F1500",
                "; FEATURE: Inner wall",
                "G0 X0.50 Y0.50 F6000",
                "G1 X9.50 Y0.50 E1.0 F1500",
                "G1 X9.50 Y9.50 E1.0 F1500",
                "G1 X0.50 Y9.50 E1.0 F1500",
                "G1 X0.50 Y0.50 E1.0 F1500",
            ]
            if idx == 3:
                lines += [
                    "M106 S76",
                    "; FEATURE: Bridge",
                    "G0 X0.50 Y5.00 F6000",
                    "G1 X12.50 Y5.00 E1.0 F1800",
                ]
        gpath = _write_gcode(self.root / "fan_checks.gcode", lines)
        rep = printability.analyze_gcode(gpath)
        self.assertTrue(rep["fan"]["fan_commands_seen"])
        self.assertLess(rep["fan"]["bridge_fan_pct"], 60.0)
        self.assertGreaterEqual(len(rep["fan"]["slow_overcooled_layers"]), 5)
        codes = {f["code"] for f in rep["flags"]}
        self.assertIn("bridge_low_fan", codes)
        self.assertIn("slow_layer_overcooling", codes)
        # Every flag carries standardized location_xyz key
        for flag in rep["flags"]:
            self.assertIn("location_xyz", flag)

        # CLI --preview writes a self-contained zero-CDN HTML5 3D viewer
        preview_out = self.root / "defects.html"
        script = Path(__file__).resolve().parents[1] / "scripts/gates/printability.py"
        proc = subprocess.run(
            [sys.executable, "-B", str(script), str(gpath), "--preview", str(preview_out)],
            capture_output=True,
            text=True,
            check=True,
        )
        cli_rep = json.loads(proc.stdout)
        self.assertEqual(cli_rep["preview_html"], str(preview_out))
        self.assertTrue(preview_out.is_file())
        html_text = preview_out.read_text(encoding="utf-8")
        self.assertIn("<canvas", html_text)
        self.assertIn("#0b141a", html_text)
        self.assertIn("bridge_low_fan", html_text)
        self.assertNotIn("https://", html_text)
        self.assertNotIn("http://", html_text)


if __name__ == "__main__":
    unittest.main()

import sys
import tempfile
import unittest
from pathlib import Path

base = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(base), str(base / "gates")]
import fit
import printability


class PrintGauges(unittest.TestCase):
    def test_profile(self):
        cfg = dict(
            outer_wall_line_width="0.42",
            inner_wall_line_width="0.45",
            initial_layer_line_width=["0.5"],
            initial_layer_print_height=".2",
            layer_height=".24",
        )
        g = fit.wall_gauges(cfg, 3)
        self.assertEqual(g["wall_mm"], [0.42, 0.7885, 1.18699])
        self.assertEqual(g["first_layer_mm"], [0.5, 0.95708, 1.41416])
        for v in (0, "100%", "nan", [0.4, 0.5]):
            with self.assertRaises(ValueError):
                fit.wall_gauges(dict(cfg, layer_height=v))

    def test_joined_fingers_and_auxiliary(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test.gcode"
            for mode in ["classic", "arachne"]:
                p.write_text(f"""; wall_generator = {mode}
; initial_layer_line_width = 0.5
; initial_layer_print_height = 0.2
M83
; CHANGE_LAYER
; Z_HEIGHT:0.2
; FEATURE: Outer wall
; LINE_WIDTH: 0.5
G0 X0 Y0
G1 X10 Y0 E1
G1 X10 Y0.5 E0.1
G1 X0 Y0.5 E1
G1 X0 Y5 E0.5
G1 X10 Y5 E1
G1 X10 Y5.5 E0.1
G1 X0 Y5.5 E1
G0 X0.5 Y0
G1 X0.5 Y5.5 E1
G0 X1 Y0
G1 X1 Y5.5 E1
G0 X15 Y0
G1 X15 Y6 E1
; FEATURE: Brim
G1 X0 Y6 E1
; FEATURE: Support
G0 X18 Y0
G1 X20 Y0 E0.3
""")
                result = printability.analyze_gcode(p)
                self.assertTrue(result["ok"])
                islands = result["adhesion"]["first_layer_islands"]
                self.assertEqual(len(islands), 2)
                self.assertEqual(islands[0]["estimated_lines"], 2)
                self.assertEqual(islands[1]["estimated_lines"], 1)
                self.assertAlmostEqual(islands[1]["area_mm2"], 3.2, delta=0.2)
                codes = {f["code"] for f in result["flags"]}
                self.assertIn("narrow_first_layer_contact", codes)
                self.assertEqual("compare_arachne" in codes, mode == "classic")

    def test_independent_support_and_bridge_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "turn.gcode"
            p.write_text("""M83
; CHANGE_LAYER
; Z_HEIGHT: 0.2
; LAYER_HEIGHT: 0.2
; FEATURE: Outer wall
G0 X0 Y0
G1 X24 Y0 E1
; CHANGE_LAYER
; Z_HEIGHT: 0.3
; LAYER_HEIGHT: 0.1
; FEATURE: Support
G0 X0 Y6
G1 X24 Y6 E1
; CHANGE_LAYER
; Z_HEIGHT: 0.4
; LAYER_HEIGHT: 0.2
; FEATURE: Outer wall
G0 X0 Y0
G1 X24 Y0 E1
; FEATURE: Bridge
G1 X0 Y0 E1
G1 X0 Y0.4 E0.1
G1 X24 Y0.4 E1
""")
            result = printability.analyze_gcode(p)
            self.assertEqual(result["unsupported"]["unintended_mm"], 0)
            self.assertEqual(result["bridges"]["max_span_mm"], 24)

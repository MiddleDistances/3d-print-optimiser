import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from print_paths import extract, material
from path_fea import grid, run

SAMPLE = """; BambuStudio
; enable_support = 0
; filament_type = PLA
; filament_diameter = 1.75
; filament_settings_id = "Bambu PLA Basic @BBL P2S"
; sparse_infill_density = 25%
; total filament length [mm] : 0.54
; total layer number: 1
G90
M83
; CHANGE_LAYER
; Z_HEIGHT: 0.2
; LAYER_HEIGHT: 0.2
G1 X0 Y0 Z0.2
; FEATURE: Brim
G1 X5 E0.18
; FEATURE: Inner wall
G1 X15 E0.36
"""


class Paths(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.out = Path(d.name)
        self.file = self.out / "sample.gcode"
        self.file.write_text(SAMPLE)
        self.a, self.meta = extract(self.file, self.out)

    def test_deposition(self):
        self.assertEqual(self.a.shape, (1, 8))
        self.assertAlmostEqual(self.meta["part_mm3"], np.pi * 0.875**2 * 0.36)
        self.assertEqual(self.meta["feature_mm"]["Brim"], 0.18)

    def test_proxy(self):
        c = material(self.meta)
        self.assertFalse(c["physical_grade_verified"])
        self.assertIn("sparse_infill_density", c["process_differences"])

    def test_grade(self):
        with self.assertRaisesRegex(ValueError, "grade"):
            material(dict(self.meta, filament_settings_id="Generic PLA"))

    def test_invalid_card(self):
        card = self.out / "card.json"
        for prop, val in [(0, -1), (3, 2), (6, 0)]:
            c = material(self.meta)
            c["cases"]["nominal"][prop] = val
            card.write_text(json.dumps(c))
            with self.assertRaises(ValueError):
                material(self.meta, card)

    def test_unsupported(self):
        for k, v in [
            ("M83", "M82"),
            ("G1 X15", "G2 X15"),
            ("0.54", "6.0"),
            ("Inner wall", "Support"),
            ("Z0.2", "Z0.3"),
        ]:
            self.file.write_text(SAMPLE.replace(k, v))
            with self.assertRaises(ValueError):
                extract(self.file, self.out)

    def test_stale(self):
        with self.assertRaisesRegex(ValueError, "Slice changed"):
            run(
                self.file,
                dict(print_model=dict(gcode_sha256="wrong")),
                self.out / "run",
            )

    def test_frame(self):
        with self.assertRaisesRegex(ValueError, "Rigid"):
            grid(self.a, self.meta, 1, dict(origin=[0] * 3, rotation=-np.eye(3)))

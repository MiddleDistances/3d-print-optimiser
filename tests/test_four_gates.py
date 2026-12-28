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

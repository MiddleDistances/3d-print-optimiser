"""Unit tests for pure-stdlib STL mesh inspection and orientation ranking."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import orient


def _write_box_stl(path: Path, lx: float, ly: float, lz: float) -> Path:
    verts = [
        (0, 0, 0),
        (lx, 0, 0),
        (lx, ly, 0),
        (0, ly, 0),
        (0, 0, lz),
        (lx, 0, lz),
        (lx, ly, lz),
        (0, ly, lz),
    ]
    tris = [
        # Bottom (-Z)
        (0, 2, 1),
        (0, 3, 2),
        # Top (+Z)
        (4, 5, 6),
        (4, 6, 7),
        # Front (-Y)
        (0, 1, 5),
        (0, 5, 4),
        # Back (+Y)
        (3, 7, 6),
        (3, 6, 2),
        # Left (-X)
        (0, 4, 7),
        (0, 7, 3),
        # Right (+X)
        (1, 2, 6),
        (1, 6, 5),
    ]
    buf = bytearray(b"synthetic box".ljust(80, b" "))
    buf.extend(struct.pack("<I", len(tris)))
    for a, b, c in tris:
        v1, v2, v3 = verts[a], verts[b], verts[c]
        buf.extend(struct.pack("<12fH", 0, 0, 0, *v1, *v2, *v3, 0))
    path.write_bytes(bytes(buf))
    return path


def _write_t_bracket_stl(path: Path) -> Path:
    """Flat T-shape with a wide top flange (Z=15..20) and narrow stem (Z=0..15).

    Sitting as-is (+Z) has huge overhang under the top flange; flipped upside down
    (-Z) rests the wide flange flat on the build plate with zero overhang!
    """
    # Build two disjoint watertight boxes for a clean T-profile test
    # Stem: X in [10, 20], Y in [0, 10], Z in [0, 15]
    # Flange: X in [0, 30], Y in [0, 10], Z in [15, 20]
    def box_tris(x0, y0, z0, x1, y1, z1):
        v = [
            (x0, y0, z0),
            (x1, y0, z0),
            (x1, y1, z0),
            (x0, y1, z0),
            (x0, y0, z1),
            (x1, y0, z1),
            (x1, y1, z1),
            (x0, y1, z1),
        ]
        idx = [
            (0, 2, 1),
            (0, 3, 2),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (3, 7, 6),
            (3, 6, 2),
            (0, 4, 7),
            (0, 7, 3),
            (1, 2, 6),
            (1, 6, 5),
        ]
        return [(v[a], v[b], v[c]) for a, b, c in idx]

    tris = box_tris(10, 0, 0, 20, 10, 15) + box_tris(0, 0, 15, 30, 10, 20)
    buf = bytearray(b"t bracket".ljust(80, b" "))
    buf.extend(struct.pack("<I", len(tris)))
    for v1, v2, v3 in tris:
        buf.extend(struct.pack("<12fH", 0, 0, 0, *v1, *v2, *v3, 0))
    path.write_bytes(bytes(buf))
    return path


class OrientTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def test_box_health_and_load_axis_avoids_layer_tension(self):
        # Tall thin bar along Z: 10 x 10 x 60 mm.
        # With primary tensile load along Z, printing flat (+X/+Y) puts load in-plane!
        stl = _write_box_stl(self.root / "bar.stl", 10.0, 10.0, 60.0)
        rep = orient.analyze_stl(stl, load_axis="Z")
        self.assertTrue(rep["mesh"]["manifold"])
        self.assertAlmostEqual(rep["mesh"]["volume_mm3"], 6000.0, places=1)
        by_name = {o["orientation"]: o for o in rep["orientations"]}
        self.assertEqual(by_name["+Z"]["layer_tension_risk"], "high")
        self.assertEqual(by_name["+X"]["layer_tension_risk"], "low")
        self.assertIn(rep["recommended"], ("+X", "-X", "+Y", "-Y"))

    def test_t_bracket_prefers_zero_overhang_orientation(self):
        stl = _write_t_bracket_stl(self.root / "t.stl")
        rep = orient.analyze_stl(stl)
        by_name = {o["orientation"]: o for o in rep["orientations"]}
        # Standing upright (+Z) has 200+ mm^2 overhang under the flange;
        # lying on its side (+Y / -Y) or flipped (-Z) has zero overhang!
        self.assertGreater(by_name["+Z"]["overhang_area_mm2"], 150.0)
        self.assertEqual(by_name["+Y"]["overhang_area_mm2"], 0.0)
        self.assertIn(rep["recommended"], ("+Y", "-Y", "-Z"))

    def test_export_oriented_stl_is_manifold_and_seated(self):
        stl = _write_box_stl(self.root / "bar.stl", 10.0, 20.0, 50.0)
        out = self.root / "bar_flat.stl"
        exp = orient.export_oriented_stl(stl, out, "+X")
        self.assertTrue(out.is_file())
        self.assertEqual(exp["size_mm"], [50.0, 20.0, 10.0])
        rep = orient.analyze_stl(out)
        self.assertTrue(rep["mesh"]["manifold"])
        self.assertEqual(rep["mesh"]["size_mm"], [50.0, 20.0, 10.0])

    def test_overhang_threshold_uses_sin_from_vertical(self):
        import math

        def write_single_face(path: Path, alpha_deg: float) -> Path:
            dz = 10.0
            dx = dz * math.tan(math.radians(alpha_deg))
            # Outward normal has nz = -sin(alpha_deg) (alpha_deg from vertical)
            verts = [
                (0.0, 0.0, 20.0),
                (0.0, 10.0, 20.0),
                (dx, 0.0, 20.0 - dz),
                (0.0, 0.0, 0.0),
            ]
            buf = bytearray(b"sloped face".ljust(80, b" "))
            buf.extend(struct.pack("<I", 1))
            buf.extend(
                struct.pack("<12fH", 0, 0, 0, *verts[0], *verts[1], *verts[2], 0)
            )
            path.write_bytes(bytes(buf))
            return path

        gentle = write_single_face(self.root / "slope35.stl", 35.0)
        by30 = {
            o["orientation"]: o
            for o in orient.analyze_stl(gentle, overhang_deg=30.0)["orientations"]
        }
        by45 = {
            o["orientation"]: o
            for o in orient.analyze_stl(gentle, overhang_deg=45.0)["orientations"]
        }
        by60 = {
            o["orientation"]: o
            for o in orient.analyze_stl(gentle, overhang_deg=60.0)["orientations"]
        }
        self.assertGreater(by30["+Z"]["overhang_area_mm2"], 50.0)
        self.assertEqual(by30["+Z"]["steep_overhang_mm2"], 0.0)
        self.assertEqual(by45["+Z"]["overhang_area_mm2"], 0.0)
        self.assertEqual(by60["+Z"]["overhang_area_mm2"], 0.0)

        steep = write_single_face(self.root / "slope65.stl", 65.0)
        steep60 = {
            o["orientation"]: o
            for o in orient.analyze_stl(steep, overhang_deg=60.0)["orientations"]
        }
        self.assertGreater(steep60["+Z"]["overhang_area_mm2"], 50.0)
        self.assertEqual(
            steep60["+Z"]["steep_overhang_mm2"], steep60["+Z"]["overhang_area_mm2"]
        )

    def test_standoff_warning_detects_near_bed_boss(self):
        # 60 x 40 x 5 mm plate at Z=0.20..5.20 lifted by a tiny 4 x 4 x 0.20 mm corner boss
        def box_tris(x0, y0, z0, x1, y1, z1):
            v = [
                (x0, y0, z0),
                (x1, y0, z0),
                (x1, y1, z0),
                (x0, y1, z0),
                (x0, y0, z1),
                (x1, y0, z1),
                (x1, y1, z1),
                (x0, y1, z1),
            ]
            idx = [
                (0, 2, 1),
                (0, 3, 2),
                (4, 5, 6),
                (4, 6, 7),
                (0, 1, 5),
                (0, 5, 4),
                (3, 7, 6),
                (3, 6, 2),
                (0, 4, 7),
                (0, 7, 3),
                (1, 2, 6),
                (1, 6, 5),
            ]
            return [(v[a], v[b], v[c]) for a, b, c in idx]

        tris = box_tris(0, 0, 0.0, 4, 4, 0.20) + box_tris(0, 0, 0.20, 60, 40, 5.20)
        stl = self.root / "standoff_plate.stl"
        buf = bytearray(b"standoff plate".ljust(80, b" "))
        buf.extend(struct.pack("<I", len(tris)))
        for v1, v2, v3 in tris:
            buf.extend(struct.pack("<12fH", 0, 0, 0, *v1, *v2, *v3, 0))
        stl.write_bytes(bytes(buf))

        rep = orient.analyze_stl(stl)
        by_name = {o["orientation"]: o for o in rep["orientations"]}
        warn = by_name["+Z"]["standoff_warning"]
        self.assertIsNotNone(warn)
        self.assertAlmostEqual(warn["plane_z_mm"], 0.20, places=2)
        self.assertGreater(warn["hidden_area_mm2"], 2000.0)
        self.assertAlmostEqual(warn["current_bed_contact_mm2"], 16.0, places=1)
        self.assertGreater(warn["gain_factor"], 100.0)
        # Flipped flat (-Z) sits directly on the 60x40 top face with no standoff warning
        self.assertIsNone(by_name["-Z"]["standoff_warning"])


if __name__ == "__main__":
    unittest.main()

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/gates"))
from printability import _analyze_trapped_supports


class SharedCells(unittest.TestCase):
    def test_open_closed_and_unknown_width(self):
        cap = {"part_segs": [(0, 1, 2, 1)], "support_segs": []}
        for walls, width, trapped in [
            ([(0.1, 0, 0.1, 2)], 0.42, False),
            ([(0.1, 0, 0.1, 2)], None, True),
            ([(0.8, 0, 0.8, 2)], 0.42, True),
            (
                [(0.1, 0, 0.1, 2), (0.1, 2, 2, 2), (2, 2, 2, 0), (2, 0, 0.1, 0)],
                0.42,
                True,
            ),
        ]:
            layer = dict(
                part_segs=walls,
                support_segs=[(1, 0.8, 1, 1.1, "Support")],
                part_widths=[0.42] * len(walls),
                support_widths=[width],
            )
            result = _analyze_trapped_supports([cap, layer, cap], 1.5)
            self.assertEqual(bool(result["trapped_support_layers"]), trapped)
            self.assertEqual(bool(result["open_shared_cells"]), not trapped)

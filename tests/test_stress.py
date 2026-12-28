"""Independent checks on pad loads and surface extraction. No solver required."""

from pathlib import Path
import unittest, sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from static_twist import torque_forces
from stress_view import skin


class TwistTest(unittest.TestCase):
    def test_pure_torque(self):
        c = np.array(
            [[-35, 118, -15], [-36, 118, 89], [70, 118, -16], [69, 118, 90]], float
        )
        for t in (-0.1, 0.1, 1):
            f = torque_forces(c, [0, 3, 0], t)
            np.testing.assert_allclose(f.sum(0), np.zeros(3), atol=1e-12)
            np.testing.assert_allclose(
                np.cross(c, f).sum(0), [0, t * 1000, 0], atol=1e-10
            )
            angle = 0.003
            u = np.cross([0, angle, 0], c)
            self.assertAlmostEqual((f * u).sum() / (1000 * t), angle)

    def test_reject_incompatible_pads(self):
        for axis, torque in [
            ([0, 0, 0], 1),
            ([1, 0, 0], 0.1),
            ([0, 1, 0], 0),
            ([0, 1, 0], np.nan),
        ]:
            with self.assertRaises(ValueError):
                torque_forces([[0, 0, 0], [1, 0, 0]], axis, torque)
        with self.assertRaises(ValueError):
            torque_forces([[0, 0, 0], [1, 0, 2], [2, 0.1, 0]], [0, 1, 0], 1)

    def test_boundary_midpoints(self):
        nodes, f = skin(np.arange(10).reshape(1, 10))
        self.assertEqual((len(nodes), len(f)), (10, 16))
        nodes, f = skin(
            np.array(
                [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [0, 2, 1, 10, 6, 5, 4, 11, 12, 13]]
            )
        )
        self.assertEqual((len(nodes), len(f)), (14, 24))


if __name__ == "__main__":
    unittest.main()

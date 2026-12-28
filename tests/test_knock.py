from pathlib import Path
import unittest, sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import knock


class KnockTests(unittest.TestCase):
    def test_perpendicular(self):
        r = knock.analyse(
            dict(
                origin_mm=[5, 0, 0],
                contacts_mm={"far": [305, 0, 0], "near": [5, 100, 0]},
                forces_N={"x": [10, 0, 0]},
            )
        )
        self.assertEqual(r["longest_radius"]["contact"], "far")
        self.assertEqual(r["knocks"]["x"][0]["contact"], "near")
        self.assertEqual(r["knocks"]["x"][0]["vector_Nm"], [0, 0, -1])

    def test_inertia(self):
        r = knock.analyse(
            dict(
                origin_mm=[0] * 3,
                bodies=[dict(kg=1, com_mm=[0, 20, 0]), dict(kg=3, com_mm=[0, 60, 0])],
                base_acceleration_g={"up": [1, 0, 0]},
            )
        )
        self.assertAlmostEqual(
            r["static_inertia"]["up"]["vector_Nm"][2], 4 * 9.80665 * 0.05
        )

    def test_pulse(self):
        w = np.array([160.0, np.pi / 0.01, 2000.0])
        t = np.array([-0.001, 0.0, 0.0015, 0.009, 0.015])
        q = lambda u: knock.half_sine(u, w, 0.01, 0.03)
        np.testing.assert_allclose(q(t)[:2], 0, atol=1e-12)
        np.testing.assert_allclose(
            (q(t + 1e-7) - q(t - 1e-7))[2:] / 2e-7,
            knock.half_sine(t, w, 0.01, 0.03, True)[2:],
            rtol=1e-6,
        )
        with self.assertRaises(ValueError):
            knock.half_sine(t, w, -0.01, 0.05)

    def test_no_unmeasured_mass(self):
        with self.assertRaises(ValueError):
            knock.analyse(dict(origin_mm=[0] * 3, base_acceleration_g={"x": [1, 0, 0]}))
        with self.assertRaises(ValueError):
            knock.moment([0] * 3, [1] * 3, [0] * 3)

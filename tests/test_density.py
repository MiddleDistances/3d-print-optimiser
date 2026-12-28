from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np


sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from contest import density


class Context:
    def __init__(self, points, remaining=4, physics=None):
        self.points = np.asarray(points, dtype=float)
        self.sites = np.asarray(
            [[0.05, 0.45], [0.35, 0.30], [0.62, 0.70], [0.95, 0.48]], dtype=float
        )
        self.rng = np.random.default_rng(17)
        self.remaining = remaining
        self.physics = physics or {
            "fixed_indices": [0],
            "protected_indices": [0],
            "loads": [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0], [0.0, -1.0]],
            "filter_radius": 0.5,
        }
        self.history = {0: {"score": 10.0, "feasible": True, "objectives": [10.0]}}
        self.calls = []

    def available(self):
        return range(1, len(self.points))

    def evaluate(self, candidate):
        self.calls.append(candidate)
        score = 10.0 + float(self.points[candidate].sum())
        return {"score": score, "feasible": True, "objectives": [score]}


def points():
    return [
        [0.0, 0.0, 0.0, 0.0],
        [0.0, 0.1, 0.0, 0.0],
        [0.0, 0.0, 0.1, 0.1],
        [0.0, 0.2, 0.1, 0.2],
        [0.0, 0.3, 0.4, 0.2],
        [0.0, 0.5, 0.2, 0.5],
        [0.0, 0.7, 0.6, 0.7],
        [0.0, 0.8, 0.2, 0.4],
    ]


class DensityTests(unittest.TestCase):
    def test_simp_consumes_exact_budget_without_repeats(self):
        ctx = Context(points(), remaining=4)
        result = density.simp(ctx)
        self.assertEqual(result["solver"], "simp")
        self.assertEqual(result["budget"], 4)
        self.assertEqual(result["ids"], ctx.calls)
        self.assertEqual(len(ctx.calls), 4)
        self.assertEqual(len(set(ctx.calls)), 4)
        self.assertEqual(len(result["proposals"]), 4)

    def test_simp_respects_protected_design_coordinate(self):
        ctx = Context(points(), remaining=5)
        result = density.simp(ctx)
        for proposal in result["proposals"]:
            self.assertEqual(proposal["removal"][0], 0.0)
            self.assertEqual(proposal["density"][0], 1.0)

    def test_simp_uses_explicit_load_case_and_edges(self):
        explicit_points = [[row[0], 0.0, row[2], row[3]] for row in points()]
        ctx = Context(
            explicit_points,
            remaining=2,
            physics={
                "fixed_indices": [0, 1],
                "protected_indices": [0],
                "loads": [[0.0, 0.0], [0.0, 0.0], [1.0, 0.0], [0.0, -1.0]],
                "edges": [[0, 1], [1, 2], [2, 3], [0, 2], [1, 3]],
                "simp_penalty": 3,
                "rho_min": 0.05,
                "target_volume_fraction": 0.65,
            },
        )
        result = density.simp(ctx)
        self.assertEqual(len(result["ids"]), 2)
        self.assertTrue(np.isfinite(result["baseline_proxy_compliance"]))

    def test_simp_can_add_protected_fixture_sites_without_design_columns(self):
        ctx = Context(
            points(),
            remaining=2,
            physics={
                "fixture_sites": [[0.0, 0.0], [1.0, 0.0]],
                "loads": [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0], [0.0, -1.0]],
                "protected_indices": [0],
            },
        )
        result = density.simp(ctx)
        self.assertEqual(result["calls"], 2)
        self.assertTrue(all(len(x["density"]) == 6 for x in result["proposals"]))

    def test_simp_rejects_bad_normalized_points(self):
        ctx = Context([[0.0, 0.0, 0.0, 0.0], [1.2, 0.0, 0.0, 0.0]])
        with self.assertRaisesRegex(ValueError, "normalized"):
            density.simp(ctx)

    def test_simp_requires_enough_fresh_candidates(self):
        ctx = Context(points()[:3], remaining=3)
        with self.assertRaisesRegex(ValueError, "fresh candidates"):
            density.simp(ctx)


if __name__ == "__main__":
    unittest.main()

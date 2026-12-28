"""Protocol and budget tests for the competing print-design solvers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from contest.challengers import bayes, cmaes, map_elites  # noqa: E402


class Context:
    def __init__(self, budget=12, size=80):
        self.points = np.linspace(0, 1, size * 4).reshape(size, 4)
        self.sites = np.asarray([[0, 0], [1, 0], [0, 1], [1, 1]], dtype=float)
        self.rng = np.random.default_rng(42)
        self.remaining = budget
        baseline_score = float(np.sum((self.points[0] - 0.73) ** 2))
        self.history = {
            0: {
                "score": baseline_score,
                "objectives": [baseline_score, float(np.mean(self.points[0]))],
                "feasible": True,
            }
        }
        self.calls = []

    def available(self):
        return [i for i in range(len(self.points)) if i not in self.history]

    def evaluate(self, candidate):
        self.calls.append(candidate)
        x = self.points[candidate]
        score = float(np.sum((x - 0.73) ** 2))
        feasible = bool(np.max(x) < 0.98)
        record = {
            "score": score,
            "objectives": [score, float(np.mean(x))],
            "feasible": feasible,
        }
        self.history[candidate] = record
        return record


class Challengers(unittest.TestCase):
    def test_each_solver_uses_exact_budget_without_duplicates(self):
        for solver in (cmaes, map_elites, bayes):
            with self.subTest(solver=solver.__name__):
                ctx = Context()
                selected = solver(ctx)
                self.assertEqual(len(selected), ctx.remaining)
                self.assertEqual(selected, ctx.calls)
                self.assertEqual(len(set(selected)), ctx.remaining)
                self.assertTrue(all(i != 0 for i in selected))

    def test_each_solver_improves_over_synthetic_control(self):
        for solver in (cmaes, map_elites, bayes):
            with self.subTest(solver=solver.__name__):
                ctx = Context(budget=16)
                selected = solver(ctx)
                scores = [
                    ctx.history[i]["score"]
                    for i in selected
                    if ctx.history[i]["feasible"]
                ]
                self.assertTrue(scores)
                self.assertLess(min(scores), ctx.history[0]["score"])

    def test_zero_budget_is_a_noop(self):
        for solver in (cmaes, map_elites, bayes):
            ctx = Context(budget=0)
            self.assertEqual(solver(ctx), [])
            self.assertEqual(ctx.calls, [])

    def test_budget_must_fit_pool(self):
        for solver in (cmaes, map_elites, bayes):
            ctx = Context(budget=80, size=8)
            before = list(ctx.calls)
            with self.assertRaisesRegex(ValueError, "available"):
                solver(ctx)
            self.assertEqual(ctx.calls, before)

    def test_history_is_seeded_and_sites_are_required(self):
        ctx = Context()
        del ctx.sites
        with self.assertRaises(ValueError):
            bayes(ctx)


if __name__ == "__main__":
    unittest.main()

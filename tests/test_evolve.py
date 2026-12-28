"""Contract and repeatability tests for the competing evolutionary solvers."""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
from pathlib import Path
import sys

import numpy as np
import pytest


MODULE_PATH = Path(__file__).parents[1] / "scripts" / "contest" / "evolve.py"
SPEC = importlib.util.spec_from_file_location("contest_evolve_under_test", MODULE_PATH)
assert SPEC and SPEC.loader
evolve = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = evolve
SPEC.loader.exec_module(evolve)


@dataclass
class Context:
    seed: int
    remaining: int = 12
    points: np.ndarray = field(init=False)
    sites: np.ndarray = field(init=False)
    history: dict = field(init=False)
    tried: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        # A deliberately nontrivial, normalized synthetic recipe bank.  Each
        # row is a candidate geometry/process vector and each column is a
        # spatial design variable sampled at a site.
        self.points = np.asarray(
            [
                [
                    i / 119,
                    ((i * 17) % 120) / 119,
                    ((i * 31) % 120) / 119,
                    ((i * 7) % 120) / 119,
                    ((i * 43) % 120) / 119,
                ]
                for i in range(120)
            ],
            dtype=float,
        )
        self.sites = np.asarray(
            [[0.05, 0.10], [0.35, 0.12], [0.65, 0.14], [0.90, 0.20], [0.50, 0.82]],
            dtype=float,
        )
        self.history = {0: {"score": 1.0, "objectives": [1.0, 1.0], "feasible": True}}
        self.rng = np.random.default_rng(self.seed)

    def available(self) -> np.ndarray:
        return np.asarray(
            [i for i in range(1, len(self.points)) if i not in self.tried]
        )

    def evaluate(self, candidate: int) -> dict:
        assert candidate not in self.tried
        self.tried.append(candidate)
        point = self.points[candidate]
        # Lower mass and lower displacement are competing objectives.  A small
        # infeasible band exercises feasibility handling without changing the
        # fixed evaluation budget.
        mass = float(point.sum())
        motion = float(np.sum((point - 0.42) ** 2))
        return {
            "score": mass + motion,
            "objectives": [mass, motion],
            "feasible": bool(point[0] > 0.04),
            "candidate": candidate,
        }


@pytest.mark.parametrize("solver", [evolve.neat, evolve.nsga2])
@pytest.mark.parametrize("seed", range(30))
def test_solver_consumes_exact_budget_without_duplicate_candidates(solver, seed):
    ctx = Context(seed)
    result = solver(ctx)
    assert result["calls"] == ctx.remaining
    assert len(ctx.tried) == ctx.remaining
    assert len(set(ctx.tried)) == ctx.remaining
    assert len(result["evaluations"]) == ctx.remaining
    assert all(item["id"] in ctx.history for item in result["evaluations"])


def test_neat_evolves_after_initial_population_and_reports_species():
    ctx = Context(4)
    result = evolve.neat(ctx)
    assert result["generations"] >= 2
    assert result["species_last"] >= 1
    assert result["algorithm"] == "neat"


def test_nsga2_evolves_after_initial_population_and_returns_frontier():
    ctx = Context(9)
    result = evolve.nsga2(ctx)
    assert result["generations"] >= 2
    assert result["population_size"] >= 2
    assert result["algorithm"] == "nsga2"
    assert result["frontier"]
    assert all(i in ctx.tried for i in result["frontier"])


@pytest.mark.parametrize("solver", [evolve.neat, evolve.nsga2])
def test_zero_budget_makes_no_evaluator_call(solver):
    ctx = Context(2, remaining=0)
    result = solver(ctx)
    assert result["calls"] == 0
    assert ctx.tried == []
    assert result["evaluations"] == []


def test_context_rejects_non_normalized_design_points():
    ctx = Context(2)
    ctx.points[1, 0] = 1.1
    with pytest.raises(ValueError, match="normalized"):
        evolve.neat(ctx)

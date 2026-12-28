"""Charge each query, including the reference, even on a shared cache hit."""

import copy
import time
import numpy as np
from iterate import gates, number, validate


def check(plan, budget):
    keys = {
        "points",
        "sites",
        "physics",
        "structural",
        "airflow",
        "limits",
        "checks",
        "match",
    }
    if set(plan) - {"objective"} != keys or not isinstance(plan["physics"], dict):
        raise ValueError("Expected plan fields " + str(sorted(keys)))
    if plan.get("objective", "balanced") not in ("balanced", "lightest", "fastest"):
        raise ValueError("Unknown objective")
    points, sites = [np.asarray(plan[k], float) for k in ("points", "sites")]
    if (
        points.ndim != 2
        or not points.shape[1]
        or sites.shape != (points.shape[1], 2)
        or not np.isfinite(sites).all()
        or sites.min() < 0
        or sites.max() > 1
        or not np.isfinite(points).all()
        or points.min() < 0
        or points.max() > 1
        or points[0].any()
        or not 2 <= budget <= len(points) <= 50000
        or len(np.unique(points, axis=0)) != len(points)
    ):
        raise ValueError(
            "Expected unique removal vectors in [0,1], zero first, paired sites and valid budget"
        )
    p = {k: plan[k] for k in keys - {"points", "sites", "physics"}}
    if not p["match"]:
        raise ValueError("Require a comparison group in match")
    validate(
        dict(
            p,
            axes={"id": list(range(len(points)))},
            baseline={"id": 0},
            budget=budget,
            batch=1,
            patience=1,
            timeout_s=60,
        ),
        plan["airflow"],
    )
    return points, sites


def classify(plan, metrics, base):
    reasons = gates(plan, metrics, base)
    if not reasons:
        obj = [metrics[k] / base[k] for k in ("grams", "minutes")]
        if not all(number(x) and x > 0 for x in obj):
            raise ValueError("Invalid cost ratio")
        return dict(
            feasible=True,
            objectives=obj,
            score={"balanced": sum(obj) / 2, "lightest": obj[0], "fastest": obj[1]}[
                plan.get("objective", "balanced")
            ],
            reasons=[],
        )
    return dict(feasible=False, objectives=[1e12, 1e12], score=1e12, reasons=reasons)


class Context:
    def __init__(self, plan, lookup, seed, budget):
        self.points, self.sites = check(plan, budget)
        self.physics = copy.deepcopy(plan["physics"])
        self.rng = np.random.default_rng(seed)
        self.history = {}
        self.trace = []
        self._plan = plan
        self._budget = budget
        self._lookup = lookup
        self._start = time.process_time()
        self._excluded = 0.0
        self.evaluate(0)

    @property
    def remaining(self):
        return self._budget - len(self.history)

    def available(self):
        return np.flatnonzero([i not in self.history for i in range(len(self.points))])

    def evaluate(self, i):
        if (
            isinstance(i, bool)
            or not isinstance(i, (int, np.integer))
            or not 0 <= i < len(self.points)
            or i in self.history
            or not self.remaining
        ):
            raise ValueError("Repeated, invalid or over-budget trial")
        i = int(i)
        before = time.process_time()
        metrics = self._lookup(i)
        self._excluded += time.process_time() - before
        if i == 0:
            self._base = metrics
        record = classify(self._plan, metrics, self._base)
        if not i and not record["feasible"]:
            raise ValueError("Control failed: " + str(record["reasons"]))
        self.history[i] = record
        self.trace.append(dict(id=i, planner_cpu_s=self.cpu(), **record))
        return record

    def cpu(self):
        return time.process_time() - self._start - self._excluded


def best(trace):
    return min(
        (item for item in trace if item["feasible"]),
        key=lambda item: (item["score"], item["id"]),
    )


def run(plan, lookup, solver, seed, budget):
    ctx = Context(plan, lookup, seed, budget)
    solver(ctx)
    if ctx.remaining or len(ctx.trace) != budget:
        raise RuntimeError("Solver did not consume the agreed evaluation budget")
    ctx.trace[-1]["planner_cpu_s"] = ctx.cpu()
    return dict(seed=seed, trace=ctx.trace, best=best(ctx.trace)["id"])

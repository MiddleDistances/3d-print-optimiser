"""Bounded competing optimisers for an expensive print-design evaluator.

Each public function consumes exactly ``ctx.remaining`` calls to
``ctx.evaluate(candidate_id)``.  The finite candidate pool is intentional.  A
candidate ID refers to one already-generated, protected and manufacturable
design in ``ctx.points``.  The search algorithm may choose the order in which
those designs are evaluated, but it never invents an unchecked CAD shape.

The context protocol is deliberately small::

    points: (N, D) float array, normalised candidate parameters in [0, 1]
    sites: (D, 2) float array, spatial locations for design parameters
    rng: numpy.random.Generator
    remaining: positive integer evaluation budget
    history: dict[int, record], normally containing the baseline at ID 0
    available() -> iterable[int]
    evaluate(candidate_id) -> {"score": float, "objectives": [...],
                               "feasible": bool}

``score`` is minimised.  Infeasible records are retained for learning and are
assigned an infinite ranking score.  The functions return the IDs evaluated in
this invocation, in call order.  They are intentionally independent of CAD,
the slicer and the structural solver so that a benchmark can give every
strategy the same control, evaluator and compute budget.

The CMA-ES implementation is bounded rank-mu CMA-ES over the discrete pool.
MAP-Elites uses material coverage and removal-centroid descriptors to
keep diverse feasible elites.  The Bayesian search uses a squared-exponential
Gaussian process and expected improvement for a minimisation objective.
These are search heuristics, not proofs of a global optimum.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np


_EPS = 1e-12


@dataclass
class _State:
    ctx: Any
    points: np.ndarray
    sites: np.ndarray
    budget: int
    used: set[int]
    calls: list[int]
    records: dict[int, dict[str, Any]]


def _state(ctx: Any) -> _State:
    """Validate the shared context without evaluating a candidate."""

    try:
        points = np.asarray(ctx.points, dtype=float)
        sites = np.asarray(ctx.sites, dtype=float)
        budget = int(ctx.remaining)
        history = dict(ctx.history)
        rng = ctx.rng
        available = ctx.available
        evaluate = ctx.evaluate
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("contest context is missing its required protocol") from exc
    if points.ndim != 2 or not len(points) or not np.isfinite(points).all():
        raise ValueError("ctx.points must be a finite two-dimensional array")
    if ((points < -1e-9) | (points > 1 + 1e-9)).any():
        raise ValueError("ctx.points must be normalised to [0, 1]")
    if sites.ndim != 2 or sites.shape != (points.shape[1], 2):
        raise ValueError("ctx.sites must have shape (points.shape[1], 2)")
    if not np.isfinite(sites).all():
        raise ValueError("ctx.sites must be finite")
    if budget < 0:
        raise ValueError("ctx.remaining must be non-negative")
    if not isinstance(history, dict):
        raise ValueError("ctx.history must be a mapping")
    if not callable(available) or not callable(evaluate):
        raise ValueError("ctx.available and ctx.evaluate must be callable")
    if not isinstance(rng, np.random.Generator):
        raise ValueError("ctx.rng must be numpy.random.Generator")
    used: set[int] = set()
    for key in history:
        i = _candidate_id(key, len(points))
        used.add(i)
    return _State(ctx, points, sites, budget, used, [], history)


def _candidate_id(value: Any, n: int) -> int:
    if isinstance(value, bool):
        raise ValueError("candidate IDs must be integers")
    try:
        i = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("candidate IDs must be integers") from exc
    if i != value or i < 0 or i >= n:
        raise ValueError(f"candidate ID {value!r} is outside the point pool")
    return i


def _pool(state: _State) -> list[int]:
    """Return currently available, valid and previously unseen IDs."""

    try:
        raw = list(state.ctx.available())
    except Exception as exc:  # pragma: no cover - adapter exception detail
        raise ValueError("ctx.available() failed") from exc
    result: list[int] = []
    seen: set[int] = set()
    for value in raw:
        i = _candidate_id(value, len(state.points))
        if i not in state.used and i not in seen:
            result.append(i)
            seen.add(i)
    return result


def _record(state: _State, candidate: int) -> dict[str, Any]:
    if candidate in state.used:
        raise RuntimeError(f"candidate {candidate} was selected twice")
    if candidate not in _pool(state):
        raise RuntimeError(f"candidate {candidate} is no longer available")
    try:
        record = state.ctx.evaluate(candidate)
    except Exception:
        # Do not turn an adapter exception into a successful optimisation.  A
        # partial run remains inspectable by the caller, but the failure is
        # raised so the benchmark cannot silently compare incomplete runs.
        raise
    if not isinstance(record, dict) or type(record.get("feasible")) is not bool:
        raise ValueError("ctx.evaluate must return a record with bool feasible")
    score = record.get("score")
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        raise ValueError("evaluation record requires a numeric score")
    if not math.isfinite(float(score)) and record["feasible"]:
        raise ValueError("feasible records require a finite score")
    state.used.add(candidate)
    state.calls.append(candidate)
    state.records[candidate] = record
    return record


def _score(record: dict[str, Any]) -> float:
    """Map failed or invalid designs to a deterministic worst score."""

    if not record.get("feasible", False):
        return math.inf
    value = record.get("score", math.inf)
    try:
        value = float(value)
    except (TypeError, ValueError):
        return math.inf
    return value if math.isfinite(value) else math.inf


def _known(state: _State) -> tuple[np.ndarray, np.ndarray]:
    ids: list[int] = []
    values: list[float] = []
    for key, record in state.records.items():
        try:
            i = _candidate_id(key, len(state.points))
        except ValueError:
            continue
        if math.isfinite(_score(record)):
            ids.append(i)
            values.append(_score(record))
    if not ids:
        return np.empty((0, state.points.shape[1])), np.empty(0)
    return state.points[np.asarray(ids, dtype=int)], np.asarray(values, dtype=float)


def _take_nearest(state: _State, target: np.ndarray, pool: Iterable[int]) -> int:
    candidates = list(pool)
    if not candidates:
        raise RuntimeError("contest budget exceeds available candidates")
    target = np.clip(np.asarray(target, dtype=float), 0.0, 1.0)
    x = state.points[np.asarray(candidates, dtype=int)]
    distance = np.sum((x - target[None, :]) ** 2, axis=1)
    # Stable tie-breaking makes seeded benchmarks reproducible.
    return candidates[int(np.argmin(distance))]


def _finish(state: _State) -> list[int]:
    if len(state.calls) != state.budget:
        raise RuntimeError(
            f"search used {len(state.calls)} calls, expected {state.budget}"
        )
    return list(state.calls)


def cmaes(ctx: Any) -> list[int]:
    """Run bounded rank-mu CMA-ES against the finite design pool.

    A generation is sampled from the current covariance, mapped to distinct
    available CAD candidates, evaluated, then used to update the mean,
    covariance and step size.  If the discrete pool collapses the mapping to a
    boundary, the remaining IDs are still evaluated exactly once.
    """

    state = _state(ctx)
    if not state.budget:
        return []
    if len(_pool(state)) < state.budget:
        raise ValueError("contest budget exceeds available candidates")
    dimension = state.points.shape[1]
    baseline = state.points[0]
    mean = baseline.copy()
    known_x, known_y = _known(state)
    if len(known_x):
        mean = known_x[int(np.argmin(known_y))].copy()
    covariance = np.eye(dimension, dtype=float)
    path = np.zeros(dimension, dtype=float)
    sigma = 0.20
    population = max(2, min(state.budget, 4 + int(3 * math.log(dimension + 1))))
    elite_count = max(1, population // 2)
    weights = np.log(elite_count + 0.5) - np.log(np.arange(1, elite_count + 1))
    weights = weights / weights.sum()
    rng = state.ctx.rng

    while len(state.calls) < state.budget:
        pool = _pool(state)
        count = min(population, state.budget - len(state.calls), len(pool))
        try:
            vals, vecs = np.linalg.eigh(covariance)
            vals = np.maximum(vals, 1e-8)
            transform = vecs @ np.diag(np.sqrt(vals)) @ vecs.T
        except np.linalg.LinAlgError:  # defensive recovery from roundoff
            covariance = np.eye(dimension)
            transform = covariance
        generation: list[int] = []
        for _ in range(count):
            mutation = transform @ rng.normal(size=dimension)
            target = np.clip(mean + sigma * mutation, 0.0, 1.0)
            candidate = _take_nearest(state, target, set(pool) - set(generation))
            generation.append(candidate)
        records = [_record(state, i) for i in generation]
        ranked = sorted(
            range(len(generation)), key=lambda j: (_score(records[j]), generation[j])
        )
        feasible = [j for j in ranked if math.isfinite(_score(records[j]))]
        if feasible:
            top = feasible[: min(elite_count, len(feasible))]
            actual_weights = weights[: len(top)]
            actual_weights = actual_weights / actual_weights.sum()
            old = mean.copy()
            selected = state.points[np.asarray([generation[j] for j in top])]
            mean = np.average(selected, axis=0, weights=actual_weights)
            step = (mean - old) / max(sigma, 1e-8)
            path = 0.82 * path + math.sqrt(1 - 0.82**2) * step
            rank_mu = np.zeros_like(covariance)
            for w, point in zip(actual_weights, selected):
                delta = (point - old) / max(sigma, 1e-8)
                rank_mu += w * np.outer(delta, delta)
            covariance = (
                0.78 * covariance + 0.16 * np.outer(path, path) + 0.06 * rank_mu
            )
            covariance = (covariance + covariance.T) / 2
            sigma *= math.exp(0.18 * (np.linalg.norm(path) / math.sqrt(dimension) - 1))
            sigma = float(np.clip(sigma, 0.025, 0.65))
        else:
            sigma = min(0.65, sigma * 1.25)
    return _finish(state)


def _descriptor(state: _State, candidate: int) -> tuple[float, float]:
    """Return coverage and spatial centroid descriptors for MAP-Elites."""

    vector = np.clip(state.points[candidate], 0.0, 1.0)
    location = np.asarray(state.sites, dtype=float)
    weights = vector + 1e-6
    centroid = np.average(location, axis=0, weights=weights)
    low, high = np.nanmin(location, axis=0), np.nanmax(location, axis=0)
    span = np.where(high > low, high - low, 1.0)
    centroid = (centroid - low) / span
    # Coverage is the mean of the removal coordinates.  A centroid bin retains
    # spatially distinct lightweight solutions, which matters for deck windows
    # and rib placement where mass alone hides load-path differences.
    return float(np.mean(vector)), float(np.clip(centroid[1], 0.0, 1.0))


def map_elites(ctx: Any) -> list[int]:
    """Run a bounded MAP-Elites search over material and spatial descriptors."""

    state = _state(ctx)
    if not state.budget:
        return []
    if len(_pool(state)) < state.budget:
        raise ValueError("contest budget exceeds available candidates")
    rng = state.ctx.rng
    bins = 6
    elites: dict[tuple[int, int], tuple[int, float]] = {}

    # Seed the archive with any pre-existing history.  The baseline remains a
    # valid elite even when it is the only record available.
    for key, record in state.records.items():
        if key in state.used and math.isfinite(_score(record)):
            cell = tuple(
                min(bins - 1, max(0, int(v * bins)))
                for v in _descriptor(state, int(key))
            )
            if cell not in elites or _score(record) < elites[cell][1]:
                elites[cell] = (int(key), _score(record))

    while len(state.calls) < state.budget:
        pool = _pool(state)
        if not pool:
            raise RuntimeError("contest budget exceeds available candidates")
        if not elites or len(state.calls) < min(4, state.budget):
            # Farthest-point seeding gives the archive spatial diversity before
            # mutations begin, while retaining reproducibility under rng.
            if state.used:
                existing = state.points[np.asarray(sorted(state.used), dtype=int)]
                distances = np.min(
                    np.sum(
                        (
                            state.points[np.asarray(pool)][:, None, :]
                            - existing[None, :, :]
                        )
                        ** 2,
                        axis=2,
                    ),
                    axis=1,
                )
                best = np.flatnonzero(distances == distances.max())
                candidate = pool[int(rng.choice(best))]
            else:
                candidate = int(rng.choice(pool))
        else:
            elite_ids = np.asarray([x[0] for x in elites.values()], dtype=int)
            parent = int(rng.choice(elite_ids))
            child = state.points[parent].copy()
            # Mutate a contiguous block where possible. This gives CPPN-like
            # local removal patterns without claiming a neural phenotype.
            width = max(1, int(round(len(child) ** 0.5)))
            start = int(rng.integers(0, len(child)))
            count = int(rng.integers(1, min(width, len(child)) + 1))
            indices = (start + np.arange(count)) % len(child)
            child[indices] += rng.normal(0.0, 0.14, size=count)
            if len(elite_ids) > 1 and rng.random() < 0.25:
                other = int(rng.choice(elite_ids))
                mask = rng.random(len(child)) < 0.5
                child[mask] = state.points[other][mask]
            candidate = _take_nearest(state, np.clip(child, 0, 1), pool)
        record = _record(state, candidate)
        if math.isfinite(_score(record)):
            cell = tuple(
                min(bins - 1, max(0, int(v * bins)))
                for v in _descriptor(state, candidate)
            )
            if cell not in elites or _score(record) < elites[cell][1]:
                elites[cell] = (candidate, _score(record))
    return _finish(state)


def _normal_cdf(value: np.ndarray) -> np.ndarray:
    return 0.5 * (1 + np.vectorize(math.erf)(value / math.sqrt(2)))


def _normal_pdf(value: np.ndarray) -> np.ndarray:
    return np.exp(-0.5 * value**2) / math.sqrt(2 * math.pi)


def _gp_predict(
    x_train: np.ndarray, y_train: np.ndarray, x_query: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    if not len(x_train):
        return np.zeros(len(x_query)), np.ones(len(x_query))
    distances = x_train[:, None, :] - x_train[None, :, :]
    scale = max(0.08, float(np.median(np.sqrt(np.sum(distances**2, axis=2)))))
    scale = max(scale, 0.15 / math.sqrt(x_train.shape[1]))

    def kernel(a, b):
        return np.exp(
            -0.5 * np.sum((a[:, None, :] - b[None, :, :]) ** 2, axis=2) / scale**2
        )

    train_kernel = kernel(x_train, x_train) + np.eye(len(x_train)) * 1e-6
    try:
        alpha = np.linalg.solve(train_kernel, y_train)
        cross = kernel(x_query, x_train)
        mean = cross @ alpha
        variance = 1 - np.sum(cross * np.linalg.solve(train_kernel, cross.T).T, axis=1)
    except np.linalg.LinAlgError:
        mean = np.full(len(x_query), float(np.mean(y_train)))
        variance = np.ones(len(x_query))
    return mean, np.sqrt(np.maximum(variance, 1e-12))


def bayes(ctx: Any) -> list[int]:
    """Run Gaussian-process expected improvement on the finite candidate pool."""

    state = _state(ctx)
    if not state.budget:
        return []
    if len(_pool(state)) < state.budget:
        raise ValueError("contest budget exceeds available candidates")
    rng = state.ctx.rng
    while len(state.calls) < state.budget:
        pool = _pool(state)
        if not pool:
            raise RuntimeError("contest budget exceeds available candidates")
        x_train, y_train = _known(state)
        x_query = state.points[np.asarray(pool, dtype=int)]
        if len(x_train) < 2 or not np.isfinite(y_train).all():
            if len(x_train):
                distances = np.min(
                    np.sum((x_query[:, None, :] - x_train[None, :, :]) ** 2, axis=2),
                    axis=1,
                )
                far = np.flatnonzero(distances == distances.max())
                candidate = pool[int(rng.choice(far))]
            else:
                candidate = int(rng.choice(pool))
        else:
            mean, std = _gp_predict(x_train, y_train, x_query)
            best = float(np.min(y_train))
            improvement = best - mean
            z = improvement / np.maximum(std, 1e-10)
            expected = improvement * _normal_cdf(z) + std * _normal_pdf(z)
            # A small distance bonus avoids repeatedly selecting an essentially
            # identical point when EI is numerically flat on a coarse grid.
            expected += 1e-9 * np.min(
                np.sum((x_query[:, None, :] - x_train[None, :, :]) ** 2, axis=2), axis=1
            )
            candidate = pool[int(np.argmax(expected))]
        _record(state, candidate)
    return _finish(state)


__all__ = ["bayes", "cmaes", "map_elites"]

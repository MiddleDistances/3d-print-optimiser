"""Bounded evolutionary search for manufacturing-aware design contests.

The module deliberately contains no slicer or CAD code.  A project adapter owns
the expensive evaluation and exposes a small context object with ``points``
(candidate design vectors), ``sites`` (the spatial locations of the design
variables), ``evaluate`` and ``available`` callbacks.  Both solvers consume
exactly ``ctx.remaining`` evaluations, making their results comparable when
they receive the same control, candidate library and evaluation
budget.

``neat`` is a CPPN-NEAT search.  A network maps each two-dimensional site to a
material/recipe value, and the resulting vector is snapped to the nearest
unevaluated candidate.  The network has innovation-numbered genes,
speciation, crossover and structural mutations.

``nsga2`` is a discrete NSGA-II search.  It performs nondominated sorting and
crowding selection, then crosses and mutates normalized design vectors before
snapping each child to a fresh candidate.  Scores and objectives are minimized.

These are bounded search methods.  They do not establish a global optimum and
the spatial network output is a proposal generator, not a replacement for the
project's geometry, slice, four-gate or structural checks.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Iterable, Sequence

import numpy as np


_ACTIVATIONS = ("tanh", "sigmoid", "sin", "gaussian", "identity")


class SearchResult(list):
    """Call-order candidate IDs with inspectable solver metadata.

    The contest engine treats a solver result as a list, matching the local and
    other challenger APIs.  String indexing is provided for diagnostics and
    tests without changing that list contract.
    """

    def __init__(self, ids: Iterable[int], metadata: dict[str, Any]) -> None:
        super().__init__(ids)
        self.metadata = dict(metadata)

    def __getitem__(self, key: int | slice | str):
        if isinstance(key, str):
            return self.metadata[key]
        return super().__getitem__(key)

    def get(self, key: str, default: Any = None) -> Any:
        return self.metadata.get(key, default)


def _activation(name: str, value: np.ndarray) -> np.ndarray:
    value = np.asarray(value, dtype=float)
    if name == "tanh":
        return np.tanh(np.clip(value, -30.0, 30.0))
    if name == "sigmoid":
        return 1.0 / (1.0 + np.exp(-np.clip(value, -30.0, 30.0)))
    if name == "sin":
        return np.sin(value)
    if name == "gaussian":
        return np.exp(-np.minimum(value * value, 60.0))
    if name == "identity":
        return value
    raise ValueError(f"Unknown activation {name!r}")


def _ctx(
    ctx: Any,
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.random.Generator,
    int,
    dict[int, dict[str, Any]],
]:
    """Validate and snapshot the shared solver context."""

    points = np.asarray(ctx.points, dtype=float)
    sites = np.asarray(ctx.sites, dtype=float)
    if points.ndim != 2 or points.shape[0] < 2 or points.shape[1] < 1:
        raise ValueError("ctx.points must be an N by D candidate matrix")
    d = points.shape[1]
    if sites.shape != (d, 2):
        raise ValueError("ctx.sites must have shape (D, 2), matching points")
    if not np.isfinite(points).all() or not np.isfinite(sites).all():
        raise ValueError("ctx.points and ctx.sites must be finite")
    if (
        (points < 0).any()
        or (points > 1).any()
        or (sites < 0).any()
        or (sites > 1).any()
    ):
        raise ValueError("ctx.points and ctx.sites must be normalized to 0..1")
    rng = ctx.rng
    if not isinstance(rng, np.random.Generator):
        raise TypeError("ctx.rng must be a numpy.random.Generator")
    remaining = ctx.remaining
    if type(remaining) is not int or remaining < 0:
        raise ValueError("ctx.remaining must be a non-negative integer")
    ids = np.asarray(list(ctx.available()), dtype=int)
    if len(ids) < remaining:
        raise ValueError("ctx.available() does not contain the requested budget")
    if len(np.unique(ids)) != len(ids) or (ids < 0).any() or (ids >= len(points)).any():
        raise ValueError("ctx.available() contains invalid or duplicate candidate IDs")
    if not callable(ctx.evaluate) or not callable(ctx.available):
        raise TypeError("ctx.evaluate and ctx.available must be callable")
    history = getattr(ctx, "history", {})
    if not isinstance(history, dict):
        raise TypeError("ctx.history must be a dictionary")
    if set(map(int, ids)) & {
        int(i) for i in history if isinstance(i, (int, np.integer))
    }:
        raise ValueError(
            "ctx.available() contains a candidate already present in history"
        )
    if 0 not in history:
        raise ValueError("ctx.history must contain the baseline candidate at index 0")
    return points, sites, ids, rng, remaining, history


def _record(ctx: Any, candidate: int) -> dict[str, Any]:
    result = ctx.evaluate(int(candidate))
    if not isinstance(result, dict) or type(result.get("feasible")) is not bool:
        raise ValueError("ctx.evaluate must return a record with boolean feasible")
    try:
        score = float(result["score"])
        objectives = [float(x) for x in result["objectives"]]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            "ctx.evaluate returned an invalid score or objectives"
        ) from exc
    if not math.isfinite(score) or not objectives or not np.isfinite(objectives).all():
        raise ValueError("ctx.evaluate returned non-finite metrics")
    clean = dict(result, score=score, objectives=objectives)
    # Adapters generally expect the ledger to be available to the next gate.
    # The solver itself only uses its local records after this point.
    ctx.history[int(candidate)] = clean
    return clean


def _front(records: Sequence[tuple[int, dict[str, Any]]]) -> list[int]:
    eligible = [(i, r) for i, r in records if r["feasible"]]
    out: list[int] = []
    for i, r in eligible:
        dominated = False
        for j, q in eligible:
            if i == j:
                continue
            a, b = np.asarray(q["objectives"]), np.asarray(r["objectives"])
            if len(a) != len(b):
                raise ValueError(
                    "All evaluated candidates need the same objective count"
                )
            if np.all(a <= b) and np.any(a < b):
                dominated = True
                break
        if not dominated:
            out.append(i)
    return out


def _nearest(
    target: np.ndarray,
    points: np.ndarray,
    available: np.ndarray,
    rng: np.random.Generator,
) -> int:
    if not len(available):
        raise RuntimeError("Evolutionary search ran out of candidate IDs")
    dist = np.sum((points[available] - np.asarray(target)[None, :]) ** 2, axis=1)
    best = np.flatnonzero(np.isclose(dist, np.min(dist), rtol=1e-12, atol=1e-12))
    return int(available[int(rng.choice(best))])


def _fresh(
    target: np.ndarray, points: np.ndarray, pool: set[int], rng: np.random.Generator
) -> int:
    """Snap a generated vector to a candidate and remove it from the pool."""

    candidate = _nearest(target, points, np.fromiter(sorted(pool), dtype=int), rng)
    pool.remove(candidate)
    return candidate


@dataclass
class _Node:
    innovation: int
    kind: str
    activation: str = "identity"


@dataclass
class _Connection:
    innovation: int
    source: int
    target: int
    weight: float
    enabled: bool = True


@dataclass
class _Genome:
    nodes: dict[int, _Node]
    connections: dict[int, _Connection]
    next_node: int

    def clone(self) -> "_Genome":
        return _Genome(
            {
                k: _Node(v.innovation, v.kind, v.activation)
                for k, v in self.nodes.items()
            },
            {
                k: _Connection(v.innovation, v.source, v.target, v.weight, v.enabled)
                for k, v in self.connections.items()
            },
            self.next_node,
        )


class _Innovation:
    def __init__(self) -> None:
        self.next = 0
        self.by_pair: dict[tuple[int, int], int] = {}

    def connection(self, source: int, target: int) -> int:
        pair = (source, target)
        if pair not in self.by_pair:
            self.by_pair[pair] = self.next
            self.next += 1
        return self.by_pair[pair]


def _initial_genome(registry: _Innovation, rng: np.random.Generator) -> _Genome:
    # x, y and bias inputs feed one CPPN output.  Mutation adds hidden nodes
    # and nonlinear connections as the search progresses.
    nodes = {
        0: _Node(0, "input"),
        1: _Node(1, "input"),
        2: _Node(2, "input"),
        3: _Node(3, "output", "tanh"),
    }
    connections = {}
    for source in range(3):
        innovation = registry.connection(source, 3)
        connections[innovation] = _Connection(
            innovation, source, 3, float(rng.normal(0, 1))
        )
    return _Genome(nodes, connections, 4)


def _topological(genome: _Genome) -> list[int]:
    active = [c for c in genome.connections.values() if c.enabled]
    incoming = {n: 0 for n in genome.nodes}
    outgoing: dict[int, list[int]] = {n: [] for n in genome.nodes}
    for c in active:
        incoming[c.target] += 1
        outgoing[c.source].append(c.target)
    queue = [n for n, degree in incoming.items() if degree == 0]
    order: list[int] = []
    while queue:
        n = queue.pop(0)
        order.append(n)
        for target in outgoing[n]:
            incoming[target] -= 1
            if incoming[target] == 0:
                queue.append(target)
    if len(order) != len(genome.nodes):
        raise ValueError("Genome contains a cyclic connection graph")
    return order


def _forward(genome: _Genome, sites: np.ndarray) -> np.ndarray:
    order = _topological(genome)
    values = {n: np.zeros(len(sites), dtype=float) for n in genome.nodes}
    values[0], values[1], values[2] = sites[:, 0], sites[:, 1], np.ones(len(sites))
    incoming: dict[int, list[_Connection]] = {n: [] for n in genome.nodes}
    for connection in genome.connections.values():
        if connection.enabled:
            incoming[connection.target].append(connection)
    for node_id in order:
        node = genome.nodes[node_id]
        if node.kind == "input":
            continue
        total = np.zeros(len(sites), dtype=float)
        for connection in incoming[node_id]:
            total += values[connection.source] * connection.weight
        values[node_id] = _activation(node.activation, total)
    output = values[3]
    # CPPN outputs are design variables in the normalized design space.
    return np.clip((output + 1.0) * 0.5, 0.0, 1.0)


def _acyclic(genome: _Genome, source: int, target: int) -> bool:
    trial = genome.clone()
    innovation = max(trial.connections, default=-1) + 1
    trial.connections[innovation] = _Connection(innovation, source, target, 0.0)
    try:
        _topological(trial)
    except ValueError:
        return False
    return True


def _mutate(
    genome: _Genome, registry: _Innovation, rng: np.random.Generator
) -> _Genome:
    child = genome.clone()
    for connection in child.connections.values():
        if rng.random() < 0.85:
            if rng.random() < 0.15:
                connection.weight = float(rng.normal(0, 1))
            else:
                connection.weight += float(rng.normal(0, 0.35))
    for node in child.nodes.values():
        if node.kind != "input" and rng.random() < 0.12:
            node.activation = str(rng.choice(_ACTIVATIONS[:-1]))
    if rng.random() < 0.25:
        enabled = [c for c in child.connections.values() if c.enabled]
        if enabled:
            old = enabled[int(rng.integers(len(enabled)))]
            old.enabled = False
            hidden = child.next_node
            child.next_node += 1
            child.nodes[hidden] = _Node(hidden, "hidden", str(rng.choice(_ACTIVATIONS)))
            a = registry.connection(old.source, hidden)
            b = registry.connection(hidden, old.target)
            child.connections[a] = _Connection(a, old.source, hidden, 1.0)
            child.connections[b] = _Connection(b, hidden, old.target, old.weight)
    if rng.random() < 0.35:
        nodes = list(child.nodes)
        rng.shuffle(nodes)
        for source in nodes:
            if child.nodes[source].kind == "output":
                continue
            for target in nodes:
                if source == target or child.nodes[target].kind == "input":
                    continue
                if any(
                    c.source == source and c.target == target
                    for c in child.connections.values()
                ):
                    continue
                if _acyclic(child, source, target):
                    innovation = registry.connection(source, target)
                    child.connections[innovation] = _Connection(
                        innovation, source, target, float(rng.normal(0, 1))
                    )
                    source = target = None  # type: ignore[assignment]
                    break
            if source is None:
                break
    return child


def _compatibility(a: _Genome, b: _Genome) -> float:
    ia, ib = set(a.connections), set(b.connections)
    matching = ia & ib
    weight = (
        np.mean(
            [abs(a.connections[i].weight - b.connections[i].weight) for i in matching]
        )
        if matching
        else 0.0
    )
    max_innovation = max(ia | ib, default=0)
    excess = sum(i > min(max(ia, default=0), max(ib, default=0)) for i in (ia ^ ib))
    disjoint = len(ia ^ ib) - excess
    activation = sum(
        a.nodes[n].activation != b.nodes[n].activation
        for n in set(a.nodes) & set(b.nodes)
    )
    return (
        (1.0 * excess / max(1, max_innovation))
        + (1.0 * disjoint / max(1, max_innovation))
        + 0.4 * weight
        + 0.2 * activation
    )


def _crossover(
    a: _Genome, b: _Genome, fit_a: float, fit_b: float, rng: np.random.Generator
) -> _Genome:
    if fit_b > fit_a:
        a, b = b, a
    child = a.clone()
    for innovation in set(a.connections) & set(b.connections):
        if rng.random() < 0.5:
            gene = b.connections[innovation]
            child.connections[innovation] = _Connection(
                gene.innovation, gene.source, gene.target, gene.weight, gene.enabled
            )
    for node_id, node in b.nodes.items():
        if (
            node_id in child.nodes
            and node_id in a.nodes
            and rng.random() < 0.5
            and node.kind != "input"
        ):
            child.nodes[node_id].activation = node.activation
    return child


def _fitness(record: dict[str, Any]) -> float:
    if not record["feasible"]:
        return -1e12 - abs(float(record["score"]))
    return -float(record["score"])


def _result(
    name: str, evaluated: list[tuple[int, dict[str, Any]]], extra: dict[str, Any]
) -> SearchResult:
    front = _front(evaluated)
    best = min(
        (x for x in evaluated if x[1]["feasible"]),
        key=lambda x: x[1]["score"],
        default=None,
    )
    metadata = {
        "algorithm": name,
        "evaluations": [{"id": i, "record": r} for i, r in evaluated],
        "calls": len(evaluated),
        "frontier": front,
        "best": None if best is None else best[0],
        **extra,
    }
    return SearchResult([i for i, _ in evaluated], metadata)


def neat(ctx: Any) -> dict[str, Any]:
    """Run CPPN-NEAT for exactly ``ctx.remaining`` candidate evaluations."""

    points, sites, available, rng, budget, _ = _ctx(ctx)
    if budget == 0:
        return _result("neat", [], {"generations": 0, "species_last": 0})
    pool = set(map(int, available))
    evaluated: list[tuple[int, dict[str, Any]]] = []
    registry = _Innovation()
    population_size = min(4, max(1, budget // 3))
    population: list[tuple[_Genome, int, dict[str, Any]]] = []

    def evaluate_genome(genome: _Genome) -> tuple[_Genome, int, dict[str, Any]]:
        # The CPPN emits one value per spatial design site.  Each design vector
        # is selected by nearest-neighbour matching against the candidate bank.
        vector = _forward(genome, sites)
        candidate = _fresh(vector, points, pool, rng)
        record = _record(ctx, candidate)
        evaluated.append((candidate, record))
        return genome, candidate, record

    for _ in range(population_size):
        population.append(evaluate_genome(_initial_genome(registry, rng)))
    generation = 1
    species = []
    while len(evaluated) < budget:
        ranked = sorted(population, key=lambda x: _fitness(x[2]), reverse=True)
        species: list[list[tuple[_Genome, int, dict[str, Any]]]] = []
        for item in ranked:
            for group in species:
                if _compatibility(item[0], group[0][0]) < 2.0:
                    group.append(item)
                    break
            else:
                species.append([item])
        # Keep a few species representatives, always reserving one slot for a
        # child.  Without this cap, a fully speciated population could consist
        # entirely of elites and make no progress toward the fixed budget.
        elite_limit = max(0, population_size - 1)
        elites = sorted(
            (max(group, key=lambda x: _fitness(x[2])) for group in species),
            key=lambda x: _fitness(x[2]),
            reverse=True,
        )[:elite_limit]
        next_population = list(elites)
        while len(next_population) < population_size and len(evaluated) < budget:
            weights = np.asarray(
                [
                    max(
                        1e-12,
                        _fitness(item[2]) - min(_fitness(x[2]) for x in ranked) + 1e-6,
                    )
                    for item in ranked
                ]
            )
            weights /= weights.sum()
            ia, ib = rng.choice(len(ranked), size=2, replace=True, p=weights)
            child = _mutate(
                _crossover(
                    ranked[int(ia)][0],
                    ranked[int(ib)][0],
                    _fitness(ranked[int(ia)][2]),
                    _fitness(ranked[int(ib)][2]),
                    rng,
                ),
                registry,
                rng,
            )
            next_population.append(evaluate_genome(child))
        population = next_population
        generation += 1
    return _result(
        "neat", evaluated, {"generations": generation, "species_last": len(species)}
    )


def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if not a["feasible"] or not b["feasible"]:
        return a["feasible"] and not b["feasible"]
    x, y = np.asarray(a["objectives"]), np.asarray(b["objectives"])
    return np.all(x <= y) and np.any(x < y)


def _sort_fronts(
    items: Sequence[tuple[int, dict[str, Any]]],
) -> list[list[tuple[int, dict[str, Any]]]]:
    domination_count = {i: 0 for i, _ in items}
    dominated: dict[int, list[tuple[int, dict[str, Any]]]] = {i: [] for i, _ in items}
    by_id = {i: r for i, r in items}
    for i, a in items:
        for j, b in items:
            if i == j:
                continue
            if _dominates(a, b):
                dominated[i].append((j, b))
            elif _dominates(b, a):
                domination_count[i] += 1
    first = [(i, by_id[i]) for i, count in domination_count.items() if count == 0]
    fronts = [first]
    while fronts[-1]:
        nxt: list[tuple[int, dict[str, Any]]] = []
        for i, _ in fronts[-1]:
            for j, _ in dominated[i]:
                domination_count[j] -= 1
                if domination_count[j] == 0:
                    nxt.append((j, by_id[j]))
        fronts.append(nxt)
    return fronts[:-1]


def _crowding(front: Sequence[tuple[int, dict[str, Any]]]) -> dict[int, float]:
    if not front:
        return {}
    m = len(front[0][1]["objectives"])
    distance = {i: 0.0 for i, _ in front}
    for k in range(m):
        ordered = sorted(front, key=lambda x: x[1]["objectives"][k])
        distance[ordered[0][0]] = distance[ordered[-1][0]] = math.inf
        lo, hi = ordered[0][1]["objectives"][k], ordered[-1][1]["objectives"][k]
        if hi == lo:
            continue
        for j in range(1, len(ordered) - 1):
            distance[ordered[j][0]] += (
                ordered[j + 1][1]["objectives"][k] - ordered[j - 1][1]["objectives"][k]
            ) / (hi - lo)
    return distance


def nsga2(ctx: Any) -> dict[str, Any]:
    """Run discrete NSGA-II for exactly ``ctx.remaining`` candidate evaluations."""

    points, _sites, available, rng, budget, _ = _ctx(ctx)
    if budget == 0:
        return _result("nsga2", [], {"generations": 0, "population_size": 0})
    pool = set(map(int, available))
    evaluated: list[tuple[int, dict[str, Any]]] = []
    population_size = min(6, max(2, budget // 3)) if budget >= 2 else 1
    population: list[tuple[int, dict[str, Any], np.ndarray]] = []

    def evaluate(vector: np.ndarray, generation: int) -> None:
        candidate = _fresh(np.clip(vector, 0.0, 1.0), points, pool, rng)
        record = _record(ctx, candidate)
        evaluated.append((candidate, record))
        population.append((candidate, record, points[candidate].copy()))
        del generation

    # IDs have no ordinal meaning. Avoid bias toward the first and last masks.
    initial = rng.choice(available, size=population_size, replace=False)
    for candidate in initial:
        pool.remove(int(candidate))
        record = _record(ctx, int(candidate))
        evaluated.append((int(candidate), record))
        population.append((int(candidate), record, points[int(candidate)].copy()))
    generation = 1
    while len(evaluated) < budget:
        ranked_fronts = _sort_fronts([(i, r) for i, r, _ in population])
        selected: list[tuple[int, dict[str, Any], np.ndarray]] = []
        for front in ranked_fronts:
            crowd = _crowding(front)
            for i, record in sorted(front, key=lambda x: crowd[x[0]], reverse=True):
                item = next(x for x in population if x[0] == i)
                selected.append(item)
                if len(selected) >= population_size:
                    break
            if len(selected) >= population_size:
                break
        parent_a = selected[int(rng.integers(len(selected)))]
        parent_b = selected[int(rng.integers(len(selected)))]
        alpha = float(rng.random())
        child = alpha * parent_a[2] + (1.0 - alpha) * parent_b[2]
        mutation = rng.random(len(child)) < (1.0 / max(1, len(child)))
        child = np.clip(child + mutation * rng.normal(0, 0.12, len(child)), 0.0, 1.0)
        evaluate(child, generation)
        # A rolling parent population is enough for a bounded contest.  NSGA
        # sorting below still decides which records survive each generation.
        if len(population) >= 2 * population_size or len(evaluated) >= budget:
            fronts = _sort_fronts([(i, r) for i, r, _ in population])
            survivors: list[tuple[int, dict[str, Any], np.ndarray]] = []
            for front in fronts:
                crowd = _crowding(front)
                for i, _record_value in sorted(
                    front, key=lambda x: crowd[x[0]], reverse=True
                ):
                    survivors.append(next(x for x in population if x[0] == i))
                    if len(survivors) == population_size:
                        break
                if len(survivors) == population_size:
                    break
            population = survivors
            generation += 1
    return _result(
        "nsga2",
        evaluated,
        {"generations": generation, "population_size": population_size},
    )


__all__ = ["neat", "nsga2"]

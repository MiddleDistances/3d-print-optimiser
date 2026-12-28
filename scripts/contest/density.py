"""Manufacturing-aware SIMP density proposals for discrete design grids.

``simp(ctx)`` proposes IDs from an adapter-supplied finite candidate set. The
rows in ``ctx.points`` are normalized material-removal coordinates. A reduced
spring model supplies SIMP compliance sensitivities for proposal ranking. The
project evaluator still owns CAD, Bambu Studio slicing, four-gate checks and
extrusion-aware FEA.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import numpy as np

_EPS = 1.0e-9


def _get(ctx: Any, name: str, default: Any = None) -> Any:
    if isinstance(ctx, Mapping):
        return ctx.get(name, default)
    return getattr(ctx, name, default)


def _as_float(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if np.isfinite(result) else default


def _record_score(record: Any) -> float:
    if not isinstance(record, Mapping):
        return float("inf")
    value = record.get("score")
    if value is None:
        values = record.get("objectives")
        if isinstance(values, (list, tuple, np.ndarray)) and len(values):
            value = values[0]
    try:
        value = float(value)
    except (TypeError, ValueError):
        return float("inf")
    return value if np.isfinite(value) else float("inf")


def _record_feasible(record: Any) -> bool:
    return isinstance(record, Mapping) and record.get("feasible") is not False


def _validate_context(ctx: Any):
    points = np.asarray(_get(ctx, "points"), dtype=float)
    sites = np.asarray(_get(ctx, "sites"), dtype=float)
    if points.ndim != 2 or points.shape[0] == 0 or points.shape[1] == 0:
        raise ValueError("ctx.points must be a non-empty (N, D) array")
    n, dimensions = points.shape
    if (
        not np.isfinite(points).all()
        or (points < -1e-8).any()
        or (points > 1 + 1e-8).any()
    ):
        raise ValueError(
            "ctx.points must contain normalized removal coordinates in [0, 1]"
        )
    points = np.clip(points, 0.0, 1.0)
    if sites.shape != (dimensions, 2) or not np.isfinite(sites).all():
        raise ValueError("ctx.sites must have shape (D, 2) with finite coordinates")
    if (sites < -1e-8).any() or (sites > 1 + 1e-8).any():
        raise ValueError("ctx.sites must contain normalized coordinates in [0, 1]")
    sites = np.clip(sites, 0.0, 1.0)
    available_fn = _get(ctx, "available")
    if not callable(available_fn):
        raise ValueError("ctx.available must be callable")
    ids = []
    for value in list(available_fn()):
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
            raise ValueError("ctx.available() must yield integer candidate IDs")
        candidate = int(value)
        if candidate < 0 or candidate >= n:
            raise ValueError(f"candidate ID {candidate} is outside ctx.points")
        if candidate not in ids:
            ids.append(candidate)
    history = _get(ctx, "history", {}) or {}
    if not isinstance(history, Mapping):
        raise ValueError("ctx.history must be a mapping of candidate ID to record")
    seen = {int(i) for i in history if isinstance(i, (int, np.integer))}
    try:
        remaining = int(_get(ctx, "remaining"))
    except (TypeError, ValueError):
        raise ValueError("ctx.remaining must be an integer") from None
    if remaining < 0:
        raise ValueError("ctx.remaining must be non-negative")
    fresh = [i for i in ids if i not in seen]
    if remaining > len(fresh):
        raise ValueError("ctx.remaining exceeds the number of fresh candidates")
    physics = _get(ctx, "physics", {}) or {}
    if not isinstance(physics, Mapping):
        raise ValueError("ctx.physics must be a mapping")
    if not callable(_get(ctx, "evaluate")):
        raise ValueError("ctx.evaluate must be callable")
    return points, sites, fresh, seen, remaining, physics


def _fixed_and_loads(sites: np.ndarray, physics: Mapping[str, Any]):
    """Return fixed sites, nodal loads, and protected design coordinates.

    Project adapters should provide ``fixed_indices`` or ``fixed_mask`` and a
    ``loads`` array of shape ``(D, 2)`` in normalized installed coordinates.
    ``protected_indices`` or ``protected_mask`` must separately identify
    mounting lands and other material that the CAD adapter forbids removing.
    The fallback is a unit vertical load at the right-most site and two fixed
    left-most sites. It is only a proposal heuristic.
    """
    d = len(sites)
    fixed = np.zeros(d, dtype=bool)
    if "fixed_mask" in physics:
        fixed = np.asarray(physics["fixed_mask"], dtype=bool)
        if fixed.shape != (d,):
            raise ValueError("physics.fixed_mask must have shape (D,)")
    elif "fixed_indices" in physics:
        indices = np.asarray(physics["fixed_indices"], dtype=int).ravel()
        if (indices < 0).any() or (indices >= d).any():
            raise ValueError("physics.fixed_indices contains an invalid site")
        fixed[indices] = True
    else:
        fixed[np.argsort(sites[:, 0])[: min(2, d)]] = True
    loads = np.zeros((d, 2), dtype=float)
    if "loads" in physics:
        loads = np.asarray(physics["loads"], dtype=float)
        if loads.shape != (d, 2) or not np.isfinite(loads).all():
            raise ValueError("physics.loads must have shape (D, 2) with finite values")
    else:
        free_sites = np.flatnonzero(~fixed)
        if len(free_sites):
            end = free_sites[np.argmax(sites[free_sites, 0])]
            loads[int(end), 1] = -1.0
    loads[fixed] = 0.0
    if not np.any(np.abs(loads) > _EPS):
        raise ValueError("the reduced SIMP load case has no free applied load")
    protected = np.zeros(d, dtype=bool)
    if "protected_mask" in physics:
        protected = np.asarray(physics["protected_mask"], dtype=bool)
        if protected.shape != (d,):
            raise ValueError("physics.protected_mask must have shape (D,)")
    if "protected_indices" in physics:
        indices = np.asarray(physics["protected_indices"], dtype=int).ravel()
        if (indices < 0).any() or (indices >= d).any():
            raise ValueError("physics.protected_indices contains an invalid site")
        protected[indices] = True
    return fixed, loads, protected


def _edges(sites: np.ndarray, physics: Mapping[str, Any]) -> np.ndarray:
    raw = physics.get("edges")
    if raw is not None:
        result = np.asarray(raw, dtype=int)
        if result.ndim != 2 or result.shape[1] != 2 or len(result) == 0:
            raise ValueError("physics.edges must have shape (E, 2)")
        if (
            (result < 0).any()
            or (result >= len(sites)).any()
            or (result[:, 0] == result[:, 1]).any()
        ):
            raise ValueError("physics.edges contains an invalid edge")
        return result
    d = len(sites)
    if d <= 32:
        return np.asarray(
            [(i, j) for i in range(d) for j in range(i + 1, d)], dtype=int
        )
    distance = np.linalg.norm(sites[:, None, :] - sites[None, :, :], axis=2)
    pairs = set()
    for i in range(d):
        for j in np.argsort(distance[i])[1:5]:
            pairs.add(tuple(sorted((i, int(j)))))
    return np.asarray(sorted(pairs), dtype=int)


@dataclass(frozen=True)
class _ReducedCase:
    sites: np.ndarray
    edges: np.ndarray
    fixed: np.ndarray
    loads: np.ndarray
    protected: np.ndarray
    p: float
    rho_min: float
    base_stiffness: float

    def solve(self, rho: np.ndarray):
        """Return compliance, displacement, and SIMP dC/drho sensitivity."""
        d = len(self.sites)
        stiffness_matrix = np.zeros((2 * d, 2 * d), dtype=float)
        sensitivity = np.zeros(d, dtype=float)
        edge_data = []
        for i, j in self.edges:
            delta = self.sites[j] - self.sites[i]
            length = float(np.linalg.norm(delta))
            if length < _EPS:
                continue
            direction = delta / length
            density = 0.5 * (rho[i] ** self.p + rho[j] ** self.p)
            edge_base = self.base_stiffness / max(length, _EPS)
            block = edge_base * density * np.outer(direction, direction)
            ii, jj = 2 * i, 2 * j
            stiffness_matrix[ii : ii + 2, ii : ii + 2] += block
            stiffness_matrix[jj : jj + 2, jj : jj + 2] += block
            stiffness_matrix[ii : ii + 2, jj : jj + 2] -= block
            stiffness_matrix[jj : jj + 2, ii : ii + 2] -= block
            edge_data.append((i, j, direction, edge_base))
        load = self.loads.reshape(-1).copy()
        fixed_dof = np.repeat(self.fixed, 2)
        stiffness_matrix[np.diag_indices_from(stiffness_matrix)] += 1.0e-8
        stiffness_matrix[fixed_dof, :] = 0.0
        stiffness_matrix[:, fixed_dof] = 0.0
        stiffness_matrix[fixed_dof, fixed_dof] = 1.0
        load[fixed_dof] = 0.0
        try:
            displacement = np.linalg.solve(stiffness_matrix, load)
        except np.linalg.LinAlgError:
            displacement = np.linalg.lstsq(stiffness_matrix, load, rcond=None)[0]
        compliance = float(load @ displacement)
        for i, j, direction, edge_base in edge_data:
            relative = direction @ (
                displacement[2 * j : 2 * j + 2] - displacement[2 * i : 2 * i + 2]
            )
            energy_factor = edge_base * relative * relative
            sensitivity[i] -= (
                0.5 * self.p * max(rho[i], self.rho_min) ** (self.p - 1) * energy_factor
            )
            sensitivity[j] -= (
                0.5 * self.p * max(rho[j], self.rho_min) ** (self.p - 1) * energy_factor
            )
        sensitivity[self.protected] = 0.0
        return compliance, displacement.reshape(d, 2), sensitivity


def _make_case(sites: np.ndarray, physics: Mapping[str, Any]) -> _ReducedCase:
    fixed, loads, protected = _fixed_and_loads(sites, physics)
    penalty = _as_float(physics.get("simp_penalty", physics.get("penalty", 3.0)), 3.0)
    if penalty < 1.0 or penalty > 6.0:
        raise ValueError("physics.simp_penalty must be between 1 and 6")
    rho_min = _as_float(physics.get("rho_min", 0.03), 0.03)
    if not 0.0 < rho_min < 0.5:
        raise ValueError("physics.rho_min must be in (0, 0.5)")
    base = _as_float(physics.get("base_stiffness", 1.0), 1.0)
    if base <= 0:
        raise ValueError("physics.base_stiffness must be positive")
    return _ReducedCase(
        sites, _edges(sites, physics), fixed, loads, protected, penalty, rho_min, base
    )


def _filter_sensitivity(
    sites: np.ndarray, sensitivity: np.ndarray, radius: float
) -> np.ndarray:
    if radius <= 0:
        return np.maximum(-sensitivity, _EPS)
    distance = np.linalg.norm(sites[:, None, :] - sites[None, :, :], axis=2)
    weights = np.maximum(0.0, radius - distance)
    np.fill_diagonal(weights, np.maximum(np.diag(weights), _EPS))
    numerator = weights @ np.maximum(-sensitivity, _EPS)
    return np.maximum(numerator / np.maximum(weights.sum(axis=1), _EPS), _EPS)


def _optimality_update(
    case: _ReducedCase, rho: np.ndarray, target_volume: float, filter_radius: float
) -> np.ndarray:
    _, _, derivative = case.solve(rho)
    sensitivity = _filter_sensitivity(case.sites, derivative, filter_radius)
    target_volume = float(np.clip(target_volume, case.rho_min, 1.0))
    target_volume = max(target_volume, float(np.mean(case.protected)))
    lo, hi = 1.0e-12, max(1.0, float(np.max(sensitivity))) * 1.0e6
    for _ in range(70):
        multiplier = 0.5 * (lo + hi)
        candidate = np.clip(rho * np.sqrt(sensitivity / multiplier), case.rho_min, 1.0)
        candidate[case.protected] = 1.0
        if float(candidate.mean()) > target_volume:
            lo = multiplier
        else:
            hi = multiplier
    candidate = np.clip(rho * np.sqrt(sensitivity / hi), case.rho_min, 1.0)
    candidate[case.protected] = 1.0
    return candidate


def _nearest_available(
    target: np.ndarray, available: Iterable[int], points: np.ndarray, rng: Any
) -> int:
    ids = list(available)
    if not ids:
        raise ValueError("no fresh candidate remains")
    values = points[np.asarray(ids, dtype=int)]
    distances = np.linalg.norm(values - target[None, :], axis=1)
    try:
        jitter = np.asarray(rng.normal(0.0, 1.0e-10, len(ids)), dtype=float)
    except (AttributeError, TypeError):
        jitter = np.zeros(len(ids), dtype=float)
    return ids[int(np.argmin(distances + jitter))]


def simp(ctx: Any) -> dict[str, Any]:
    """Run a finite SIMP-style density search over adapter candidates.

    ``ctx.physics`` may provide ``fixed_indices`` or ``fixed_mask``, ``loads``
    with shape ``(D, 2)``, ``protected_indices`` or ``protected_mask``,
    ``edges`` with shape ``(E, 2)``, ``simp_penalty`` (default 3), ``rho_min``
    (default 0.03), ``target_volume_fraction`` and ``filter_radius``.  For a
    design vector containing only removable zones, ``fixture_sites`` may add
    normalized mechanical support nodes without adding design coordinates.
    If no load case is supplied, the reduced model fixes the two left-most
    sites and applies a unit vertical load at the right-most site. That
    fallback is only a proposal heuristic.

    A candidate with removal coordinate ``x`` maps to the SIMP density
    ``rho = rho_min + (1-rho_min) * (1-x)``. The OC update uses
    ``dC/drho = -p*rho**(p-1)*u.T*k*u`` on a reduced spring graph, then maps
    that target density to the nearest untested discrete candidate. Actual
    evaluation records are used only to move the next target toward a better
    feasible score or back toward retained material after a failure.
    """

    points, sites, fresh, seen, remaining, physics = _validate_context(ctx)
    if remaining == 0:
        return {
            "solver": "simp",
            "ids": [],
            "selected": [],
            "records": [],
            "evaluations": [],
            "proposals": [],
            "calls": 0,
            "budget": 0,
        }
    if 0 not in seen:
        raise ValueError("SIMP requires baseline candidate ID 0 in ctx.history")
    rng = _get(ctx, "rng") or np.random.default_rng(0)
    # Keep fixture nodes out of the searchable coordinates shared by all policies.
    design_dim = sites.shape[0]
    if "fixture_sites" in physics:
        fixtures = np.asarray(physics["fixture_sites"], dtype=float)
        if (
            fixtures.ndim != 2
            or fixtures.shape[1] != 2
            or not len(fixtures)
            or not np.isfinite(fixtures).all()
            or fixtures.min() < 0
            or fixtures.max() > 1
        ):
            raise ValueError("Require normalized 2D fixture sites")
        sites = np.vstack([sites, fixtures])
        points = np.pad(points, ((0, 0), (0, len(fixtures))))
        physics = dict(physics)
        fixture_indices = list(range(design_dim, len(sites)))
        if "loads" in physics:
            loads = np.asarray(physics["loads"], dtype=float)
            if loads.shape == (design_dim, 2):
                physics["loads"] = np.vstack(
                    [loads, np.zeros((len(fixtures), 2), dtype=float)]
                )
        # A protected fixture can be a free loaded node. Honour explicit restraints.
        if "fixed_mask" in physics:
            fixed_mask = np.asarray(physics["fixed_mask"], dtype=bool)
            if fixed_mask.shape == (design_dim,):
                physics["fixed_mask"] = np.concatenate(
                    [fixed_mask, np.ones(len(fixtures), dtype=bool)]
                )
        elif "fixed_indices" not in physics:
            physics["fixed_indices"] = fixture_indices
        if "protected_mask" in physics:
            protected_mask = np.asarray(physics["protected_mask"], dtype=bool)
            if protected_mask.shape == (design_dim,):
                physics["protected_mask"] = np.concatenate(
                    [protected_mask, np.ones(len(fixtures), dtype=bool)]
                )
        physics["protected_indices"] = list(
            physics.get("protected_indices", [])
        ) + fixture_indices
    case = _make_case(sites, physics)
    baseline_rho = case.rho_min + (1.0 - case.rho_min) * (1.0 - points[0])
    baseline_rho[case.protected] = 1.0
    baseline_compliance, _, _ = case.solve(baseline_rho)
    baseline_volume = float(baseline_rho.mean())
    target = _as_float(
        physics.get("target_volume_fraction"),
        max(float(np.mean(case.protected)) + 0.05, baseline_volume * 0.84),
    )
    target = float(np.clip(target, float(np.mean(case.protected)), 1.0))
    filter_radius = _as_float(physics.get("filter_radius", 0.20), 0.20)
    evaluate = _get(ctx, "evaluate")
    history = _get(ctx, "history", {})
    best_score = _record_score(history.get(0) if isinstance(history, Mapping) else None)
    selected: list[int] = []
    records: list[Any] = []
    proposals: list[dict[str, Any]] = []
    # A protected location is an interface constraint, not a soft penalty.
    # Candidate adapters must therefore supply zero-removal coordinates there.
    # Reject an incomplete legal set early instead of silently evaluating a
    # design that cuts into a mounting or load patch.
    unused = [i for i in fresh if np.all(points[i][case.protected] <= 1.0e-8)]
    if len(unused) < remaining:
        raise ValueError(
            "candidate set has fewer legal protected-interface designs than the budget"
        )
    current_rho = baseline_rho.copy()

    for step in range(remaining):
        update = _optimality_update(case, current_rho, target, filter_radius)
        blend = min(1.0, 0.55 + 0.45 * (step + 1) / max(1, remaining))
        proposal_rho = (1.0 - blend) * current_rho + blend * update
        proposal_rho[case.protected] = 1.0
        target_removal = np.clip(
            1.0 - (proposal_rho - case.rho_min) / (1.0 - case.rho_min), 0.0, 1.0
        )
        target_removal[case.protected] = 0.0
        candidate = _nearest_available(target_removal, unused, points, rng)
        unused.remove(candidate)
        record = evaluate(candidate)
        selected.append(candidate)
        records.append(record)
        candidate_rho = case.rho_min + (1.0 - case.rho_min) * (1.0 - points[candidate])
        candidate_rho[case.protected] = 1.0
        compliance, _, derivative = case.solve(candidate_rho)
        candidate_score = _record_score(record)
        feasible = _record_feasible(record)
        improved = feasible and candidate_score < best_score
        proposals.append(
            {
                "id": candidate,
                "step": step,
                "removal": points[candidate, :design_dim].tolist(),
                "density": candidate_rho.tolist(),
                "proxy_compliance": float(compliance),
                "proxy_sensitivity": derivative.tolist(),
                "target_volume_fraction": float(target),
                "accepted_proxy": bool(improved),
            }
        )
        if improved:
            best_score = candidate_score
            current_rho = candidate_rho
            target = max(float(np.mean(case.protected)), target * 0.97)
        elif not feasible:
            current_rho = 0.5 * (current_rho + baseline_rho)
            current_rho[case.protected] = 1.0
            target = min(1.0, target + 0.04)
        else:
            current_rho = proposal_rho

    return {
        "solver": "simp",
        "ids": selected,
        "selected": selected,
        "records": records,
        "evaluations": [dict(id=i, record=r) for i, r in zip(selected, records)],
        "proposals": proposals,
        "calls": len(selected),
        "budget": remaining,
        "baseline_proxy_compliance": float(baseline_compliance),
        "model": "SIMP-OC reduced spring proposal; actual gates and path FEA required",
    }


__all__ = ["simp"]

"""Reusable installed-CAD assembly checks for clearance, insertion, tool access, and seating.

Promoted from the Mako 611 assembly studies so projects no longer need to
rebuild multi-solid overlap, swept hardware insertion, screwdriver access, or
contact-land verification from scratch.

Works with build123d or CadQuery solids (or any shape object exposing
bounding_box(), solids(), volume, and '&' or '.intersect()').
"""

from __future__ import annotations

import itertools
import math
from typing import Any, Callable


def _bbox_tuple(shape: Any) -> tuple[float, float, float, float, float, float]:
    """Normalize build123d, CadQuery, or raw 6-tuple bounding boxes."""
    if isinstance(shape, (tuple, list)) and len(shape) == 6:
        return tuple(float(v) for v in shape)
    bb = shape.bounding_box() if hasattr(shape, "bounding_box") else shape.BoundingBox()
    if isinstance(bb, (tuple, list)) and len(bb) == 6:
        return tuple(float(v) for v in bb)
    if hasattr(bb, "min") and hasattr(bb, "max"):
        lo, hi = tuple(bb.min), tuple(bb.max)
        return (
            float(lo[0]),
            float(lo[1]),
            float(lo[2]),
            float(hi[0]),
            float(hi[1]),
            float(hi[2]),
        )
    if all(hasattr(bb, a) for a in ("xmin", "ymin", "zmin", "xmax", "ymax", "zmax")):
        return (
            float(bb.xmin),
            float(bb.ymin),
            float(bb.zmin),
            float(bb.xmax),
            float(bb.ymax),
            float(bb.zmax),
        )
    raise TypeError(f"Unsupported bounding box object: {type(bb)!r}")


def bboxes_overlap(
    bb_a: tuple[float, float, float, float, float, float],
    bb_b: tuple[float, float, float, float, float, float],
    tol: float = 1e-6,
) -> bool:
    """Fast 3D axis-aligned bounding-box overlap test."""
    return all(
        min(bb_a[i + 3], bb_b[i + 3]) - max(bb_a[i], bb_b[i]) > tol for i in range(3)
    )


def _solids(shape: Any) -> list[Any]:
    if hasattr(shape, "solids") and callable(shape.solids):
        items = list(shape.solids())
        return items if items else [shape]
    if hasattr(shape, "Solids") and callable(shape.Solids):
        items = list(shape.Solids())
        return items if items else [shape]
    return [shape]


def _shape_volume(shape: Any) -> float:
    if shape is None:
        return 0.0
    if hasattr(shape, "volume"):
        val = shape.volume
        return abs(float(val() if callable(val) else val))
    if hasattr(shape, "Volume") and callable(shape.Volume):
        return abs(float(shape.Volume()))
    return 0.0


def _intersect_shapes(a: Any, b: Any) -> Any:
    if hasattr(a, "intersect") and callable(a.intersect):
        return a.intersect(b)
    return a & b


def overlap_volume(shape_a: Any, shape_b: Any, tol_mm: float = 1e-6) -> float:
    """Exact boolean intersection volume (mm^3) with multi-solid AABB rejection."""
    solids_a = _solids(shape_a)
    solids_b = _solids(shape_b)
    total = 0.0
    for sa in solids_a:
        bb_a = _bbox_tuple(sa)
        for sb in solids_b:
            bb_b = _bbox_tuple(sb)
            if not bboxes_overlap(bb_a, bb_b, tol=tol_mm):
                continue
            inter = _intersect_shapes(sa, sb)
            if inter is None:
                continue
            inter_solids = _solids(inter)
            total += sum(_shape_volume(s) for s in inter_solids)
    return total


def _min_distance(shape_a: Any, shape_b: Any) -> float | None:
    if hasattr(shape_a, "distance_to") and callable(shape_a.distance_to):
        try:
            return float(shape_a.distance_to(shape_b))
        except Exception:
            pass
    if hasattr(shape_a, "distToShape") and callable(shape_a.distToShape):
        try:
            return float(shape_a.distToShape(shape_b)[0])
        except Exception:
            pass
    dists: list[float] = []
    for sa in _solids(shape_a):
        for sb in _solids(shape_b):
            if hasattr(sa, "distance_to") and callable(sa.distance_to):
                dists.append(float(sa.distance_to(sb)))
            elif hasattr(sa, "distToShape") and callable(sa.distToShape):
                dists.append(float(sa.distToShape(sb)[0]))
    return min(dists) if dists else None


def make_cylinder_sweep(
    start_xyz: tuple[float, float, float] | list[float],
    end_xyz: tuple[float, float, float] | list[float],
    diameter_mm: float,
    backend: str = "auto",
) -> Any:
    """Build a 3D cylindrical sweep solid from start_xyz to end_xyz."""
    sx, sy, sz = (float(v) for v in start_xyz)
    ex, ey, ez = (float(v) for v in end_xyz)
    dx, dy, dz = ex - sx, ey - sy, ez - sz
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length <= 1e-6 or diameter_mm <= 0:
        raise ValueError("Cylinder sweep requires positive length and diameter_mm")
    radius = 0.5 * float(diameter_mm)

    use_backend = backend
    if use_backend == "auto":
        try:
            import build123d  # noqa: F401

            use_backend = "build123d"
        except ImportError:
            try:
                import cadquery  # noqa: F401

                use_backend = "cadquery"
            except ImportError as exc:
                raise ImportError(
                    "Install build123d or cadquery (or pass a prebuilt shape / sweep_builder)"
                ) from exc

    if use_backend == "build123d":
        import build123d as b

        plane = b.Plane(
            origin=(sx, sy, sz),
            z_dir=(dx / length, dy / length, dz / length),
        )
        return plane * b.Cylinder(
            radius=radius,
            height=length,
            align=(b.Align.CENTER, b.Align.CENTER, b.Align.MIN),
        )
    if use_backend == "cadquery":
        import cadquery as cq

        plane = cq.Plane(
            origin=(sx, sy, sz),
            normal=(dx / length, dy / length, dz / length),
        )
        return cq.Workplane(plane).circle(radius).extrude(length).val()
    raise ValueError(f"Unsupported CAD backend {backend!r}")


def _normalize_obstacles(obstacles: dict[str, Any] | list[Any]) -> dict[str, Any]:
    if isinstance(obstacles, dict):
        return obstacles
    return {f"obstacle_{i}": shp for i, shp in enumerate(obstacles)}


def check_clearances(
    parts: dict[str, Any],
    pairs: list[tuple[str, str]] | None = None,
    vol_tol_mm3: float = 0.001,
    min_gap_mm: float = 0.0,
) -> dict:
    """Check static interference (and optional min gap) across installed parts."""
    if not parts:
        raise ValueError("parts must be a non-empty mapping of name -> shape")
    pair_list = (
        list(pairs)
        if pairs is not None
        else list(itertools.combinations(sorted(parts.keys()), 2))
    )
    clashes: list[dict] = []
    tight_gaps: list[dict] = []
    gap_unverified: list[dict] = []

    for a_name, b_name in pair_list:
        sa, sb = parts[a_name], parts[b_name]
        vol = overlap_volume(sa, sb)
        if vol > vol_tol_mm3:
            clashes.append(
                {
                    "pair": [a_name, b_name],
                    "volume_mm3": round(vol, 5),
                }
            )
            continue
        if min_gap_mm > 0.0:
            dist = _min_distance(sa, sb)
            if dist is None:
                gap_unverified.append(
                    {
                        "pair": [a_name, b_name],
                        "required_mm": min_gap_mm,
                        "reason": "Shape backend does not expose distance_to/distToShape",
                    }
                )
            elif dist < min_gap_mm:
                tight_gaps.append(
                    {
                        "pair": [a_name, b_name],
                        "gap_mm": round(dist, 4),
                        "required_mm": min_gap_mm,
                    }
                )

    return {
        "ok": not clashes and not tight_gaps and not gap_unverified,
        "checked_pairs": len(pair_list),
        "clashes": clashes,
        "tight_gaps": tight_gaps,
        "gap_unverified": gap_unverified,
    }


def check_insertion_sweeps(
    obstacles: dict[str, Any] | list[Any],
    sweeps: list[dict],
    vol_tol_mm3: float = 0.001,
    sweep_builder: Callable[..., Any] | None = None,
) -> dict:
    """Verify swept hardware solids can travel from entry to seated pose without collision."""
    obs_map = _normalize_obstacles(obstacles)
    builder = sweep_builder or make_cylinder_sweep
    results: list[dict] = []

    for idx, spec in enumerate(sweeps):
        name = str(spec.get("name") or f"sweep_{idx}")
        if "shape" in spec and spec["shape"] is not None:
            sweep_shape = spec["shape"]
        else:
            sweep_shape = builder(
                spec["start_xyz"], spec["end_xyz"], float(spec["diameter_mm"])
            )
        ignore = set(spec.get("ignore_obstacles") or ())
        hits: list[dict] = []
        max_vol = 0.0
        for obs_name, obs_shape in obs_map.items():
            if obs_name in ignore:
                continue
            vol = overlap_volume(obs_shape, sweep_shape)
            if vol > max_vol:
                max_vol = vol
            if vol > vol_tol_mm3:
                hits.append({"obstacle": obs_name, "volume_mm3": round(vol, 5)})
        results.append(
            {
                "name": name,
                "ok": len(hits) == 0,
                "max_overlap_mm3": round(max_vol, 5),
                "clashes": hits,
            }
        )

    return {
        "ok": all(r["ok"] for r in results),
        "checked_sweeps": len(results),
        "sweeps": results,
    }


def check_tool_access(
    obstacles: dict[str, Any] | list[Any],
    access_specs: list[dict],
    vol_tol_mm3: float = 0.001,
    sweep_builder: Callable[..., Any] | None = None,
) -> dict:
    """Verify screwdriver/hex-key reach along each fastener access axis."""
    sweeps: list[dict] = []
    for idx, spec in enumerate(access_specs):
        name = str(spec.get("name") or f"tool_{idx}")
        ox, oy, oz = (float(v) for v in spec["origin_xyz"])
        ax, ay, az = (float(v) for v in spec["axis_xyz"])
        mag = math.sqrt(ax * ax + ay * ay + az * az)
        if mag <= 1e-9:
            raise ValueError(f"Zero axis vector for tool access {name!r}")
        ux, uy, uz = ax / mag, ay / mag, az / mag
        reach = float(spec["reach_mm"])
        if reach <= 0:
            raise ValueError(f"reach_mm must be positive for {name!r}")
        ignore = list(spec.get("ignore_obstacles") or ())

        sweeps.append(
            {
                "name": f"{name}:shaft",
                "start_xyz": (ox, oy, oz),
                "end_xyz": (ox + ux * reach, oy + uy * reach, oz + uz * reach),
                "diameter_mm": float(spec["shaft_diameter_mm"]),
                "ignore_obstacles": ignore,
            }
        )
        head_d = spec.get("head_diameter_mm")
        head_len = float(spec.get("head_length_mm") or 0.0)
        if head_d and head_len > 0:
            sweeps.append(
                {
                    "name": f"{name}:head",
                    "start_xyz": (ox, oy, oz),
                    "end_xyz": (
                        ox + ux * head_len,
                        oy + uy * head_len,
                        oz + uz * head_len,
                    ),
                    "diameter_mm": float(head_d),
                    "ignore_obstacles": ignore,
                }
            )

    res = check_insertion_sweeps(
        obstacles,
        sweeps,
        vol_tol_mm3=vol_tol_mm3,
        sweep_builder=sweep_builder,
    )
    return {
        "ok": res["ok"],
        "checked_tools": len(access_specs),
        "probes": res["sweeps"],
    }


def check_seating_contacts(
    part_shape: Any,
    contact_probes: list[dict],
    min_overlap_mm3: float = 0.01,
    probe_builder: Callable[..., Any] | None = None,
) -> dict:
    """Confirm required bearing shoulders, screw bosses, or mating lands remain intact."""
    builder = probe_builder or make_cylinder_sweep
    results: list[dict] = []

    for idx, spec in enumerate(contact_probes):
        name = str(spec.get("name") or f"seat_{idx}")
        if "shape" in spec and spec["shape"] is not None:
            probe = spec["shape"]
        else:
            probe = builder(
                spec["start_xyz"], spec["end_xyz"], float(spec["diameter_mm"])
            )
        req = float(spec.get("min_overlap_mm3", min_overlap_mm3))
        vol = overlap_volume(part_shape, probe)
        results.append(
            {
                "name": name,
                "ok": vol >= req,
                "contact_volume_mm3": round(vol, 5),
                "min_required_mm3": req,
            }
        )

    return {
        "ok": all(r["ok"] for r in results),
        "checked_contacts": len(results),
        "contacts": results,
    }


def pack_interface_tests(
    clearance_report: dict,
    seating_report: dict,
    insertion_report: dict | None = None,
    tool_access_report: dict | None = None,
    extra_tests: dict[str, bool] | None = None,
) -> dict[str, bool]:
    """Build the boolean interface_tests map required by assembly_search.compile_study."""
    tests: dict[str, bool] = {
        "clearance": bool(clearance_report["ok"]),
        "seating": bool(seating_report["ok"]),
    }
    if insertion_report is not None:
        tests["insertion"] = bool(insertion_report["ok"])
    if tool_access_report is not None:
        tests["tool_access"] = bool(tool_access_report["ok"])
    if extra_tests:
        for k, v in extra_tests.items():
            tests[str(k)] = bool(v)
    return tests

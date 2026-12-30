"""Compile compatible assembly choices and installed CAD measurements for compete.py."""

import hashlib
import itertools
import json
import math
from pathlib import Path

from assembly_checks import (
    check_clearances,
    check_insertion_sweeps,
    check_seating_contacts,
    check_tool_access,
    pack_interface_tests,
)

__all__ = [
    "catalogue",
    "check_clearances",
    "check_insertion_sweeps",
    "check_seating_contacts",
    "check_tool_access",
    "compile_study",
    "datum_check",
    "digest",
    "pack_interface_tests",
]


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def catalogue(families, coupled=()):
    """Family names map to ordered options. First option is the control."""
    if not families or any(not isinstance(k, str) or not k for k in families):
        raise ValueError("Name every family")
    levels = []
    for options in families.values():
        if (
            not isinstance(options, (list, tuple))
            or len(options) < 2
            or any(not isinstance(x, str) or not x for x in options)
            or len(set(options)) != len(options)
        ):
            raise ValueError("Each family requires unique named alternatives")
        levels.append(range(len(options)))
    if math.prod(map(len, levels)) + len(coupled) > 50000:
        raise ValueError("Reduce the cross product before replay")
    rows = [
        dict(
            id=i,
            choice=dict(zip(families, choice)),
            parts={k: families[k][j] for k, j in zip(families, choice)},
            vector=[int(a == j) for a, level in zip(choice, levels) for j in level[1:]]
            + [0] * len(coupled),
        )
        for i, choice in enumerate(itertools.product(*levels))
    ]

    # A matched set changes both sides of joints. Never cross it with incompatible parts.
    seen = set()
    for j, parts in enumerate(coupled):
        if (
            not isinstance(parts, dict)
            or parts.keys() != families.keys()
            or any(not isinstance(x, str) or not x for x in parts.values())
            or digest(parts) in seen
            or all(parts[k] in families[k] for k in families)
        ):
            raise ValueError(
                "Each coupled option needs one distinct, complete matched set"
            )
        seen.add(digest(parts))
        rows.append(
            dict(
                id=len(rows),
                choice={k: len(v) + j for k, v in families.items()},
                parts={k: parts[k] for k in families},
                vector=[0] * (sum(map(len, levels)) - len(levels))
                + [int(i == j) for i in range(len(coupled))],
            )
        )
    return rows


def datum_check(targets, measured, tolerance_mm):
    """Compare absolute positions, without ICP, recentering or best-fit rotation."""

    def finite(x):
        return type(x) in (int, float) and math.isfinite(x)

    def valid(points):
        return (
            isinstance(points, dict)
            and bool(points)
            and all(
                isinstance(k, str)
                and k
                and isinstance(p, (list, tuple))
                and len(p) == 3
                and all(map(finite, p))
                for k, p in points.items()
            )
            and len(set(map(tuple, points.values()))) == len(points)
        )

    if not valid(targets) or not finite(tolerance_mm) or tolerance_mm < 0:
        raise ValueError("Invalid fixed points or tolerance")
    if not valid(measured) or measured.keys() != targets.keys():
        return False, {}
    offsets = {k: math.dist(p, measured[k]) for k, p in targets.items()}
    return max(offsets.values()) <= tolerance_mm, offsets


def compile_study(
    folder, families, targets, tolerance_mm, plan, evaluate, *, coupled=()
):
    """evaluate(candidate) returns measured centres, interface tests, metrics, artifact hashes."""
    folder = Path(folder)
    candidates = catalogue(families, coupled)
    checks = list(dict.fromkeys([*plan["checks"], "datums_ok", "interfaces_ok"]))
    plan = dict(plan, points=[c["vector"] for c in candidates], checks=checks)
    from contest.engine import check, classify

    check(plan, 2)
    rows = []
    manifest = dict(
        families=families,
        targets=targets,
        tolerance_mm=tolerance_mm,
        candidates=candidates,
    )
    lock = digest(manifest)
    for c in candidates:
        measured, tests, metrics, artifacts = evaluate(
            dict(
                c,
                choice=c["choice"].copy(),
                parts=c["parts"].copy(),
                vector=c["vector"][:],
            )
        )
        ok, offsets = datum_check(targets, measured, tolerance_mm)
        if not artifacts or not all(
            isinstance(h, str)
            and len(h) == 64
            and all(x in "0123456789abcdef" for x in h)
            for h in artifacts.values()
        ):
            raise ValueError("Supply SHA-256 evidence for each assembly")
        if not isinstance(tests, dict) or not {"clearance", "seating"} <= tests.keys():
            raise ValueError("Record clearance and seating checks separately")
        row = dict(
            metrics,
            id=c["id"],
            datums_ok=ok,
            errors_mm=offsets,
            interfaces_ok=all(v is True for v in tests.values()),
            interface_tests=tests,
            artifacts=artifacts,
        )
        row["evidence"] = digest([lock, c, row])
        rows.append(row)
    from compete import validate_row

    for i, row in enumerate(rows):
        validate_row(row, i)
    result = classify(plan, rows[0], rows[0])
    if not result["feasible"]:
        raise ValueError(f"Control failed {result['reasons']}")
    folder.mkdir(parents=True, exist_ok=True)

    def save(name, data):
        path = folder / (name + ".json")
        path.write_text(json.dumps(data, allow_nan=False, indent=2) + "\n")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    save(
        "data",
        dict(
            plan_sha256=save("plan", plan),
            manifest_sha256=save("assemblies", manifest),
            rows=rows,
        ),
    )
    return rows

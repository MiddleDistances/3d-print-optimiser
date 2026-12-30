from __future__ import annotations

import hashlib
import math
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def attr(element: ET.Element, name: str) -> str | None:
    for key, value in element.attrib.items():
        if key == name or key.rsplit("}", 1)[-1] == name:
            return value
    return None


def metadata(element: ET.Element, key: str) -> str | None:
    for node in element:
        if node.tag.rsplit("}", 1)[-1] == "metadata" and attr(node, "key") == key:
            return attr(node, "value")
    return None


def transform(value: str | None) -> tuple[float, ...]:
    if not value:
        return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
    values = tuple(float(item) for item in value.split())
    if len(values) != 12 or not all(math.isfinite(item) for item in values):
        raise ValueError(f"Invalid 3MF transform {value!r}")
    return values


def apply(
    point: tuple[float, float, float], matrix: tuple[float, ...]
) -> tuple[float, float, float]:
    x, y, z = point
    return (
        x * matrix[0] + y * matrix[3] + z * matrix[6] + matrix[9],
        x * matrix[1] + y * matrix[4] + z * matrix[7] + matrix[10],
        x * matrix[2] + y * matrix[5] + z * matrix[8] + matrix[11],
    )


def mesh_from_model(data: bytes) -> dict:
    root = ET.fromstring(data)
    vertices = [
        (float(node.get("x")), float(node.get("y")), float(node.get("z")))
        for node in root.findall(".//{*}vertex")
    ]
    triangles = [
        (int(node.get("v1")), int(node.get("v2")), int(node.get("v3")))
        for node in root.findall(".//{*}triangle")
    ]
    if not vertices or not triangles:
        raise ValueError("3MF object has no vertices or triangles")
    if any(not all(math.isfinite(value) for value in point) for point in vertices):
        raise ValueError("3MF object contains non-finite vertices")
    if any(
        any(index < 0 or index >= len(vertices) for index in face) for face in triangles
    ):
        raise ValueError("3MF object has an out-of-range triangle index")
    degenerate = sum(len(set(face)) != 3 for face in triangles)
    edge_counts: Counter[tuple[int, int]] = Counter()
    for a, b, c in triangles:
        for u, v in ((a, b), (b, c), (c, a)):
            edge_counts[tuple(sorted((u, v)))] += 1
    boundary = sum(count == 1 for count in edge_counts.values())
    nonmanifold = sum(count != 2 for count in edge_counts.values())
    mins = tuple(min(point[index] for point in vertices) for index in range(3))
    maxs = tuple(max(point[index] for point in vertices) for index in range(3))
    return {
        "vertices": vertices,
        "triangles": triangles,
        "triangle_count": len(triangles),
        "bounds_mm": [*mins, *maxs],
        "size_mm": [maxs[i] - mins[i] for i in range(3)],
        "manifold": not degenerate and not nonmanifold,
        "degenerate_triangles": degenerate,
        "boundary_edges": boundary,
        "nonmanifold_edges": nonmanifold,
    }


def model_path(main: ET.Element, object_id: str) -> str:
    for node in main.iter():
        if node.tag.rsplit("}", 1)[-1] != "object" or attr(node, "id") != object_id:
            continue
        for child in node.iter():
            path = attr(child, "path")
            if path:
                return path.lstrip("/")
    raise ValueError(f"Object {object_id} has no 3MF component path")


def _compose_bounds(mesh: dict, component: tuple[float, ...], item: tuple[float, ...]):
    # Transform all eight corners.  The control uses affine rigid transforms,
    # and this avoids assuming that generated objects remain axis aligned.
    lo = mesh["bounds_mm"][:3]
    hi = mesh["bounds_mm"][3:]
    points = [
        (x, y, z)
        for x in (lo[0], hi[0])
        for y in (lo[1], hi[1])
        for z in (lo[2], hi[2])
    ]
    transformed = [apply(apply(point, component), item) for point in points]
    mins = tuple(min(point[i] for point in transformed) for i in range(3))
    maxs = tuple(max(point[i] for point in transformed) for i in range(3))
    return (*mins, *maxs)


def audit_archive(path: Path) -> dict:
    """Audit every configured object copy and its installed bed placement."""

    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        required = {
            "3D/3dmodel.model",
            "3D/_rels/3dmodel.model.rels",
            "Metadata/model_settings.config",
        }
        missing = sorted(required - names)
        if missing:
            raise ValueError(f"{path.name} is missing {missing}")
        config = ET.fromstring(archive.read("Metadata/model_settings.config"))
        main = ET.fromstring(archive.read("3D/3dmodel.model"))
        rels = ET.fromstring(archive.read("3D/_rels/3dmodel.model.rels"))

        configured = []
        models: dict[str, dict] = {}
        for node in config.findall("object"):
            oid = attr(node, "id")
            name = metadata(node, "name") or ""
            number = int(oid)
            if oid is None or number is None:
                raise ValueError(f"Unidentified model-settings object {oid!r} {name!r}")
            if len(node.findall("part")) != 1:
                raise ValueError("Complex components require a dedicated archive check")
            component_path = model_path(main, oid)
            if component_path not in names:
                raise ValueError(f"Object {oid} points to missing {component_path}")
            mesh = models.setdefault(
                component_path, mesh_from_model(archive.read(component_path))
            )
            configured.append(
                {
                    "object_id": oid,
                    "name": name,
                    "part": number,
                    "path": component_path,
                    "mesh": mesh,
                }
            )

        # Every relationship target should resolve.  This catches archives
        # where a removed model was left in the relationship table.
        rel_targets = [attr(node, "Target") for node in rels]
        unresolved = [
            target
            for target in rel_targets
            if target and target.lstrip("/") not in names
        ]
        if unresolved:
            raise ValueError(f"Unresolved 3MF relationships {unresolved}")

        roots = {
            attr(node, "id"): node
            for node in main.findall(".//{*}object")
            if attr(node, "id")
        }
        instances = []
        for item in main.findall(".//{*}item"):
            oid = attr(item, "objectid")
            if oid not in roots:
                raise ValueError(f"Build item references missing object {oid}")
            component = next(
                (node for node in roots[oid].iter() if attr(node, "path")), None
            )
            if component is None:
                raise ValueError(f"Root object {oid} has no component")
            mesh_path = attr(component, "path").lstrip("/")
            mesh = models[mesh_path]
            bounds = _compose_bounds(
                mesh,
                transform(attr(component, "transform")),
                transform(attr(item, "transform")),
            )
            instances.append(
                {
                    "object_id": oid,
                    "part": next(
                        (x["part"] for x in configured if x["object_id"] == oid), None
                    ),
                    "bounds_mm": list(bounds),
                    "mesh_path": mesh_path,
                }
            )
        if len(instances) != len(configured):
            raise ValueError(
                f"Configured objects {len(configured)} do not match build items {len(instances)}"
            )

        overlaps = []
        gaps = []
        for left_index, left in enumerate(instances):
            for right in instances[left_index + 1 :]:
                a, b = left["bounds_mm"], right["bounds_mm"]
                x_overlap = min(a[3], b[3]) - max(a[0], b[0])
                y_overlap = min(a[4], b[4]) - max(a[1], b[1])
                if x_overlap > 1e-6 and y_overlap > 1e-6:
                    overlaps.append(
                        (left["object_id"], right["object_id"], x_overlap, y_overlap)
                    )
                gap_x = max(b[0] - a[3], a[0] - b[3], 0.0)
                gap_y = max(b[1] - a[4], a[1] - b[4], 0.0)
                if not (x_overlap > 1e-6 and y_overlap > 1e-6):
                    gaps.append(math.hypot(gap_x, gap_y))
        if overlaps:
            raise ValueError(f"Installed print objects overlap in XY: {overlaps[:4]}")
        if not instances:
            raise ValueError("3MF has fewer than two placed objects")
        xy_areas = [
            max(0.0, (inst["bounds_mm"][3] - inst["bounds_mm"][0]))
            * max(0.0, (inst["bounds_mm"][4] - inst["bounds_mm"][1]))
            for inst in instances
        ]
        smallest_xy = min(xy_areas)
        largest_xy = max(xy_areas)
        xy_ratio = (
            round(largest_xy / smallest_xy, 2) if smallest_xy > 1e-9 else None
        )
        mixed_scale = (
            len(instances) >= 2
            and smallest_xy < 250.0
            and (smallest_xy <= 1e-9 or (largest_xy / smallest_xy) >= 10.0)
        )
        min_gap = min(gaps, default=None)
        model_parts: dict[str, set[int]] = defaultdict(set)
        for item in configured:
            model_parts[item["path"]].add(item["part"])
        return {
            "archive": str(path),
            "plate_sha256": sha256(path),
            "configured_objects": len(configured),
            "plate_instances": len(instances),
            "parts": dict(sorted(Counter(item["part"] for item in configured).items())),
            "mesh_models": len(models),
            "manifold": all(mesh["manifold"] for mesh in models.values()),
            "mesh_checks": [
                {
                    "path": path,
                    "parts": sorted(model_parts[path]),
                    "triangle_count": mesh["triangle_count"],
                    "size_mm": [round(value, 4) for value in mesh["size_mm"]],
                    "manifold": mesh["manifold"],
                    "boundary_edges": mesh["boundary_edges"],
                    "nonmanifold_edges": mesh["nonmanifold_edges"],
                }
                for path, mesh in sorted(models.items())
            ],
            "min_xy_bbox_gap_mm": round(min_gap, 5) if gaps else None,
            "xy_overlaps": len(overlaps),
            "smallest_xy_area_mm2": round(smallest_xy, 2),
            "largest_xy_area_mm2": round(largest_xy, 2),
            "xy_area_ratio": xy_ratio,
            "mixed_scale_plate": mixed_scale,
        }

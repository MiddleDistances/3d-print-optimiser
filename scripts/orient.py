"""Inspect an STL mesh and rank print orientations before creating a control 3MF.

Pure Python standard library (zero CAD/trimesh dependencies). Evaluates:
- manifoldness (boundary / non-manifold edges, degenerate triangles)
- dimensions, volume, and estimated solid mass
- six canonical build-plate orientations (+Z, -Z, +X, -X, +Y, -Y) by:
  - bed contact area and footprint ratio at Z=0
  - overhang area (> threshold angle from vertical, excluding bed-seated faces)
  - total Z height (layer-count proxy)
  - optional layer-line tension risk against a supplied primary --load-axis
- optional export of a rotated, Z=0-seated binary STL ready for defaults.py
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import struct

# Orthogonal rotation matrices mapping original (x, y, z) -> print-bed (px, py, pz)
# Each has det = +1 (proper rigid rotation, preserves outward triangle winding).
ORIENTATIONS: dict[str, tuple[tuple[int, int, int], ...]] = {
    "+Z": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),      # as-is (top is +Z)
    "-Z": ((1, 0, 0), (0, -1, 0), (0, 0, -1)),    # flipped upside down
    "+X": ((0, 0, -1), (0, 1, 0), (1, 0, 0)),     # original +X points up (+Z)
    "-X": ((0, 0, 1), (0, 1, 0), (-1, 0, 0)),     # original -X points up (+Z)
    "+Y": ((1, 0, 0), (0, 0, -1), (0, 1, 0)),     # original +Y points up (+Z)
    "-Y": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),     # original -Y points up (+Z)
}

AXIS_VECTORS = {
    "X": (1.0, 0.0, 0.0),
    "Y": (0.0, 1.0, 0.0),
    "Z": (0.0, 0.0, 1.0),
}


def read_stl(
    path: Path,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Read binary or ASCII STL into deduplicated (vertices, triangles)."""
    raw = Path(path).read_bytes()
    is_binary = False
    if len(raw) >= 84:
        tri_count = struct.unpack_from("<I", raw, 80)[0]
        if 84 + tri_count * 50 == len(raw):
            is_binary = True

    verts: list[tuple[float, float, float]] = []
    vmap: dict[tuple[float, float, float], int] = {}
    tris: list[tuple[int, int, int]] = []

    def add_v(x: float, y: float, z: float) -> int:
        key = (round(x, 6), round(y, 6), round(z, 6))
        idx = vmap.get(key)
        if idx is None:
            idx = len(verts)
            vmap[key] = idx
            verts.append((x, y, z))
        return idx

    if is_binary:
        tri_count = struct.unpack_from("<I", raw, 80)[0]
        offset = 84
        for _ in range(tri_count):
            _, _, _, x1, y1, z1, x2, y2, z2, x3, y3, z3, _ = struct.unpack_from(
                "<12fH", raw, offset
            )
            offset += 50
            tris.append((add_v(x1, y1, z1), add_v(x2, y2, z2), add_v(x3, y3, z3)))
    else:
        text = raw.decode("utf-8", errors="replace")
        cur: list[int] = []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("vertex "):
                parts = s.split()
                cur.append(add_v(float(parts[1]), float(parts[2]), float(parts[3])))
                if len(cur) == 3:
                    tris.append((cur[0], cur[1], cur[2]))
                    cur = []
    if not verts or not tris:
        raise ValueError(f"Empty or unreadable STL: {path}")
    return verts, tris


def _rotate_point(
    pt: tuple[float, float, float], mat: tuple[tuple[int, int, int], ...]
) -> tuple[float, float, float]:
    x, y, z = pt
    return (
        mat[0][0] * x + mat[0][1] * y + mat[0][2] * z,
        mat[1][0] * x + mat[1][1] * y + mat[1][2] * z,
        mat[2][0] * x + mat[2][1] * y + mat[2][2] * z,
    )


def _mesh_health(
    verts: list[tuple[float, float, float]],
    tris: list[tuple[int, int, int]],
    density_g_cm3: float = 1.26,
) -> dict:
    degenerate = 0
    edge_counts: Counter[tuple[int, int]] = Counter()
    signed_vol6 = 0.0
    surface_area = 0.0

    for a, b, c in tris:
        if len({a, b, c}) != 3:
            degenerate += 1
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            edge_counts[tuple(sorted((u, v)))] += 1
        p1, p2, p3 = verts[a], verts[b], verts[c]
        ux, uy, uz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
        vx, vy, vz = p3[0] - p1[0], p3[1] - p1[1], p3[2] - p1[2]
        cx = uy * vz - uz * vy
        cy = uz * vx - ux * vz
        cz = ux * vy - uy * vx
        area = 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
        if area <= 1e-10:
            degenerate += 1
        surface_area += area
        signed_vol6 += (
            p1[0] * (p2[1] * p3[2] - p2[2] * p3[1])
            + p1[1] * (p2[2] * p3[0] - p2[0] * p3[2])
            + p1[2] * (p2[0] * p3[1] - p2[1] * p3[0])
        )

    boundary = sum(c == 1 for c in edge_counts.values())
    nonmanifold = sum(c != 2 for c in edge_counts.values())
    xs = [p[0] for p in verts]
    ys = [p[1] for p in verts]
    zs = [p[2] for p in verts]
    size = [
        round(max(xs) - min(xs), 3),
        round(max(ys) - min(ys), 3),
        round(max(zs) - min(zs), 3),
    ]
    vol_mm3 = abs(signed_vol6) / 6.0
    solid_grams = vol_mm3 * density_g_cm3 / 1000.0
    return {
        "vertices": len(verts),
        "triangles": len(tris),
        "manifold": degenerate == 0 and nonmanifold == 0,
        "degenerate_triangles": degenerate,
        "boundary_edges": boundary,
        "nonmanifold_edges": nonmanifold,
        "size_mm": size,
        "surface_area_mm2": round(surface_area, 2),
        "volume_mm3": round(vol_mm3, 2),
        "estimated_solid_pla_g": round(solid_grams, 2),
    }


def _evaluate_orientation(
    name: str,
    mat: tuple[tuple[int, int, int], ...],
    verts: list[tuple[float, float, float]],
    tris: list[tuple[int, int, int]],
    overhang_deg: float,
    load_axis: str | None,
) -> dict:
    rverts = [_rotate_point(v, mat) for v in verts]
    min_x = min(p[0] for p in rverts)
    max_x = max(p[0] for p in rverts)
    min_y = min(p[1] for p in rverts)
    max_y = max(p[1] for p in rverts)
    min_z = min(p[2] for p in rverts)
    max_z = max(p[2] for p in rverts)

    height_mm = max_z - min_z
    bbox_xy_mm2 = max((max_x - min_x) * (max_y - min_y), 1e-9)
    z_bed_tol = 0.15
    # A face tilted `overhang_deg` from vertical has downward normal nz = -sin(overhang_deg)
    # (nz = 0 is vertical wall = 0 deg; nz = -1 is flat horizontal roof = 90 deg;
    #  nz = -sin(45°) = -0.7071 is a 45° overhang from vertical).
    nz_threshold = -math.sin(math.radians(overhang_deg))
    steep_threshold = -math.sin(math.radians(60.0))

    bed_contact_mm2 = 0.0
    overhang_mm2 = 0.0
    steep_overhang_mm2 = 0.0
    near_bed_planes: dict[float, float] = {}

    for a, b, c in tris:
        p1, p2, p3 = rverts[a], rverts[b], rverts[c]
        ux, uy, uz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
        vx, vy, vz = p3[0] - p1[0], p3[1] - p1[1], p3[2] - p1[2]
        cx = uy * vz - uz * vy
        cy = uz * vx - ux * vz
        cz = ux * vy - uy * vx
        mag = math.sqrt(cx * cx + cy * cy + cz * cz)
        if mag <= 1e-10:
            continue
        area = 0.5 * mag
        nz = cz / mag
        if nz >= -0.05:
            continue

        z_max_tri = max(p1[2], p2[2], p3[2]) - min_z
        if z_max_tri <= z_bed_tol and nz <= -0.95:
            bed_contact_mm2 += area
        else:
            if z_bed_tol < z_max_tri <= 1.0 and nz <= -0.95:
                plane_z = round(round(z_max_tri / 0.05) * 0.05, 2)
                near_bed_planes[plane_z] = near_bed_planes.get(plane_z, 0.0) + area
            if nz < nz_threshold:
                overhang_mm2 += area
                if nz < steep_threshold:
                    steep_overhang_mm2 += area

    standoff_warning = None
    if near_bed_planes:
        plane_z, hidden_area = max(near_bed_planes.items(), key=lambda kv: kv[1])
        if hidden_area >= max(bed_contact_mm2 * 2.0, 200.0):
            gain = (
                round(hidden_area / bed_contact_mm2, 1)
                if bed_contact_mm2 > 0.0
                else None
            )
            gain_label = f"{gain:.1f}x" if gain is not None else "unbounded"
            standoff_warning = {
                "plane_z_mm": round(plane_z, 3),
                "hidden_area_mm2": round(hidden_area, 2),
                "current_bed_contact_mm2": round(bed_contact_mm2, 2),
                "gain_factor": gain,
                "detail": (
                    f"Flat face ({hidden_area:.1f} mm²) sits {plane_z:.2f} mm above Z=0, "
                    f"limiting bed contact to {bed_contact_mm2:.1f} mm² ({gain_label} loss); "
                    "check for micro-protrusions or standoff bosses lifting the part off the bed."
                ),
            }

    contact_ratio = min(bed_contact_mm2 / bbox_xy_mm2, 1.0)
    stability_ratio = (
        math.sqrt(max(bed_contact_mm2, 0.0)) / max(height_mm, 1e-6)
    )

    layer_tension_risk = "untested"
    if load_axis:
        lv = _rotate_point(AXIS_VECTORS[load_axis.upper()], mat)
        z_align = abs(lv[2])
        if z_align >= 0.7:
            layer_tension_risk = "high"
        elif z_align >= 0.35:
            layer_tension_risk = "medium"
        else:
            layer_tension_risk = "low"

    # Transparent comparative penalty (lower is better):
    # penalize high layer tension heavily when a load axis is declared,
    # then unsupported overhang area, tiny bed contact, and excessive height.
    risk_penalty = 1e6 if layer_tension_risk == "high" else 0.0
    contact_penalty = 200.0 if bed_contact_mm2 < 25.0 else 0.0
    score = round(
        risk_penalty + overhang_mm2 * 2.0 + height_mm * 0.5 + contact_penalty - min(bed_contact_mm2, 500.0) * 0.05,
        2,
    )

    return {
        "orientation": name,
        "size_mm": [
            round(max_x - min_x, 3),
            round(max_y - min_y, 3),
            round(height_mm, 3),
        ],
        "height_mm": round(height_mm, 3),
        "bed_contact_mm2": round(bed_contact_mm2, 2),
        "bed_contact_ratio": round(contact_ratio, 4),
        "stability_ratio": round(stability_ratio, 3),
        "overhang_area_mm2": round(overhang_mm2, 2),
        "steep_overhang_mm2": round(steep_overhang_mm2, 2),
        "layer_tension_risk": layer_tension_risk,
        "standoff_warning": standoff_warning,
        "rank_penalty": score,
    }


def analyze_stl(
    stl_path: Path,
    overhang_deg: float = 45.0,
    load_axis: str | None = None,
    density_g_cm3: float = 1.26,
) -> dict:
    """Inspect STL mesh integrity and rank the 6 canonical build-plate orientations."""
    if load_axis is not None and load_axis.upper() not in AXIS_VECTORS:
        raise ValueError("load_axis must be X, Y, or Z")
    verts, tris = read_stl(stl_path)
    health = _mesh_health(verts, tris, density_g_cm3=density_g_cm3)
    candidates = [
        _evaluate_orientation(name, mat, verts, tris, overhang_deg, load_axis)
        for name, mat in ORIENTATIONS.items()
    ]
    ranked = sorted(
        candidates,
        key=lambda c: (
            c["rank_penalty"],
            c["overhang_area_mm2"],
            c["height_mm"],
            -c["bed_contact_mm2"],
        ),
    )
    return {
        "input": str(stl_path),
        "overhang_threshold_deg": overhang_deg,
        "load_axis": load_axis.upper() if load_axis else None,
        "mesh": health,
        "recommended": ranked[0]["orientation"],
        "orientations": ranked,
        "note": "Geometric screening only. Verify critical fits, cosmetics, and supports in Gate 1 Bambu Studio slicing before printing.",
    }


def export_oriented_stl(
    src_stl: Path, dst_stl: Path, orientation: str
) -> dict:
    """Rotate src_stl into orientation, seat at Z=0 centered in XY, and write binary STL."""
    key = orientation.strip().upper()
    if key not in ORIENTATIONS:
        raise ValueError(f"Unknown orientation {orientation!r}; use {sorted(ORIENTATIONS)}")
    verts, tris = read_stl(src_stl)
    mat = ORIENTATIONS[key]
    rverts = [_rotate_point(v, mat) for v in verts]
    min_x = min(p[0] for p in rverts)
    max_x = max(p[0] for p in rverts)
    min_y = min(p[1] for p in rverts)
    max_y = max(p[1] for p in rverts)
    min_z = min(p[2] for p in rverts)
    cx, cy = 0.5 * (min_x + max_x), 0.5 * (min_y + max_y)
    seated = [(x - cx, y - cy, z - min_z) for x, y, z in rverts]

    hdr = f"3d-print-optimiser oriented={key}".encode("ascii")[:80].ljust(80, b" ")
    buf = bytearray(hdr)
    buf.extend(struct.pack("<I", len(tris)))
    for a, b, c in tris:
        v1, v2, v3 = seated[a], seated[b], seated[c]
        ux, uy, uz = v2[0] - v1[0], v2[1] - v1[1], v2[2] - v1[2]
        vx, vy, vz = v3[0] - v1[0], v3[1] - v1[1], v3[2] - v1[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        mag = math.sqrt(nx * nx + ny * ny + nz * nz)
        if mag > 1e-12:
            nx, ny, nz = nx / mag, ny / mag, nz / mag
        else:
            nx, ny, nz = 0.0, 0.0, 0.0
        buf.extend(
            struct.pack(
                "<12fH",
                nx,
                ny,
                nz,
                v1[0],
                v1[1],
                v1[2],
                v2[0],
                v2[1],
                v2[2],
                v3[0],
                v3[1],
                v3[2],
                0,
            )
        )
    out = Path(dst_stl)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(buf))
    return {
        "output": str(out),
        "orientation": key,
        "triangles": len(tris),
        "size_mm": [
            round(max_x - min_x, 3),
            round(max_y - min_y, 3),
            round(max(p[2] for p in seated), 3),
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("stl", type=Path, help="Input binary or ASCII STL file")
    ap.add_argument(
        "--overhang-deg",
        type=float,
        default=45.0,
        help="Overhang threshold in degrees from vertical (default: 45)",
    )
    ap.add_argument(
        "--load-axis",
        choices=("X", "Y", "Z", "x", "y", "z"),
        default=None,
        help="Primary tensile/bending load axis in original STL coordinates",
    )
    ap.add_argument(
        "--export-stl",
        type=Path,
        default=None,
        help="Optional output path to save the rotated, Z=0-seated binary STL",
    )
    ap.add_argument(
        "--orientation",
        default=None,
        help="Orientation to export (+Z, -Z, +X, -X, +Y, -Y); defaults to top-ranked",
    )
    args = ap.parse_args()
    report = analyze_stl(
        args.stl,
        overhang_deg=args.overhang_deg,
        load_axis=args.load_axis,
    )
    if args.export_stl is not None:
        chosen = args.orientation or report["recommended"]
        report["exported"] = export_oriented_stl(args.stl, args.export_stl, chosen)
    print(json.dumps(report, indent=2))
    return 0 if report["mesh"]["manifold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

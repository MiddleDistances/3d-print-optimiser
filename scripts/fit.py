"""Tolerance, fit allowances, and printable calibration coupon generator.

Separates nominal hardware geometry (e.g. a 22.0 mm 608 bearing OD) from printed
CAD allowances (e.g. 22.16 mm snug housing bore in PLA on a 0.4 mm nozzle),
applies observed print-history.jsonl overrides when present, and generates
watertight binary STL fit-test coupons using only the Python standard library.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import struct

import history as history_mod

HERE = Path(__file__).resolve().parent
DATA_PATH = HERE.parent / "references/fit-allowances.json"
INTERNAL_HOLE_KINDS = frozenset(
    {"bearing", "fastener", "screw", "insert", "heat_set_insert", "bore", "hole"}
)


def polyhole_diameter(target_mm: float, segments: int) -> float:
    """Nophead polyhole scaling so an N-gon inscribed circle clears target_mm."""
    if isinstance(segments, bool) or not isinstance(segments, int) or segments < 3:
        raise ValueError("segments must be an integer >= 3")
    if not math.isfinite(target_mm) or target_mm <= 0.0:
        raise ValueError("target_mm must be a positive finite number")
    return target_mm / math.cos(math.pi / segments)


def wall_gauges(profile: dict, max_lines: int = 6) -> dict:
    """Estimate packed widths in mm. Use resolved scalar Bambu process values."""
    if not 1 <= max_lines <= 100:
        raise ValueError("Expected 1 to 100 lines")

    def mm(key):
        raw = profile.get(key)
        if isinstance(raw, list) and len(raw) == 1:
            raw = raw[0]
        try:
            val = float(raw)
        except (ValueError, TypeError):
            raise ValueError(
                f"Resolve {key} to a single width or height in mm"
            ) from None
        if not math.isfinite(val) or val <= 0:
            raise ValueError(f"Expected positive, resolved {key} in mm")
        return val

    def series(outer, inner, height):
        if height > min(outer, inner):
            raise ValueError("Bead height exceeds width in the rounded bead model")
        overlap = height * (1 - math.pi / 4)
        return [outer] + [
            round(2 * outer + (n - 2) * inner - (n - 1) * overlap, 5)
            for n in range(2, max_lines + 1)
        ]

    first = mm("initial_layer_line_width")
    return {
        "lines": list(range(1, max_lines + 1)),
        "wall_mm": series(
            mm("outer_wall_line_width"), mm("inner_wall_line_width"), mm("layer_height")
        ),
        "first_layer_mm": series(first, first, mm("initial_layer_print_height")),
        "basis": "Estimated free wall, one outer line each side. Verify actual toolpaths and local overrides.",
    }


def load_table(path: Path = DATA_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _history_lookup(
    history_path: Path | None,
    keys: list[str],
    printer: str | None = None,
    nozzle_mm: float | None = None,
    filament: str | None = None,
) -> dict | None:
    if not history_path or not Path(history_path).is_file():
        return None
    summary = history_mod.summarize_history(
        Path(history_path), printer=printer, nozzle_mm=nozzle_mm, filament=filament
    )
    offsets = summary.get("fit_offsets_mm") or {}
    for key in keys:
        k = key.strip().lower()
        if k in offsets:
            return {
                "key": k,
                "offset_mm": offsets[k]["median_offset_mm"],
                "samples": offsets[k]["samples"],
                "confidence": summary["confidence"],
            }
    return None


def design_feature(
    kind: str,
    size: str | float,
    fit: str = "snug",
    orientation: str = "vertical",
    material: str = "PLA",
    nozzle_mm: float = 0.4,
    history_path: Path | None = None,
    printer: str | None = None,
    filament: str | None = None,
    segments: int | None = None,
) -> dict:
    """Compute recommended printed CAD dimension for a nominal hardware feature."""
    table = load_table()
    mat_key = material.strip().upper()
    if mat_key not in table["materials"]:
        raise ValueError(
            f"Unsupported material {material!r}; known: {sorted(table['materials'])}"
        )
    if orientation not in table["orientation_adjustments"]:
        raise ValueError("orientation must be 'vertical' or 'horizontal'")
    if nozzle_mm <= 0:
        raise ValueError("nozzle_mm must be positive")

    mat = table["materials"][mat_key]
    orient = table["orientation_adjustments"][orientation]
    nozzle_scale = (nozzle_mm - 0.4) * 0.25  # larger nozzles slightly expand extrusion width
    kind_low = kind.strip().lower()

    extra_info: dict = {}
    history_keys: list[str] = []

    if kind_low == "bearing":
        code = str(size).strip().upper()
        if code not in table["bearings"]:
            raise ValueError(
                f"Unknown bearing {size!r}; known: {sorted(table['bearings'])}"
            )
        if fit not in table["bearing_housing_offsets_mm"]:
            raise ValueError(
                f"Bearing fit must be one of {sorted(table['bearing_housing_offsets_mm'])}"
            )
        b = table["bearings"][code]
        nominal = float(b["od_mm"])
        base_offset = float(table["bearing_housing_offsets_mm"][fit])
        allowance = base_offset + mat["bore_extra_mm"] + orient["bore_extra_mm"] + nozzle_scale
        extra_info = {
            "bearing": b,
            "min_wall_mm": round(max(1.6, nozzle_mm * 4.0), 2),
            "retention_note": "Add an axial shoulder/lip or fastener retention; do not rely on press fit alone in PLA under load or warmth.",
        }
        history_keys = [
            f"bearing:{code.lower()}:{fit}",
            f"bearing_{code.lower()}_{fit}",
            f"bore:{nominal:.1f}:{fit}",
        ]
    elif kind_low in ("fastener", "screw"):
        code = str(size).strip().upper()
        if code not in table["fasteners"]:
            raise ValueError(
                f"Unknown fastener {size!r}; known: {sorted(table['fasteners'])}"
            )
        f = table["fasteners"][code]
        nominal = float(f["nominal_mm"])
        mode_map = {
            "close": "clearance_close_mm",
            "snug": "clearance_close_mm",
            "standard": "clearance_standard_mm",
            "clearance": "clearance_standard_mm",
            "slip": "clearance_standard_mm",
            "loose": "clearance_loose_mm",
            "tap": "plastic_tap_mm",
            "press": "plastic_tap_mm",
            "counterbore": "shcs_cbore_od_mm",
            "nut": "hex_nut_pocket_af_mm",
        }
        if fit not in mode_map:
            raise ValueError(
                f"Fastener fit {fit!r} not in {sorted(mode_map)}"
            )
        target_base = float(f[mode_map[fit]])
        if fit == "counterbore":
            nominal = float(f["shcs_head_od_mm"])
        elif fit == "nut":
            nominal = float(f["hex_nut_af_mm"])
        allowance = (target_base - nominal) + mat["bore_extra_mm"] + orient["bore_extra_mm"] + nozzle_scale
        extra_info = {
            "fastener": f,
            "min_wall_mm": round(max(1.6, nozzle_mm * 4.0), 2),
        }
        history_keys = [
            f"fastener:{code.lower()}:{fit}",
            f"{code.lower()}_{fit}",
        ]
    elif kind_low in ("insert", "heat_set_insert"):
        code = str(size).strip().upper()
        if code not in table["heat_set_inserts"]:
            raise ValueError(
                f"Unknown insert {size!r}; known: {sorted(table['heat_set_inserts'])}"
            )
        ins = table["heat_set_inserts"][code]
        nominal = float(ins["nominal_od_mm"])
        base_id = float(ins["hole_id_mm"])
        allowance = (base_id - nominal) + mat["bore_extra_mm"] + orient["bore_extra_mm"]
        extra_info = {
            "insert": ins,
            "min_depth_mm": ins["min_depth_mm"],
            "min_boss_od_mm": ins["min_boss_od_mm"],
            "min_wall_mm": round((ins["min_boss_od_mm"] - ins["hole_id_mm"]) / 2.0, 2),
        }
        history_keys = [f"insert:{code.lower()}", f"{code.lower()}_insert"]
    elif kind_low in ("bore", "hole"):
        nominal = float(size)
        if nominal <= 0:
            raise ValueError("Bore diameter must be positive")
        if fit not in table["generic_fits_mm"]["bore"]:
            raise ValueError(
                f"Bore fit must be one of {sorted(table['generic_fits_mm']['bore'])}"
            )
        allowance = (
            float(table["generic_fits_mm"]["bore"][fit])
            + mat["bore_extra_mm"]
            + orient["bore_extra_mm"]
            + nozzle_scale
        )
        history_keys = [f"bore:{nominal:.1f}:{fit}", f"bore:{fit}"]
    elif kind_low in ("shaft", "peg"):
        nominal = float(size)
        if nominal <= 0:
            raise ValueError("Shaft diameter must be positive")
        if fit not in table["generic_fits_mm"]["shaft"]:
            raise ValueError(
                f"Shaft fit must be one of {sorted(table['generic_fits_mm']['shaft'])}"
            )
        allowance = float(table["generic_fits_mm"]["shaft"][fit]) + mat["shaft_extra_mm"] - nozzle_scale
        history_keys = [f"shaft:{nominal:.1f}:{fit}", f"shaft:{fit}"]
    else:
        raise ValueError(
            "kind must be one of: bearing, fastener, insert, bore, shaft"
        )

    oriented_keys = [f"{k}:{orientation}" for k in history_keys]
    hist = _history_lookup(
        history_path,
        oriented_keys,
        printer=printer,
        nozzle_mm=nozzle_mm,
        filament=filament or mat_key,
    )
    oriented_match = hist is not None
    if hist is None:
        hist = _history_lookup(
            history_path,
            history_keys,
            printer=printer,
            nozzle_mm=nozzle_mm,
            filament=filament or mat_key,
        )
    basis = "published_default"
    if hist is not None:
        orient_extra = (
            float(orient["bore_extra_mm"])
            if not oriented_match and kind_low not in ("shaft", "peg")
            else 0.0
        )
        allowance = float(hist["offset_mm"]) + orient_extra
        if orient_extra:
            hist = dict(hist, orientation_extra_mm=orient_extra)
        basis = "observed_history"

    pre_polyhole = round(nominal + allowance, 3)
    printed = pre_polyhole
    polyhole_info: dict = {}
    if segments is not None:
        scaled_raw = polyhole_diameter(nominal + allowance, segments)
        if kind_low in INTERNAL_HOLE_KINDS:
            printed = round(scaled_raw, 3)
            polyhole_info = {
                "polyhole_segments": segments,
                "pre_polyhole_mm": pre_polyhole,
                "polyhole_extra_mm": round(printed - pre_polyhole, 3),
            }
        else:
            polyhole_info = {
                "polyhole_segments": segments,
                "pre_polyhole_mm": pre_polyhole,
                "polyhole_extra_mm": 0.0,
            }
    return {
        "kind": kind_low,
        "size": str(size),
        "fit": fit,
        "orientation": orientation,
        "material": mat_key,
        "nozzle_mm": nozzle_mm,
        "nominal_mm": round(nominal, 3),
        "allowance_mm": round(allowance, 3),
        "printed_mm": printed,
        "basis": basis,
        "history_override": hist,
        "elephant_foot_chamfer_mm": mat["elephant_foot_chamfer_mm"],
        "recommended_profile": orient["recommended_profile"],
        **polyhole_info,
        **extra_info,
    }


def check_fit(
    cad_mm: float,
    kind: str,
    size: str | float,
    fit: str = "snug",
    orientation: str = "vertical",
    material: str = "PLA",
    nozzle_mm: float = 0.4,
    tolerance_band_mm: float = 0.08,
    history_path: Path | None = None,
    printer: str | None = None,
    filament: str | None = None,
    segments: int | None = None,
) -> dict:
    """Audit whether a CAD dimension includes an appropriate printed fit allowance."""
    rec = design_feature(
        kind=kind,
        size=size,
        fit=fit,
        orientation=orientation,
        material=material,
        nozzle_mm=nozzle_mm,
        history_path=history_path,
        printer=printer,
        filament=filament,
        segments=segments,
    )
    delta = round(float(cad_mm) - rec["printed_mm"], 3)
    is_external = rec["kind"] in ("shaft", "peg")
    nominal_trap = (
        abs(float(cad_mm) - rec["nominal_mm"]) <= 0.03
        and (
            (is_external and rec["allowance_mm"] < -0.05)
            or (
                rec["kind"] in ("bearing", "bore", "hole", "fastener", "screw")
                and rec["allowance_mm"] > 0.05
            )
        )
    )
    # Positive fit_error means looser fit; negative means tighter fit.
    # For internal bores larger CAD is looser (+delta); for external shafts larger CAD is tighter (-delta).
    fit_error = -delta if is_external else delta
    if nominal_trap:
        status = "fail_nominal_equals_cad"
        note = (
            f"CAD dimension {cad_mm:.3f} mm matches nominal hardware {rec['nominal_mm']:.3f} mm "
            f"with no printed allowance (recommended {rec['printed_mm']:.3f} mm)"
        )
    elif abs(fit_error) <= tolerance_band_mm:
        status = "pass"
        note = f"CAD dimension {cad_mm:.3f} mm is within ±{tolerance_band_mm:.2f} mm of recommended {rec['printed_mm']:.3f} mm"
    elif fit_error < -tolerance_band_mm:
        status = "tight_risk"
        note = f"CAD dimension {cad_mm:.3f} mm is {abs(fit_error):.3f} mm tighter than recommended {rec['printed_mm']:.3f} mm"
    else:
        status = "loose_risk"
        note = f"CAD dimension {cad_mm:.3f} mm is {abs(fit_error):.3f} mm looser than recommended {rec['printed_mm']:.3f} mm"

    return {
        "ok": status == "pass",
        "status": status,
        "cad_mm": round(float(cad_mm), 3),
        "delta_from_recommended_mm": delta,
        "note": note,
        "recommendation": rec,
    }


def _square_perimeter_points(
    x0: float, y0: float, w: float, m: int
) -> list[tuple[float, float]]:
    """Return m CCW points around square [x0, x0+w] x [y0, y0+w] starting at right-mid."""
    if m % 8 != 0:
        raise ValueError("m must be divisible by 8")
    q = m // 4
    h = m // 8
    pts: list[tuple[float, float]] = []
    # Right edge: y from w/2 -> w (h steps)
    for i in range(h):
        t = i / h
        pts.append((x0 + w, y0 + 0.5 * w + 0.5 * w * t))
    # Top edge: x from w -> 0 (q steps)
    for i in range(q):
        t = i / q
        pts.append((x0 + w * (1.0 - t), y0 + w))
    # Left edge: y from w -> 0 (q steps)
    for i in range(q):
        t = i / q
        pts.append((x0, y0 + w * (1.0 - t)))
    # Bottom edge: x from 0 -> w (q steps)
    for i in range(q):
        t = i / q
        pts.append((x0 + w * t, y0))
    # Right edge lower half: y from 0 -> w/2 (h steps)
    for i in range(h):
        t = i / h
        pts.append((x0 + w, y0 + 0.5 * w * t))
    assert len(pts) == m
    return pts


def _circle_points(
    cx: float, cy: float, r: float, m: int
) -> list[tuple[float, float]]:
    """Return m CCW points on circle starting at angle 0 (right-mid)."""
    return [
        (
            cx + r * math.cos(2.0 * math.pi * i / m),
            cy + r * math.sin(2.0 * math.pi * i / m),
        )
        for i in range(m)
    ]


def _write_binary_stl(
    path: Path, triangles: list[tuple[tuple[float, float, float], ...]], header_text: str
) -> None:
    hdr = header_text.encode("ascii", errors="ignore")[:80].ljust(80, b" ")
    buf = bytearray(hdr)
    buf.extend(struct.pack("<I", len(triangles)))
    for v1, v2, v3 in triangles:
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
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(buf))


def generate_coupon(
    out_stl: Path,
    nominal_mm: float,
    feature_kind: str = "bore",
    offsets_mm: list[float] | tuple[float, ...] | None = None,
    height_mm: float = 6.0,
    segments: int = 64,
) -> dict:
    """Generate a watertight stepped bore or peg calibration coupon as binary STL."""
    if nominal_mm <= 1.0 or height_mm <= 1.0:
        raise ValueError("nominal_mm and height_mm must be > 1.0 mm")
    if segments < 16 or segments % 8 != 0:
        raise ValueError("segments must be >= 16 and divisible by 8")
    fk = feature_kind.strip().lower()
    if fk not in ("bore", "shaft"):
        raise ValueError("feature_kind must be 'bore' or 'shaft'")

    if offsets_mm is None:
        offsets = (
            [0.00, 0.10, 0.16, 0.22, 0.30]
            if fk == "bore"
            else [0.00, -0.08, -0.15, -0.22, -0.30]
        )
    else:
        offsets = [float(x) for x in offsets_mm]
    if not offsets:
        raise ValueError("Provide at least one offset")

    diameters = [round(nominal_mm + off, 4) for off in offsets]
    if any(d <= 0.8 for d in diameters):
        raise ValueError("All coupon feature diameters must be > 0.8 mm")

    tile_w = round(max(max(diameters) + 6.0, 12.0), 3)
    m = segments
    q = m // 4
    h = m // 8
    n = len(diameters)
    tris: list[tuple[tuple[float, float, float], ...]] = []

    def p3(pt: tuple[float, float], z: float) -> tuple[float, float, float]:
        return (round(pt[0], 6), round(pt[1], 6), round(z, 6))

    if fk == "bore":
        z0, z1 = 0.0, float(height_mm)
        for idx, diam in enumerate(diameters):
            x0 = idx * tile_w
            cx, cy = x0 + 0.5 * tile_w, 0.5 * tile_w
            r = 0.5 * diam
            outer = _square_perimeter_points(x0, 0.0, tile_w, m)
            inner = _circle_points(cx, cy, r, m)

            for i in range(m):
                j = (i + 1) % m
                o0, o1 = outer[i], outer[j]
                c0, c1 = inner[i], inner[j]
                # Top annular face (+Z): o0 -> o1 -> c1 -> c0
                tris.append((p3(o0, z1), p3(o1, z1), p3(c1, z1)))
                tris.append((p3(o0, z1), p3(c1, z1), p3(c0, z1)))
                # Bottom annular face (-Z): o0 -> c0 -> c1 -> o1
                tris.append((p3(o0, z0), p3(c0, z0), p3(c1, z0)))
                tris.append((p3(o0, z0), p3(c1, z0), p3(o1, z0)))
                # Inner cylindrical bore wall (inward toward center):
                # As i->j goes CCW, (c0,z0)->(c0,z1)->(c1,z1) faces inward!
                tris.append((p3(c0, z0), p3(c0, z1), p3(c1, z1)))
                tris.append((p3(c0, z0), p3(c1, z1), p3(c1, z0)))

            # Outer boundary vertical walls (skip internal seams between tiles)
            def add_wall_range(indices: range) -> None:
                for i in indices:
                    j = (i + 1) % m
                    o0, o1 = outer[i], outer[j]
                    # Outward normal on CCW outer loop: (o0,z0)->(o1,z0)->(o1,z1)
                    tris.append((p3(o0, z0), p3(o1, z0), p3(o1, z1)))
                    tris.append((p3(o0, z0), p3(o1, z1), p3(o0, z1)))

            # Top edge (y = W): indices h .. h+q-1
            add_wall_range(range(h, h + q))
            # Bottom edge (y = 0): indices h+2q .. h+3q-1
            add_wall_range(range(h + 2 * q, h + 3 * q))
            # Left edge (x = 0): tile 0 only, indices h+q .. h+2q-1
            if idx == 0:
                add_wall_range(range(h + q, h + 2 * q))
            # Right edge (x = n*W): last tile only, indices 0..h-1 and h+3q..m-1
            if idx == n - 1:
                add_wall_range(range(0, h))
                add_wall_range(range(h + 3 * q, m))
    else:
        base_z = 2.4
        top_z = base_z + float(height_mm)
        for idx, diam in enumerate(diameters):
            x0 = idx * tile_w
            cx, cy = x0 + 0.5 * tile_w, 0.5 * tile_w
            r = 0.5 * diam
            outer = _square_perimeter_points(x0, 0.0, tile_w, m)
            inner = _circle_points(cx, cy, r, m)
            center_bot = (round(cx, 6), round(cy, 6), 0.0)
            center_top = (round(cx, 6), round(cy, 6), round(top_z, 6))

            for i in range(m):
                j = (i + 1) % m
                o0, o1 = outer[i], outer[j]
                c0, c1 = inner[i], inner[j]
                # Baseplate top annular face (+Z) at base_z
                tris.append((p3(o0, base_z), p3(o1, base_z), p3(c1, base_z)))
                tris.append((p3(o0, base_z), p3(c1, base_z), p3(c0, base_z)))
                # Baseplate bottom face (-Z) at 0.0: fan from tile center to outer perimeter
                tris.append((center_bot, p3(o1, 0.0), p3(o0, 0.0)))
                # Peg cylinder outer wall (outward from center): (c0,base)->(c1,base)->(c1,top)
                tris.append((p3(c0, base_z), p3(c1, base_z), p3(c1, top_z)))
                tris.append((p3(c0, base_z), p3(c1, top_z), p3(c0, top_z)))
                # Peg top cap (+Z) at top_z
                tris.append((center_top, p3(c0, top_z), p3(c1, top_z)))

            def add_base_wall(indices: range) -> None:
                for i in indices:
                    j = (i + 1) % m
                    o0, o1 = outer[i], outer[j]
                    tris.append((p3(o0, 0.0), p3(o1, 0.0), p3(o1, base_z)))
                    tris.append((p3(o0, 0.0), p3(o1, base_z), p3(o0, base_z)))

            add_base_wall(range(h, h + q))
            add_base_wall(range(h + 2 * q, h + 3 * q))
            if idx == 0:
                add_base_wall(range(h + q, h + 2 * q))
            if idx == n - 1:
                add_base_wall(range(0, h))
                add_base_wall(range(h + 3 * q, m))

    out_path = Path(out_stl)
    _write_binary_stl(
        out_path,
        tris,
        f"3d-print-optimiser {fk} fit coupon nominal={nominal_mm}mm",
    )
    manifest = {
        "stl": str(out_path),
        "feature_kind": fk,
        "nominal_mm": nominal_mm,
        "tile_width_mm": tile_w,
        "strip_size_mm": [
            round(n * tile_w, 3),
            tile_w,
            round(height_mm if fk == "bore" else height_mm + 2.4, 3),
        ],
        "triangle_count": len(tris),
        "steps": [
            {
                "index": idx + 1,
                "center_xy_mm": [round(idx * tile_w + 0.5 * tile_w, 3), round(0.5 * tile_w, 3)],
                "offset_mm": off,
                "diameter_mm": diam,
            }
            for idx, (off, diam) in enumerate(zip(offsets, diameters))
        ],
    }
    manifest_path = out_path.with_suffix(".coupon.json")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    manifest["manifest"] = str(manifest_path)
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_des = sub.add_parser("design", help="Recommend printed CAD dimension for hardware")
    p_des.add_argument("kind", choices=("bearing", "fastener", "insert", "bore", "shaft"))
    p_des.add_argument("size", help="Catalog code (e.g. 608, M3) or diameter in mm")
    p_des.add_argument("--fit", default="snug")
    p_des.add_argument("--orientation", default="vertical", choices=("vertical", "horizontal"))
    p_des.add_argument("--material", default="PLA")
    p_des.add_argument("--nozzle", type=float, default=0.4)
    p_des.add_argument("--history", type=Path, default=None)
    p_des.add_argument("--printer", default=None)
    p_des.add_argument("--filament", default=None)
    p_des.add_argument(
        "--segments",
        type=int,
        default=None,
        help="Polygon facet count for Nophead polyhole correction (D / cos(pi / N))",
    )

    p_chk = sub.add_parser("check", help="Check whether a CAD dimension has proper print allowance")
    p_chk.add_argument("cad_mm", type=float)
    p_chk.add_argument("kind", choices=("bearing", "fastener", "insert", "bore", "shaft"))
    p_chk.add_argument("size")
    p_chk.add_argument("--fit", default="snug")
    p_chk.add_argument("--orientation", default="vertical", choices=("vertical", "horizontal"))
    p_chk.add_argument("--material", default="PLA")
    p_chk.add_argument("--nozzle", type=float, default=0.4)
    p_chk.add_argument("--band", type=float, default=0.08)
    p_chk.add_argument("--history", type=Path, default=None)
    p_chk.add_argument("--printer", default=None)
    p_chk.add_argument("--filament", default=None)
    p_chk.add_argument(
        "--segments",
        type=int,
        default=None,
        help="Polygon facet count for Nophead polyhole correction (D / cos(pi / N))",
    )

    p_cpn = sub.add_parser("coupon", help="Generate a fast printable stepped calibration STL")
    p_cpn.add_argument("out_stl", type=Path)
    p_cpn.add_argument("--nominal", type=float, required=True)
    p_cpn.add_argument("--kind", default="bore", choices=("bore", "shaft"))
    p_cpn.add_argument("--offsets", type=float, nargs="+", default=None)
    p_cpn.add_argument("--height", type=float, default=6.0)

    gauges = sub.add_parser("wall-gauges", help="Estimate printable wall widths for a resolved Bambu profile")
    gauges.add_argument("profile", type=Path, help="Editable 3MF or resolved process JSON")
    gauges.add_argument("--max-lines", type=int, default=6)
    args = ap.parse_args()
    if args.cmd == "wall-gauges":
        import zipfile

        if args.profile.suffix.lower() == ".3mf":
            with zipfile.ZipFile(args.profile) as z:
                cfg = json.loads(z.read("Metadata/project_settings.config"))
        else:
            cfg = json.loads(args.profile.read_text(encoding="utf-8"))
        try:
            print(json.dumps(wall_gauges(cfg, args.max_lines), indent=2))
        except ValueError as exc:
            ap.error(str(exc))
        return 0
    if args.cmd == "design":
        res = design_feature(
            kind=args.kind,
            size=args.size,
            fit=args.fit,
            orientation=args.orientation,
            material=args.material,
            nozzle_mm=args.nozzle,
            history_path=args.history,
            printer=args.printer,
            filament=args.filament,
            segments=args.segments,
        )
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "check":
        res = check_fit(
            cad_mm=args.cad_mm,
            kind=args.kind,
            size=args.size,
            fit=args.fit,
            orientation=args.orientation,
            material=args.material,
            nozzle_mm=args.nozzle,
            tolerance_band_mm=args.band,
            history_path=args.history,
            printer=args.printer,
            filament=args.filament,
            segments=args.segments,
        )
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    if args.cmd == "coupon":
        res = generate_coupon(
            out_stl=args.out_stl,
            nominal_mm=args.nominal,
            feature_kind=args.kind,
            offsets_mm=args.offsets,
            height_mm=args.height,
        )
        print(json.dumps(res, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

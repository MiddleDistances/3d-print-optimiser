"""Deterministic G-code printability diagnostics for Gate 1 Bambu Studio slices.

Pure standard library so Gate 1 screening stays dependency-free. Inspects actual
sliced extrusions for:
- unsupported overhang/roof spans (including lightning-infill ceiling gaps)
- bridge spans and endpoint anchorage
- single-perimeter weak bands and CAD-vs-G-code dimensional/feature loss
- trapped supports enclosed horizontally and capped top/bottom
- vertically aligned outer-wall seam columns
- first-layer bed contact ratio and long-span warping risk
"""

from __future__ import annotations

import argparse
from collections import Counter, deque
import json
import math
from pathlib import Path
import re

from arcs import points

_NUM_RE = re.compile(r"([XYZE])([-0-9.]+)")
_CFG_RE = re.compile(r"^;\s*([a-zA-Z0-9_]+)\s*=\s*(.+?)\s*$")

SUPPORT_FEATURES = frozenset(
    {"support", "support interface", "support transition"}
)
AUX_FEATURES = frozenset({"custom", "brim", "skirt", "prime tower", "wipe tower"})
CROSSING_INFILL_PATTERNS = frozenset(
    {"grid", "triangles", "cubic", "tri-hexagon", "stars"}
)

DEFAULT_THRESHOLDS = {
    "unintended_unsupported_warn_mm": 5.0,
    "unintended_unsupported_fail_mm": 12.0,
    "bridge_warn_mm": 25.0,
    "bridge_fail_mm": 45.0,
    "unanchored_bridge_min_mm": 2.0,
    "cad_xy_loss_warn_mm": 1.2,
    "cad_z_loss_warn_mm": 0.6,
    "low_bed_contact_ratio": 0.15,
    "low_bed_contact_min_height_mm": 15.0,
    "warp_span_warn_mm": 160.0,
    "seam_align_min_layers": 10,
    "seam_align_min_fraction": 0.45,
}


def _classify_feature(name: str) -> str:
    low = name.strip().lower()
    if low in SUPPORT_FEATURES or low.startswith("support"):
        return "support"
    if low in AUX_FEATURES or "tower" in low or low in ("brim", "skirt"):
        return "aux"
    if "bridge" in low:
        return "bridge"
    if "overhang" in low:
        return "overhang"
    if low == "outer wall":
        return "outer_wall"
    if low == "inner wall":
        return "inner_wall"
    return "part"


def _sample_cells(
    x0: float, y0: float, x1: float, y1: float, cell_mm: float
) -> list[tuple[int, int]]:
    dist = math.hypot(x1 - x0, y1 - y0)
    steps = max(1, int(math.ceil(dist / max(cell_mm * 0.5, 0.2))))
    cells: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for i in range(steps + 1):
        t = i / steps
        c = (
            int(math.floor((x0 + (x1 - x0) * t) / cell_mm)),
            int(math.floor((y0 + (y1 - y0) * t) / cell_mm)),
        )
        if c not in seen:
            seen.add(c)
            cells.append(c)
    return cells


def _is_supported(
    x: float,
    y: float,
    prev_cells: set[tuple[int, int]],
    cell_mm: float,
    radius_cells: int = 1,
) -> bool:
    cx = int(math.floor(x / cell_mm))
    cy = int(math.floor(y / cell_mm))
    for dx in range(-radius_cells, radius_cells + 1):
        for dy in range(-radius_cells, radius_cells + 1):
            if (cx + dx, cy + dy) in prev_cells:
                return True
    return False


def _parse_layers(gcode_path: Path) -> tuple[list[dict], dict]:
    """Stream G-code into per-layer extrusion records."""
    layers: list[dict] = []
    cur: dict | None = None
    header_cfg: dict[str, str] = {}

    bead = None
    feature = "Custom"
    x = y = z = 0.0
    z_height = 0.0
    first_deposit = None
    layer_h = 0.20
    abs_e = False
    e_pos = 0.0
    just_traveled = True
    filament_changes = 0
    active_tool: str | None = None

    def start_layer(z_val: float, lh: float) -> dict:
        entry = {
            "index": len(layers),
            "z_mm": z_val,
            "layer_height_mm": lh,
            "part_segs": [],
            "contact": [],
            "support_segs": [],
            "seams": [],
            "outer_wall_mm": 0.0,
            "inner_wall_mm": 0.0,
        }
        layers.append(entry)
        return entry

    with gcode_path.open("r", encoding="utf-8", errors="replace") as stream:
        for raw_line in stream:
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith(";"):
                if line.startswith("; CHANGE_LAYER"):
                    cur = start_layer(z_height, layer_h)
                    just_traveled = True
                elif line.startswith("; Z_HEIGHT:"):
                    try:
                        z_height = float(line.split(":", 1)[1].strip())
                    except ValueError:
                        pass
                    if cur is not None:
                        cur["z_mm"] = z_height
                elif line.startswith("; LAYER_HEIGHT:"):
                    try:
                        layer_h = float(line.split(":", 1)[1].strip())
                    except ValueError:
                        pass
                    if cur is not None:
                        cur["layer_height_mm"] = layer_h
                elif line.startswith("; LINE_WIDTH:"):
                    bead = _parse_float(line.split(":", 1)[1], 0)
                    if not 0 < bead < 10:
                        bead = None
                elif line.startswith("; FEATURE:"):
                    feature = line.split(":", 1)[1].strip()
                    just_traveled = True
                else:
                    m = _CFG_RE.match(line)
                    if m and m.group(1) in (
                        "line_width",
                        "outer_wall_line_width",
                        "initial_layer_line_width",
                        "wall_generator",
                        "layer_height",
                        "initial_layer_print_height",
                        "wall_loops",
                        "sparse_infill_pattern",
                        "sparse_infill_density",
                        "sparse_infill_speed",
                        "filament_max_volumetric_speed",
                        "elefant_foot_compensation",
                        "enable_support",
                    ):
                        header_cfg[m.group(1)] = m.group(2).strip('"')
                continue

            code = line.split(";", 1)[0].strip()
            if not code:
                continue
            if code.startswith("M82"):
                abs_e = True
                continue
            if code.startswith("M83"):
                abs_e = False
                continue
            if code.startswith("G92 "):
                for ax, val in _NUM_RE.findall(code):
                    if ax == "E":
                        e_pos = float(val)
                continue
            if (
                code.startswith("T")
                and len(code) > 1
                and code[1:].split()[0].isdigit()
            ):
                tok = code.split()[0]
                if int(tok[1:]) < 64:
                    if active_tool is not None and tok != active_tool:
                        filament_changes += 1
                    active_tool = tok
                continue

            if not code.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
                continue

            nx, ny, nz = x, y, z
            de = 0.0
            moved_xy = False
            for ax, val in _NUM_RE.findall(code):
                v = float(val)
                if ax == "X":
                    nx = v
                    moved_xy = True
                elif ax == "Y":
                    ny = v
                    moved_xy = True
                elif ax == "Z":
                    nz = v
                elif ax == "E":
                    if abs_e:
                        de = v - e_pos
                        e_pos = v
                    else:
                        de = v

            if nz > z_height + 1e-4 and cur is None and de > 0:
                z_height = nz
                cur = start_layer(z_height, layer_h)

            if de > 0.0 and moved_xy:
                if cur is None:
                    cur = start_layer(nz if nz > 0 else layer_h, layer_h)
                cat = _classify_feature(feature)
                if cat != "aux":
                    if code.startswith(("G2 ", "G3 ")):
                        pts = [(x, y)] + points(code, x, y, nx, ny)
                        sub_segs = list(zip(pts, pts[1:]))
                    else:
                        sub_segs = [((x, y), (nx, ny))]

                    if cat == "outer_wall" and just_traveled:
                        cur["seams"].append((x, y))

                    for (sx0, sy0), (sx1, sy1) in sub_segs:
                        seg_len = math.hypot(sx1 - sx0, sy1 - sy0)
                        if seg_len <= 1e-6:
                            continue
                        if first_deposit is None:
                            first_deposit = cur
                        widths = "support_widths" if cat == "support" else "part_widths"
                        cur.setdefault(widths, []).append(bead)
                        if cat == "support":
                            cur["support_segs"].append((sx0, sy0, sx1, sy1, feature))
                        else:
                            cur["part_height_mm"] = layer_h
                            if cur is first_deposit:
                                cur["contact"].append((sx0, sy0, sx1, sy1, bead))
                            cur["part_segs"].append(
                                (sx0, sy0, sx1, sy1, feature, cat, seg_len)
                            )
                            if cat == "outer_wall":
                                cur["outer_wall_mm"] += seg_len
                            elif cat == "inner_wall":
                                cur["inner_wall_mm"] += seg_len
                just_traveled = False
            elif moved_xy and de <= 0.0:
                just_traveled = True

            x, y, z = nx, ny, nz

    # Drop empty layers (e.g. start-gcode CHANGE_LAYER before first extrusion)
    non_empty = [ly for ly in layers if ly["part_segs"] or ly["support_segs"]]
    for idx, ly in enumerate(non_empty):
        ly["index"] = idx
    meta = {
        "header_cfg": header_cfg,
        "filament_changes": filament_changes,
    }
    return non_empty, meta


def _parse_float(value: str | None, default: float) -> float:
    if not value:
        return default
    token = value.split(",")[0].split(";")[0].strip()
    if not token or "%" in token:
        return default
    try:
        val = float(token)
    except ValueError:
        return default
    return val if math.isfinite(val) else default


def _open_support_direction(layer, cell, pitch):
    """Prove a clear lateral ray for every support stroke crossing a shared cell.

    Bound whole strokes by rectangles enlarged by both bead radii. Require a
    common exit to infinity in this plane. Unknown widths preserve the warning.
    """
    parts, supports = layer["part_segs"], layer["support_segs"]
    pw, sw = layer.get("part_widths", []), layer.get("support_widths", [])
    if len(pw) != len(parts) or len(sw) != len(supports):
        return None
    x, y = (c * pitch for c in cell)
    # 0 degrees is +X. Intersect swept rectangles using the slab test.
    exits = set(range(0, 360, 15))

    def interval(lo, hi, speed):
        if abs(speed) < 1e-9:
            return (-math.inf, math.inf) if lo <= 0 <= hi else (math.inf, -math.inf)
        return sorted((lo / speed, hi / speed))

    found = False
    for (a, b, c, d, *_), width in zip(supports, sw):
        left, right = sorted((a, c))
        low, high = sorted((b, d))
        if right < x or left > x + pitch or high < y or low > y + pitch:
            continue
        found = True
        if not width:
            return None
        for (e, f, g, h, *_), other in zip(parts, pw):
            if not other:
                return None
            pad = (width + other) * 0.5
            x0, x1 = min(e, g) - pad, max(e, g) + pad
            y0, y1 = min(f, h) - pad, max(f, h) + pad
            for angle in tuple(exits):
                theta = math.radians(angle)
                tx0, tx1 = interval(x0 - right, x1 - left, math.cos(theta))
                ty0, ty1 = interval(y0 - high, y1 - low, math.sin(theta))
                if max(tx0, ty0, 0) <= min(tx1, ty1):
                    exits.discard(angle)
            if not exits:
                return None
    return min(exits) if found else None


def _analyze_trapped_supports(layers: list[dict], coarse_mm: float) -> dict:
    """Detect support cells enclosed horizontally by part walls and capped vertically."""
    if not layers:
        return {
            "support_layers": 0,
            "horizontally_enclosed_layers": [],
            "trapped_support_layers": [],
            "trapped_support_cells": 0,
        }

    part_grids: list[set[tuple[int, int]]] = []
    sup_grids: list[set[tuple[int, int]]] = []
    all_x: list[int] = []
    all_y: list[int] = []

    for ly in layers:
        pg: set[tuple[int, int]] = set()
        sg: set[tuple[int, int]] = set()
        for x0, y0, x1, y1, *_ in ly["part_segs"]:
            for c in _sample_cells(x0, y0, x1, y1, coarse_mm):
                pg.add(c)
        for x0, y0, x1, y1, _ in ly["support_segs"]:
            for c in _sample_cells(x0, y0, x1, y1, coarse_mm):
                sg.add(c)
        part_grids.append(pg)
        sup_grids.append(sg)
        for cx, cy in pg | sg:
            all_x.append(cx)
            all_y.append(cy)

    support_layer_indices = [i for i, sg in enumerate(sup_grids) if sg]
    if not support_layer_indices or not all_x:
        return {
            "support_layers": 0,
            "horizontally_enclosed_layers": [],
            "trapped_support_layers": [],
            "trapped_support_cells": 0,
        }

    min_x, max_x = min(all_x) - 1, max(all_x) + 1
    min_y, max_y = min(all_y) - 1, max(all_y) + 1

    def exterior_reachable(blocked: set[tuple[int, int]]) -> set[tuple[int, int]]:
        start = (min_x, min_y)
        visited = {start}
        q = deque([start])
        while q:
            cx, cy = q.popleft()
            for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                if (
                    min_x <= nx <= max_x
                    and min_y <= ny <= max_y
                    and (nx, ny) not in visited
                    and (nx, ny) not in blocked
                ):
                    visited.add((nx, ny))
                    q.append((nx, ny))
        return visited

    horizontally_enclosed_layers: list[int] = []
    trapped_layers: list[int] = []
    trapped_cells = 0
    open_cells = []

    for idx in support_layer_indices:
        sg = sup_grids[idx]
        reachable = exterior_reachable(part_grids[idx])
        enclosed = [cell for cell in sg if cell not in reachable]
        # Bed-side contacts have no floor below. Retain the vertical
        # removal advisory without ray tracing hundreds of base strokes.
        shared = set(enclosed) & part_grids[idx] if idx > 0 else set()
        for cell in sorted(shared):
            direction = _open_support_direction(layers[idx], cell, coarse_mm)
            if direction is not None:
                open_cells.append(
                    dict(layer=idx, cell=list(cell), direction_deg=direction)
                )
                enclosed.remove(cell)
        if not enclosed:
            continue
        horizontally_enclosed_layers.append(idx)

        layer_trapped = 0
        for cell in enclosed:
            capped_above = any(
                cell in part_grids[k] for k in range(idx + 1, len(layers))
            )
            capped_below = any(cell in part_grids[k] for k in range(0, idx))
            if capped_above and capped_below:
                layer_trapped += 1
        if layer_trapped > 0:
            trapped_layers.append(idx)
            trapped_cells += layer_trapped

    return {
        "support_layers": len(support_layer_indices),
        "horizontally_enclosed_layers": horizontally_enclosed_layers,
        "trapped_support_layers": trapped_layers,
        "trapped_support_cells": trapped_cells,
        "open_shared_cells": open_cells,
    }


def _point_seg_dist(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    vx, vy = bx - ax, by - ay
    l2 = vx * vx + vy * vy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _analyze_first_transition(
    layers: list[dict], w0: float, w1: float
) -> dict | None:
    """Check Layer 1 → Layer 2 outer-wall lateral shift and bead overlap."""
    part_layers = [ly for ly in layers if ly["part_segs"]]
    if len(part_layers) < 2:
        return None
    l0, l1 = part_layers[0], part_layers[1]
    if not any(seg[5] == "outer_wall" for seg in l0["part_segs"]):
        return None
    l1_outer = [seg for seg in l1["part_segs"] if seg[5] == "outer_wall"]
    if not l1_outer:
        return None

    max_radius = 2.5
    grid: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
    for x0, y0, x1, y1, *_ in l0["part_segs"]:
        cxmin = int(math.floor(min(x0, x1) / max_radius))
        cxmax = int(math.floor(max(x0, x1) / max_radius))
        cymin = int(math.floor(min(y0, y1) / max_radius))
        cymax = int(math.floor(max(y0, y1) / max_radius))
        seg_xy = (x0, y0, x1, y1)
        for cx in range(cxmin, cxmax + 1):
            for cy in range(cymin, cymax + 1):
                grid.setdefault((cx, cy), []).append(seg_xy)

    nominal_overlap = 0.5 * (w0 + w1)
    max_shift = 0.0
    min_overlap: float | None = None
    undercut_mm = 0.0
    sampled = False

    for x0, y0, x1, y1, _, _, seg_len in l1_outer:
        n_sub = max(1, int(math.ceil(seg_len / 0.5)))
        sub_len = seg_len / n_sub
        for s_i in range(n_sub):
            tm = (s_i + 0.5) / n_sub
            mx = x0 + (x1 - x0) * tm
            my = y0 + (y1 - y0) * tm
            cx = int(math.floor(mx / max_radius))
            cy = int(math.floor(my / max_radius))
            best = math.inf
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for ax, ay, bx, by in grid.get((cx + dx, cy + dy), ()):
                        d = _point_seg_dist(mx, my, ax, ay, bx, by)
                        if d < best:
                            best = d
            if best > max_radius:
                continue
            sampled = True
            if best > max_shift:
                max_shift = best
            overlap = nominal_overlap - best
            if min_overlap is None or overlap < min_overlap:
                min_overlap = overlap
            if best > 0.05 and overlap < 0.05:
                undercut_mm += sub_len

    if not sampled or min_overlap is None:
        return None
    return {
        "max_shift_mm": round(max_shift, 3),
        "min_overlap_mm": round(min_overlap, 3),
        "undercut_mm": round(undercut_mm, 2),
    }


def first_layer_islands(segments, width, height):
    """Estimate contact on a fine grid. No travel, brims, supports or later layers."""
    if not (math.isfinite(width) and width > 0 and 0 < height <= width):
        raise ValueError(
            "Need a positive resolved first-layer width and compatible height"
        )
    pitch = width / 4
    cells = set()
    for x, y, a, b, bead in segments:
        # Stamp rounded paths at subcell spacing, using tagged widths where available.
        radius = (bead or width) / (2 * pitch)
        steps = max(1, math.ceil(math.hypot(a - x, b - y) * 2 / pitch))
        for i in range(steps + 1):
            u = (x + (a - x) * i / steps) / pitch - 0.5
            v = (y + (b - y) * i / steps) / pitch - 0.5
            for j in range(math.ceil(v - radius), math.floor(v + radius) + 1):
                dx = math.sqrt(max(0, radius**2 - (j - v) ** 2))
                cells.update(
                    (k, j) for k in range(math.ceil(u - dx), math.floor(u + dx) + 1)
                )
    rows = []
    while cells:
        todo = [cells.pop()]
        group = set(todo)
        while todo:
            x, y = todo.pop()
            for c in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if c in cells:
                    cells.remove(c)
                    group.add(c)
                    todo.append(c)
        xs, ys = zip(*group)
        bounds = (min(xs), min(ys), max(xs) + 1, max(ys) + 1)
        # Shortest sustained axis-aligned chord. Require a run spanning three
        # nominal beads so that a single rounded corner cannot set the minimum.
        narrow = min(bounds[2] - bounds[0], bounds[3] - bounds[1])
        at = None
        for dx, dy in ((1, 0), (0, 1)):
            runs = {}
            for x, y in group:
                if (x - dx, y - dy) in group:
                    continue
                n = 1
                while (x + dx * n, y + dy * n) in group:
                    n += 1
                runs[x, y] = n
            for (x, y), n in runs.items():
                if (
                    n >= narrow
                    or (x - dy, y - dx) in runs
                    and runs[x - dy, y - dx] == n
                ):
                    continue
                if all(runs.get((x + dy * k, y + dx * k)) == n for k in range(1, 12)):
                    narrow = n
                    at = [round((x + 0.5) * pitch, 3), round((y + 0.5) * pitch, 3)]
        span = narrow * pitch
        overlap = height * (1 - math.pi / 4)
        count = max(1, round((span - overlap) / (width - overlap)))
        rows.append(
            dict(
                area_mm2=round(len(group) * pitch**2, 3),
                bounds_mm=[round(q * pitch, 3) for q in bounds],
                min_width_mm=round(span, 3),
                estimated_lines=count,
                narrow_start_mm=at,
            )
        )
    return sorted(rows, key=lambda r: r["bounds_mm"])


def analyze_gcode(
    gcode_path: Path,
    cad_size_mm: tuple[float, float, float] | list[float] | None = None,
    line_width_mm: float | None = None,
    thresholds: dict[str, float] | None = None,
) -> dict:
    """Run deterministic printability diagnostics on a Bambu Studio G-code file."""
    cfg = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        cfg.update(thresholds)

    layers, meta = _parse_layers(Path(gcode_path))
    if not layers:
        raise ValueError(f"No extruded layers found in {gcode_path}")

    lw = (
        float(line_width_mm)
        if line_width_mm is not None
        else _parse_float(meta["header_cfg"].get("line_width"), 0.42)
    )
    cell_mm = max(lw, 0.45)

    # Bounding box & layer-0 footprint
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    all_xy_cells: set[tuple[int, int]] = set()
    layer0_xy_cells: set[tuple[int, int]] = set()
    layer0_xs: list[float] = []
    layer0_ys: list[float] = []

    # Unsupported & bridge tracking
    total_part_mm = 0.0
    unsupported_mm = 0.0
    unintended_unsupported_mm = 0.0
    max_unsupported_span_mm = 0.0
    max_unintended_span_mm = 0.0
    unsupported_hotspots: list[dict] = []

    bridge_spans: list[dict] = []
    unanchored_bridges: list[dict] = []

    # Wall continuity & seams
    wall_layers = 0
    single_perimeter_layers: list[int] = []
    seam_columns: Counter[tuple[int, int]] = Counter()

    # Independent support layers can occur between consecutive model layers.
    recent = deque()

    def continues(start, end, x, y, dx, dy):
        if end is None or math.hypot(x - end[0], y - end[1]) > 1e-4:
            return False
        ax, ay = x - start[0], y - start[1]
        return ax * dx + ay * dy >= 0.98 * math.hypot(ax, ay) * math.hypot(dx, dy)

    for idx, ly in enumerate(layers):
        z_mm = ly["z_mm"]
        base = z_mm - ly.get("part_height_mm", ly["layer_height_mm"])
        if ly["part_segs"]:
            while recent and recent[0][0] < base - 0.001:
                recent.popleft()
        prev_support_cells = set().union(
            *(cells for z, cells in recent if base - 0.001 <= z < z_mm)
        )
        if ly["part_segs"]:
            zs.append(z_mm)
            if ly["outer_wall_mm"] > 0.0:
                wall_layers += 1
                if ly["inner_wall_mm"] <= 1e-6:
                    single_perimeter_layers.append(idx)

        layer_seam_bins = {
            (int(round(sx)), int(round(sy))) for sx, sy in ly["seams"]
        }
        for b in layer_seam_bins:
            seam_columns[b] += 1

        cur_support_cells: set[tuple[int, int]] = set()
        for sx0, sy0, sx1, sy1, _ in ly["support_segs"]:
            for c in _sample_cells(sx0, sy0, sx1, sy1, cell_mm):
                cur_support_cells.add(c)

        # Track contiguous unsupported runs and bridge polylines on this layer
        run_len = 0.0
        run_feat = ""
        run_cat = ""
        run_start: tuple[float, float] | None = None
        run_end: tuple[float, float] | None = None

        bridge_len = 0.0
        bridge_start: tuple[float, float] | None = None
        bridge_end: tuple[float, float] | None = None

        def flush_unsupported() -> None:
            nonlocal run_len, run_feat, run_cat, run_start, run_end
            nonlocal max_unsupported_span_mm, max_unintended_span_mm
            if run_len <= 1e-6:
                return
            if run_len > max_unsupported_span_mm:
                max_unsupported_span_mm = run_len
            is_unintended = run_cat not in ("bridge", "overhang")
            if is_unintended and run_len > max_unintended_span_mm:
                max_unintended_span_mm = run_len
            if run_len >= 2.0:
                unsupported_hotspots.append(
                    {
                        "layer": idx,
                        "z_mm": round(z_mm, 3),
                        "feature": run_feat,
                        "unintended": is_unintended,
                        "span_mm": round(run_len, 2),
                        "start_xy": [round(run_start[0], 2), round(run_start[1], 2)]
                        if run_start
                        else None,
                        "end_xy": [round(run_end[0], 2), round(run_end[1], 2)]
                        if run_end
                        else None,
                    }
                )
            run_len = 0.0
            run_feat = ""
            run_cat = ""
            run_start = None
            run_end = None

        def flush_bridge() -> None:
            nonlocal bridge_len, bridge_start, bridge_end
            if bridge_len <= 1e-6 or bridge_start is None or bridge_end is None:
                bridge_len = 0.0
                bridge_start = None
                bridge_end = None
                return
            anch_a = idx == 0 or _is_supported(
                bridge_start[0], bridge_start[1], prev_support_cells, cell_mm, 1
            )
            anch_b = idx == 0 or _is_supported(
                bridge_end[0], bridge_end[1], prev_support_cells, cell_mm, 1
            )
            rec = {
                "layer": idx,
                "z_mm": round(z_mm, 3),
                "span_mm": round(bridge_len, 2),
                "anchored_start": anch_a,
                "anchored_end": anch_b,
                "anchored": anch_a and anch_b,
            }
            bridge_spans.append(rec)
            if not rec["anchored"] and bridge_len >= cfg["unanchored_bridge_min_mm"]:
                unanchored_bridges.append(rec)
            bridge_len = 0.0
            bridge_start = None
            bridge_end = None

        for x0, y0, x1, y1, feat, cat, seg_len in ly["part_segs"]:
            total_part_mm += seg_len
            xs.extend((x0, x1))
            ys.extend((y0, y1))
            seg_cells = _sample_cells(x0, y0, x1, y1, cell_mm)
            for c in seg_cells:
                cur_support_cells.add(c)
                all_xy_cells.add(c)
                if idx == 0:
                    layer0_xy_cells.add(c)
            if idx == 0:
                layer0_xs.extend((x0, x1))
                layer0_ys.extend((y0, y1))

            # Bridge continuity tracking
            if cat == "bridge":
                if (
                    bridge_end is not None
                    and not continues(bridge_start, bridge_end, x0, y0, x1-x0, y1-y0)
                ):
                    flush_bridge()
                if bridge_start is None:
                    bridge_start = (x0, y0)
                bridge_len += seg_len
                bridge_end = (x1, y1)
            else:
                flush_bridge()

            # Layer-to-layer support check (layer 0 sits on the build plate)
            if idx > 0:
                # Sample along the segment to detect unsupported sub-spans
                n_sub = max(1, int(math.ceil(seg_len / cell_mm)))
                sub_len = seg_len / n_sub
                for s_i in range(n_sub):
                    t0 = s_i / n_sub
                    t1 = (s_i + 1) / n_sub
                    tm = 0.5 * (t0 + t1)
                    mx = x0 + (x1 - x0) * tm
                    my = y0 + (y1 - y0) * tm
                    supported = _is_supported(
                        mx, my, prev_support_cells, cell_mm, radius_cells=1
                    )
                    if not supported:
                        unsupported_mm += sub_len
                        if cat not in ("bridge", "overhang"):
                            unintended_unsupported_mm += sub_len
                        sx = x0 + (x1 - x0) * t0
                        sy = y0 + (y1 - y0) * t0
                        ex = x0 + (x1 - x0) * t1
                        ey = y0 + (y1 - y0) * t1
                        contiguous = (
                            run_end is not None
                            and run_feat == feat
                            and continues(run_start, run_end, sx, sy, ex-sx, ey-sy)
                        )
                        if not contiguous:
                            flush_unsupported()
                            run_feat = feat
                            run_cat = cat
                            run_start = (sx, sy)
                        run_len += sub_len
                        run_end = (ex, ey)
                    else:
                        flush_unsupported()

        flush_unsupported()
        flush_bridge()
        recent.append((z_mm, cur_support_cells))

    # Bounds and CAD comparison
    gcode_size_mm = [
        round((max(xs) - min(xs)) + lw, 3) if xs else 0.0,
        round((max(ys) - min(ys)) + lw, 3) if ys else 0.0,
        round(max(zs), 3) if zs else 0.0,
    ]
    cad_delta_mm = None
    if cad_size_mm is not None:
        cad_delta_mm = [
            round(gcode_size_mm[i] - float(cad_size_mm[i]), 3) for i in range(3)
        ]

    # Adhesion / warp metrics
    bed_ratio = (
        round(len(layer0_xy_cells) / len(all_xy_cells), 4) if all_xy_cells else 0.0
    )
    l0_span_x = (max(layer0_xs) - min(layer0_xs) + lw) if layer0_xs else 0.0
    l0_span_y = (max(layer0_ys) - min(layer0_ys) + lw) if layer0_ys else 0.0
    first_layer_max_dim_mm = round(max(l0_span_x, l0_span_y), 2)

    # Seam clustering
    if seam_columns:
        top_seam_bin, max_seam_layers = seam_columns.most_common(1)[0]
    else:
        top_seam_bin, max_seam_layers = None, 0
    seam_fraction = round(max_seam_layers / wall_layers, 3) if wall_layers else 0.0

    # Trapped supports
    trapped = _analyze_trapped_supports(layers, coarse_mm=max(lw * 3.5, 1.5))

    # Build flags
    flags: list[dict] = []
    if max_unintended_span_mm >= cfg["unintended_unsupported_fail_mm"]:
        flags.append(
            {
                "code": "unsupported_roof_or_wall",
                "severity": "fail",
                "detail": f"Max unintended unsupported span {max_unintended_span_mm:.2f} mm exceeds {cfg['unintended_unsupported_fail_mm']:.1f} mm",
            }
        )
    elif max_unintended_span_mm >= cfg["unintended_unsupported_warn_mm"]:
        flags.append(
            {
                "code": "unsupported_roof_or_wall",
                "severity": "warning",
                "detail": f"Max unintended unsupported span {max_unintended_span_mm:.2f} mm exceeds {cfg['unintended_unsupported_warn_mm']:.1f} mm",
            }
        )

    max_bridge_mm = max((b["span_mm"] for b in bridge_spans), default=0.0)
    if max_bridge_mm >= cfg["bridge_fail_mm"]:
        flags.append(
            {
                "code": "long_bridge",
                "severity": "fail",
                "detail": f"Max bridge span {max_bridge_mm:.2f} mm exceeds {cfg['bridge_fail_mm']:.1f} mm",
            }
        )
    elif max_bridge_mm >= cfg["bridge_warn_mm"]:
        flags.append(
            {
                "code": "long_bridge",
                "severity": "warning",
                "detail": f"Max bridge span {max_bridge_mm:.2f} mm exceeds {cfg['bridge_warn_mm']:.1f} mm",
            }
        )

    if unanchored_bridges:
        flags.append(
            {
                "code": "unanchored_bridge",
                "severity": "warning",
                "detail": f"{len(unanchored_bridges)} bridge(s) lack supported previous-layer anchorage on at least one end",
            }
        )

    if single_perimeter_layers:
        flags.append(
            {
                "code": "single_perimeter_layers",
                "severity": "warning",
                "detail": f"{len(single_perimeter_layers)} layer(s) have outer wall with zero inner wall",
            }
        )

    if cad_delta_mm is not None:
        if (
            cad_delta_mm[0] < -cfg["cad_xy_loss_warn_mm"]
            or cad_delta_mm[1] < -cfg["cad_xy_loss_warn_mm"]
            or cad_delta_mm[2] < -cfg["cad_z_loss_warn_mm"]
        ):
            flags.append(
                {
                    "code": "missing_cad_feature_or_size_loss",
                    "severity": "warning",
                    "detail": f"Sliced dimensions shrink vs CAD by dXYZ={cad_delta_mm} mm; inspect thin ribs/walls",
                }
            )

    if trapped["trapped_support_layers"]:
        flags.append(
            {
                "code": "trapped_supports",
                "severity": "fail",
                "detail": f"Supports enclosed horizontally and capped top/bottom on {len(trapped['trapped_support_layers'])} layer(s)",
            }
        )
    elif trapped["horizontally_enclosed_layers"]:
        flags.append(
            {
                "code": "enclosed_supports",
                "severity": "warning",
                "detail": (
                    "Only bed-level overlap in the coarse support grid. Check underside access after plate removal."
                    if trapped["horizontally_enclosed_layers"] == [0]
                    else f"Supports horizontally enclosed on {len(trapped['horizontally_enclosed_layers'])} layer(s). Verify vertical extraction."
                ),
            }
        )

    if (
        gcode_size_mm[2] >= cfg["low_bed_contact_min_height_mm"]
        and bed_ratio < cfg["low_bed_contact_ratio"]
    ):
        flags.append(
            {
                "code": "low_bed_contact",
                "severity": "warning",
                "detail": f"First-layer contact ratio {bed_ratio:.3f} on {gcode_size_mm[2]:.1f} mm tall part; consider brim or reorientation",
            }
        )

    if first_layer_max_dim_mm >= cfg["warp_span_warn_mm"]:
        flags.append(
            {
                "code": "long_first_layer_span",
                "severity": "warning",
                "detail": f"First-layer span {first_layer_max_dim_mm:.1f} mm raises thermal warp risk; verify bed adhesion/brim",
            }
        )

    if (
        max_seam_layers >= cfg["seam_align_min_layers"]
        and seam_fraction >= cfg["seam_align_min_fraction"]
    ):
        flags.append(
            {
                "code": "aligned_vertical_seam",
                "severity": "warning",
                "detail": f"Outer-wall seam stacks on {max_seam_layers}/{wall_layers} layers near XY={list(top_seam_bin)}; check tension face",
            }
        )

    header = meta["header_cfg"]
    first_width = _parse_float(header.get("initial_layer_line_width"), lw) or lw
    first_h = (
        _parse_float(
            header.get("initial_layer_print_height"), layers[0]["layer_height_mm"]
        )
        or layers[0]["layer_height_mm"]
    )
    if not (0.0 < first_h <= first_width):
        first_h = min(layers[0]["layer_height_mm"], first_width)
    islands = first_layer_islands(layers[0]["contact"], first_width, first_h)
    thin = sum(i["estimated_lines"] <= 2 for i in islands)
    if thin:
        flags.append(
            dict(
                code="narrow_first_layer_contact",
                severity="warning",
                detail=f"{thin} island(s) near one or two nominal lines. Inspect local paths and brim removal.",
            )
        )

    outer_w = _parse_float(header.get("outer_wall_line_width"), lw) or lw
    first_transition = _analyze_first_transition(layers, first_width, outer_w)
    if (
        first_transition is not None
        and first_transition["undercut_mm"] >= 3.0
        and first_transition["min_overlap_mm"] < 0.05
    ):
        efc = _parse_float(header.get("elefant_foot_compensation"), 0.0)
        efc_note = f" (elefant_foot_compensation={efc:.2f} mm)" if efc > 0 else ""
        flags.append(
            {
                "code": "first_transition_undercut",
                "severity": "warning",
                "detail": (
                    f"Layer 1→2 outer-wall shift up to {first_transition['max_shift_mm']:.3f} mm "
                    f"leaves min bead overlap {first_transition['min_overlap_mm']:.3f} mm over "
                    f"{first_transition['undercut_mm']:.1f} mm{efc_note}; "
                    "lower local layer height or reduce elephant-foot compensation to prevent Layer-2 lip starvation."
                ),
            }
        )

    infill_pat = (header.get("sparse_infill_pattern") or "").strip().lower()
    infill_spd = _parse_float(header.get("sparse_infill_speed"), 0.0)
    max_vol_spd = _parse_float(header.get("filament_max_volumetric_speed"), 0.0)
    if infill_pat in CROSSING_INFILL_PATTERNS and (
        infill_spd > 150.0 or max_vol_spd > 16.0
    ):
        flags.append(
            {
                "code": "crossing_infill_high_speed",
                "severity": "warning",
                "detail": (
                    f"Crossing infill '{infill_pat}' at high speed/flow "
                    f"(sparse_infill_speed={infill_spd:.0f} mm/s, max_volumetric_speed={max_vol_spd:.1f} mm³/s); "
                    "switch to non-crossing 'gyroid' or derate to <=120 mm/s and <=14 mm³/s."
                ),
            }
        )

    if header.get("wall_generator", "").lower() == "classic" and (
        thin
        or any(
            f["code"] in ("single_perimeter_layers", "missing_cad_feature_or_size_loss")
            for f in flags
        )
    ):
        flags.append(
            dict(
                code="compare_arachne",
                severity="warning",
                detail="Compare wall_generator=arachne with Classic holding all other settings fixed. Inspect fit and missing paths.",
            )
        )
    unsupported_hotspots.sort(key=lambda h: h["span_mm"], reverse=True)
    has_fail = any(f["severity"] == "fail" for f in flags)

    return {
        "ok": not has_fail,
        "layers": len(layers),
        "line_width_mm": lw,
        "gcode_size_mm": gcode_size_mm,
        "cad_size_mm": list(cad_size_mm) if cad_size_mm is not None else None,
        "cad_delta_mm": cad_delta_mm,
        "filament_changes": meta["filament_changes"],
        "unsupported": {
            "total_mm": round(unsupported_mm, 2),
            "unintended_mm": round(unintended_unsupported_mm, 2),
            "pct_of_part": round(100.0 * unsupported_mm / total_part_mm, 2)
            if total_part_mm > 0
            else 0.0,
            "max_span_mm": round(max_unsupported_span_mm, 2),
            "max_unintended_span_mm": round(max_unintended_span_mm, 2),
            "top_hotspots": unsupported_hotspots[:10],
        },
        "bridges": {
            "count": len(bridge_spans),
            "max_span_mm": round(max_bridge_mm, 2),
            "unanchored_count": len(unanchored_bridges),
            "unanchored": unanchored_bridges[:5],
        },
        "walls": {
            "wall_layers": wall_layers,
            "single_perimeter_count": len(single_perimeter_layers),
            "single_perimeter_layers": single_perimeter_layers[:20],
        },
        "supports": trapped,
        "seams": {
            "max_aligned_layers": max_seam_layers,
            "aligned_fraction": seam_fraction,
            "hotspot_xy_mm": list(top_seam_bin) if top_seam_bin else None,
        },
        "adhesion": {
            "first_layer_islands": islands,
            "island_grid_mm": first_width/4,
            "nominal_first_line_mm": first_width,
            "first_layer_contact_ratio": bed_ratio,
            "first_layer_max_dim_mm": first_layer_max_dim_mm,
            "first_transition": first_transition,
        },
        "flags": flags,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("gcode", type=Path, help="Path to sliced plate_1.gcode")
    ap.add_argument(
        "--cad-size",
        nargs=3,
        type=float,
        metavar=("X", "Y", "Z"),
        help="Optional CAD bounding-box size in mm to detect vanished features",
    )
    ap.add_argument("--line-width", type=float, default=None)
    args = ap.parse_args()
    report = analyze_gcode(
        args.gcode,
        cad_size_mm=args.cad_size,
        line_width_mm=args.line_width,
    )
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

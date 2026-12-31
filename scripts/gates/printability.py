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
_FEED_RE = re.compile(r"\bF([0-9.]+)")
_FAN_P_RE = re.compile(r"\bP(\d+)")
_FAN_S_RE = re.compile(r"\bS([0-9.]+)")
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
    "thermal_min_layer_time_s": 6.0,
    "thermal_cold_weld_time_s": 55.0,
    "thermal_cold_weld_fan_pct": 80.0,
    "bridge_min_fan_pct": 60.0,
    "bridge_fan_min_length_mm": 5.0,
    "slow_layer_feed_mm_s": 35.0,
    "slow_layer_overcool_fan_pct": 95.0,
    "slow_layer_overcool_min_layers": 5,
    "stability_fail_margin_mm": -1.0,
    "stability_fail_min_height_mm": 10.0,
    "stability_warn_margin_mm": 2.0,
    "stability_warn_min_height_mm": 20.0,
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
    feed_mm_s = 0.0
    fan_pct = 0.0
    fan_commands_seen = False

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
            "time_s": 0.0,
            "feed_seen": False,
            "part_feeds": [],
            "part_len_sum": 0.0,
            "fan_len_sum": 0.0,
            "bridge_len_sum": 0.0,
            "bridge_fan_len_sum": 0.0,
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
            if code.startswith("M106"):
                pm = _FAN_P_RE.search(code)
                if pm is None or int(pm.group(1)) == 0:
                    sm = _FAN_S_RE.search(code)
                    if sm is not None:
                        fan_pct = max(0.0, min(100.0, float(sm.group(1)) / 2.55))
                        fan_commands_seen = True
                continue
            if code.startswith("M107"):
                pm = _FAN_P_RE.search(code)
                if pm is None or int(pm.group(1)) == 0:
                    fan_pct = 0.0
                    fan_commands_seen = True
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

            fm = _FEED_RE.search(code)
            if fm is not None:
                f_val = float(fm.group(1)) / 60.0
                if f_val > 0.0:
                    feed_mm_s = f_val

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
                            cur["part_len_sum"] += seg_len
                            cur["fan_len_sum"] += fan_pct * seg_len
                            if feed_mm_s > 0.0:
                                cur["time_s"] += seg_len / feed_mm_s
                                cur["feed_seen"] = True
                                cur["part_feeds"].append((feed_mm_s, seg_len))
                            if cat == "bridge":
                                cur["bridge_len_sum"] += seg_len
                                cur["bridge_fan_len_sum"] += fan_pct * seg_len
                            if cat == "outer_wall":
                                cur["outer_wall_mm"] += seg_len
                            elif cat == "inner_wall":
                                cur["inner_wall_mm"] += seg_len
                just_traveled = False
            elif moved_xy and de <= 0.0:
                if cur is not None and feed_mm_s > 0.0:
                    travel_dist = math.hypot(nx - x, ny - y)
                    if travel_dist > 1e-6:
                        cur["time_s"] += travel_dist / feed_mm_s
                        cur["feed_seen"] = True
                just_traveled = True

            x, y, z = nx, ny, nz

    # Drop empty layers (e.g. start-gcode CHANGE_LAYER before first extrusion)
    non_empty = [ly for ly in layers if ly["part_segs"] or ly["support_segs"]]
    for idx, ly in enumerate(non_empty):
        ly["index"] = idx
    meta = {
        "header_cfg": header_cfg,
        "filament_changes": filament_changes,
        "fan_commands_seen": fan_commands_seen,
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
    worst_xyz: list[float] | None = None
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
                worst_xyz = [round(mx, 2), round(my, 2), round(l1["z_mm"], 2)]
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
        "worst_xyz": worst_xyz,
    }


def _convex_hull_2d(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Andrew's monotone chain 2D convex hull in CCW order."""
    uniq = sorted({(round(x, 4), round(y, 4)) for x, y in pts})
    if len(uniq) <= 2:
        return uniq

    def cross(o, a, b) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in uniq:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(uniq):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _signed_hull_distance(
    px: float, py: float, hull: list[tuple[float, float]]
) -> tuple[bool, float]:
    """Signed distance from (px, py) to CCW 2D convex hull (+ inside, - outside)."""
    n = len(hull)
    if n == 0:
        return False, 0.0
    if n == 1:
        d = math.hypot(px - hull[0][0], py - hull[0][1])
        return d <= 1e-6, -d
    if n == 2:
        d = _point_seg_dist(px, py, hull[0][0], hull[0][1], hull[1][0], hull[1][1])
        return d <= 1e-6, -d
    inside = True
    min_edge_in = math.inf
    min_seg_dist = math.inf
    for i in range(n):
        ax, ay = hull[i]
        bx, by = hull[(i + 1) % n]
        seg_d = _point_seg_dist(px, py, ax, ay, bx, by)
        if seg_d < min_seg_dist:
            min_seg_dist = seg_d
        edge_len = math.hypot(bx - ax, by - ay)
        if edge_len <= 1e-12:
            continue
        signed = ((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / edge_len
        if signed < -1e-9:
            inside = False
        if signed < min_edge_in:
            min_edge_in = signed
    if inside:
        return True, max(0.0, min_edge_in)
    return False, -min_seg_dist


def _weighted_median(pairs: list[tuple[float, float]]) -> float:
    ordered = sorted(pairs, key=lambda item: item[0])
    total = sum(w for _, w in ordered)
    half = 0.5 * total
    acc = 0.0
    for val, w in ordered:
        acc += w
        if acc >= half:
            return val
    return ordered[-1][0]


def _layer_centroid_xyz(ly: dict, kind: str = "part") -> list[float] | None:
    segs = ly["support_segs"] if kind == "support" else ly["part_segs"]
    if not segs:
        return None
    wx = wy = wt = 0.0
    for seg in segs:
        x0, y0, x1, y1 = seg[0], seg[1], seg[2], seg[3]
        w = max(math.hypot(x1 - x0, y1 - y0), 1e-6)
        wx += 0.5 * (x0 + x1) * w
        wy += 0.5 * (y0 + y1) * w
        wt += w
    return [round(wx / wt, 2), round(wy / wt, 2), round(ly["z_mm"], 2)]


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
                "mid_xyz": [
                    round(0.5 * (bridge_start[0] + bridge_end[0]), 2),
                    round(0.5 * (bridge_start[1] + bridge_end[1]), 2),
                    round(z_mm, 2),
                ],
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

    # Helper locations
    part_layers = [ly for ly in layers if ly["part_segs"]]
    l0_xyz = (
        [
            round(0.5 * (min(layer0_xs) + max(layer0_xs)), 2),
            round(0.5 * (min(layer0_ys) + max(layer0_ys)), 2),
            round(layers[0]["z_mm"], 2),
        ]
        if layer0_xs and layer0_ys
        else None
    )
    bbox_top_xyz = (
        [
            round(0.5 * (min(xs) + max(xs)), 2),
            round(0.5 * (min(ys) + max(ys)), 2),
            round(max(zs), 2),
        ]
        if xs and ys and zs
        else None
    )

    def _hotspot_mid_xyz(spot: dict | None) -> list[float] | None:
        if not spot or not spot.get("start_xy") or not spot.get("end_xy"):
            return None
        sxy, exy = spot["start_xy"], spot["end_xy"]
        return [
            round(0.5 * (sxy[0] + exy[0]), 2),
            round(0.5 * (sxy[1] + exy[1]), 2),
            round(spot["z_mm"], 2),
        ]

    # Build flags (every flag carries standardized location_xyz)
    flags: list[dict] = []
    unintended_spots = [h for h in unsupported_hotspots if h["unintended"]]
    worst_unintended = (
        max(unintended_spots, key=lambda h: h["span_mm"]) if unintended_spots else None
    )
    if max_unintended_span_mm >= cfg["unintended_unsupported_fail_mm"]:
        flags.append(
            {
                "code": "unsupported_roof_or_wall",
                "severity": "fail",
                "detail": f"Max unintended unsupported span {max_unintended_span_mm:.2f} mm exceeds {cfg['unintended_unsupported_fail_mm']:.1f} mm",
                "location_xyz": _hotspot_mid_xyz(worst_unintended),
            }
        )
    elif max_unintended_span_mm >= cfg["unintended_unsupported_warn_mm"]:
        flags.append(
            {
                "code": "unsupported_roof_or_wall",
                "severity": "warning",
                "detail": f"Max unintended unsupported span {max_unintended_span_mm:.2f} mm exceeds {cfg['unintended_unsupported_warn_mm']:.1f} mm",
                "location_xyz": _hotspot_mid_xyz(worst_unintended),
            }
        )

    longest_bridge = (
        max(bridge_spans, key=lambda b: b["span_mm"]) if bridge_spans else None
    )
    max_bridge_mm = longest_bridge["span_mm"] if longest_bridge else 0.0
    if max_bridge_mm >= cfg["bridge_fail_mm"]:
        flags.append(
            {
                "code": "long_bridge",
                "severity": "fail",
                "detail": f"Max bridge span {max_bridge_mm:.2f} mm exceeds {cfg['bridge_fail_mm']:.1f} mm",
                "location_xyz": longest_bridge["mid_xyz"] if longest_bridge else None,
            }
        )
    elif max_bridge_mm >= cfg["bridge_warn_mm"]:
        flags.append(
            {
                "code": "long_bridge",
                "severity": "warning",
                "detail": f"Max bridge span {max_bridge_mm:.2f} mm exceeds {cfg['bridge_warn_mm']:.1f} mm",
                "location_xyz": longest_bridge["mid_xyz"] if longest_bridge else None,
            }
        )

    if unanchored_bridges:
        worst_unanch = max(unanchored_bridges, key=lambda b: b["span_mm"])
        flags.append(
            {
                "code": "unanchored_bridge",
                "severity": "warning",
                "detail": f"{len(unanchored_bridges)} bridge(s) lack supported previous-layer anchorage on at least one end",
                "location_xyz": worst_unanch["mid_xyz"],
            }
        )

    if single_perimeter_layers:
        flags.append(
            {
                "code": "single_perimeter_layers",
                "severity": "warning",
                "detail": f"{len(single_perimeter_layers)} layer(s) have outer wall with zero inner wall",
                "location_xyz": _layer_centroid_xyz(layers[single_perimeter_layers[0]]),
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
                    "location_xyz": bbox_top_xyz,
                }
            )

    if trapped["trapped_support_layers"]:
        flags.append(
            {
                "code": "trapped_supports",
                "severity": "fail",
                "detail": f"Supports enclosed horizontally and capped top/bottom on {len(trapped['trapped_support_layers'])} layer(s)",
                "location_xyz": _layer_centroid_xyz(
                    layers[trapped["trapped_support_layers"][0]], kind="support"
                ),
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
                "location_xyz": _layer_centroid_xyz(
                    layers[trapped["horizontally_enclosed_layers"][0]], kind="support"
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
                "location_xyz": l0_xyz,
            }
        )

    if first_layer_max_dim_mm >= cfg["warp_span_warn_mm"]:
        flags.append(
            {
                "code": "long_first_layer_span",
                "severity": "warning",
                "detail": f"First-layer span {first_layer_max_dim_mm:.1f} mm raises thermal warp risk; verify bed adhesion/brim",
                "location_xyz": l0_xyz,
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
                "location_xyz": [
                    round(float(top_seam_bin[0]), 2),
                    round(float(top_seam_bin[1]), 2),
                    round(0.5 * gcode_size_mm[2], 2),
                ]
                if top_seam_bin
                else None,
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
    thin_islands = [i for i in islands if i["estimated_lines"] <= 2]
    thin = len(thin_islands)
    thin_xyz = None
    if thin:
        ti = thin_islands[0]
        if ti.get("narrow_start_mm"):
            thin_xyz = [
                round(ti["narrow_start_mm"][0], 2),
                round(ti["narrow_start_mm"][1], 2),
                round(layers[0]["z_mm"], 2),
            ]
        else:
            b = ti["bounds_mm"]
            thin_xyz = [
                round(0.5 * (b[0] + b[2]), 2),
                round(0.5 * (b[1] + b[3]), 2),
                round(layers[0]["z_mm"], 2),
            ]
        flags.append(
            dict(
                code="narrow_first_layer_contact",
                severity="warning",
                detail=f"{thin} island(s) near one or two nominal lines. Inspect local paths and brim removal.",
                location_xyz=thin_xyz,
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
                "location_xyz": first_transition.get("worst_xyz"),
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
                "location_xyz": None,
            }
        )

    # Thermal layer-time bounds & fan cooling checks
    fan_seen = bool(meta.get("fan_commands_seen"))
    timed_layers = [ly for ly in part_layers if ly["feed_seen"] and ly["time_s"] > 0.0]
    min_layer_time = (
        round(min(ly["time_s"] for ly in timed_layers), 2) if timed_layers else None
    )
    max_layer_time = (
        round(max(ly["time_s"] for ly in timed_layers), 2) if timed_layers else None
    )
    fast_layer_objs: list[dict] = []
    cold_weld_objs: list[dict] = []
    slow_overcooled_objs: list[dict] = []
    for pos, ly in enumerate(part_layers):
        avg_fan = (
            ly["fan_len_sum"] / ly["part_len_sum"] if ly["part_len_sum"] > 0.0 else 0.0
        )
        if (
            0 < pos < len(part_layers) - 1
            and ly["feed_seen"]
            and 0.0 < ly["time_s"] < cfg["thermal_min_layer_time_s"]
        ):
            fast_layer_objs.append(ly)
        if (
            fan_seen
            and ly["feed_seen"]
            and ly["time_s"] > cfg["thermal_cold_weld_time_s"]
            and avg_fan >= cfg["thermal_cold_weld_fan_pct"]
        ):
            cold_weld_objs.append(ly)
        if fan_seen and ly["part_feeds"] and avg_fan >= cfg["slow_layer_overcool_fan_pct"]:
            if _weighted_median(ly["part_feeds"]) < cfg["slow_layer_feed_mm_s"]:
                slow_overcooled_objs.append(ly)

    if fast_layer_objs:
        fastest = min(fast_layer_objs, key=lambda ly: ly["time_s"])
        flags.append(
            {
                "code": "thermal_layer_too_fast",
                "severity": "warning",
                "detail": (
                    f"{len(fast_layer_objs)} non-terminal layer(s) print faster than "
                    f"{cfg['thermal_min_layer_time_s']:.1f} s (min {fastest['time_s']:.2f} s on layer {fastest['index']}); "
                    "risk of heat slump on small towers/tips—raise minimum layer time or add a sacrificial cooling tower."
                ),
                "location_xyz": _layer_centroid_xyz(fastest),
            }
        )
    if cold_weld_objs:
        coldest = max(cold_weld_objs, key=lambda ly: ly["time_s"])
        flags.append(
            {
                "code": "cold_weld_risk",
                "severity": "warning",
                "detail": (
                    f"{len(cold_weld_objs)} layer(s) exceed {cfg['thermal_cold_weld_time_s']:.0f} s "
                    f"(max {coldest['time_s']:.1f} s) with >={cfg['thermal_cold_weld_fan_pct']:.0f}% part fan; "
                    "risk of weak interlayer weld—reduce fan on slow/large layers."
                ),
                "location_xyz": _layer_centroid_xyz(coldest),
            }
        )

    total_bridge_len = sum(ly["bridge_len_sum"] for ly in part_layers)
    bridge_fan_pct = (
        round(
            sum(ly["bridge_fan_len_sum"] for ly in part_layers) / total_bridge_len, 1
        )
        if fan_seen and total_bridge_len > 0.0
        else None
    )
    if (
        fan_seen
        and total_bridge_len >= cfg["bridge_fan_min_length_mm"]
        and bridge_fan_pct is not None
        and bridge_fan_pct < cfg["bridge_min_fan_pct"]
    ):
        flags.append(
            {
                "code": "bridge_low_fan",
                "severity": "warning",
                "detail": (
                    f"Average part fan on bridges is {bridge_fan_pct:.1f}% over "
                    f"{total_bridge_len:.1f} mm (<{cfg['bridge_min_fan_pct']:.0f}%); "
                    "enable 100% bridge cooling to prevent sagging."
                ),
                "location_xyz": longest_bridge["mid_xyz"] if longest_bridge else None,
            }
        )
    if fan_seen and len(slow_overcooled_objs) >= cfg["slow_layer_overcool_min_layers"]:
        flags.append(
            {
                "code": "slow_layer_overcooling",
                "severity": "warning",
                "detail": (
                    f"{len(slow_overcooled_objs)} slow precision layer(s) (<{cfg['slow_layer_feed_mm_s']:.0f} mm/s median feed) "
                    f"run at >={cfg['slow_layer_overcool_fan_pct']:.0f}% part fan; "
                    "lower fan speed to avoid brittle welds or curl."
                ),
                "location_xyz": _layer_centroid_xyz(slow_overcooled_objs[0]),
            }
        )

    # Center-of-mass vs Layer-0 convex hull stability check
    com_x = com_y = com_z = 0.0
    if total_part_mm > 0.0:
        for ly in part_layers:
            lz = ly["z_mm"]
            for x0, y0, x1, y1, _, _, slen in ly["part_segs"]:
                com_x += 0.5 * (x0 + x1) * slen
                com_y += 0.5 * (y0 + y1) * slen
                com_z += lz * slen
        com_x /= total_part_mm
        com_y /= total_part_mm
        com_z /= total_part_mm
    l0_pts = (
        [
            pt
            for x0, y0, x1, y1, *_ in part_layers[0]["part_segs"]
            for pt in ((x0, y0), (x1, y1))
        ]
        if part_layers
        else []
    )
    l0_hull = _convex_hull_2d(l0_pts)
    com_inside, com_margin = (
        _signed_hull_distance(com_x, com_y, l0_hull)
        if total_part_mm > 0.0 and l0_hull
        else (False, 0.0)
    )
    com_xyz = (
        [round(com_x, 2), round(com_y, 2), round(com_z, 2)]
        if total_part_mm > 0.0
        else None
    )
    part_h = gcode_size_mm[2]
    if (
        com_xyz is not None
        and com_margin < cfg["stability_fail_margin_mm"]
        and part_h > cfg["stability_fail_min_height_mm"]
    ):
        flags.append(
            {
                "code": "stability_tip_risk",
                "severity": "fail",
                "detail": (
                    f"Center of mass {com_xyz} projects {abs(com_margin):.2f} mm outside the Layer-0 convex hull "
                    f"on a {part_h:.1f} mm tall part; reorient or add wide brim/supports to prevent mid-print tip-over."
                ),
                "location_xyz": com_xyz,
            }
        )
    elif (
        com_xyz is not None
        and com_margin < cfg["stability_warn_margin_mm"]
        and part_h > cfg["stability_warn_min_height_mm"]
    ):
        flags.append(
            {
                "code": "stability_tip_risk",
                "severity": "warning",
                "detail": (
                    f"Center of mass {com_xyz} sits within {com_margin:.2f} mm of the Layer-0 hull edge "
                    f"on a {part_h:.1f} mm tall part; verify bed adhesion or add a brim."
                ),
                "location_xyz": com_xyz,
            }
        )

    if header.get("wall_generator", "").lower() == "classic" and (
        thin
        or any(
            f["code"] in ("single_perimeter_layers", "missing_cad_feature_or_size_loss")
            for f in flags
        )
    ):
        trig_loc = thin_xyz or next(
            (
                f["location_xyz"]
                for f in flags
                if f["code"]
                in ("single_perimeter_layers", "missing_cad_feature_or_size_loss")
                and f.get("location_xyz") is not None
            ),
            None,
        )
        flags.append(
            dict(
                code="compare_arachne",
                severity="warning",
                detail="Compare wall_generator=arachne with Classic holding all other settings fixed. Inspect fit and missing paths.",
                location_xyz=trig_loc,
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
            "island_grid_mm": first_width / 4,
            "nominal_first_line_mm": first_width,
            "first_layer_contact_ratio": bed_ratio,
            "first_layer_max_dim_mm": first_layer_max_dim_mm,
            "first_transition": first_transition,
        },
        "thermal": {
            "min_layer_time_s": min_layer_time,
            "max_layer_time_s": max_layer_time,
            "fast_layers": [ly["index"] for ly in fast_layer_objs[:20]],
            "slow_high_fan_layers": [ly["index"] for ly in cold_weld_objs[:20]],
        },
        "stability": {
            "com_xyz_mm": com_xyz,
            "l0_hull_vertices": len(l0_hull),
            "com_inside_hull": com_inside,
            "com_margin_mm": round(com_margin, 3),
        },
        "fan": {
            "fan_commands_seen": fan_seen,
            "bridge_length_mm": round(total_bridge_len, 2),
            "bridge_fan_pct": bridge_fan_pct,
            "slow_overcooled_layers": [ly["index"] for ly in slow_overcooled_objs[:20]],
        },
        "flags": flags,
    }


def write_preview_html(
    gcode_path: Path,
    report: dict,
    out_html: Path,
    max_segments: int = 12000,
) -> Path:
    """Write a self-contained, zero-CDN HTML5 3D defect viewer for a sliced G-code."""
    layers, _ = _parse_layers(Path(gcode_path))
    raw_segs: list[list] = []
    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf

    role_map = {
        "outer_wall": 0,
        "inner_wall": 1,
        "part": 2,
        "bridge": 3,
        "overhang": 3,
    }
    for ly in layers:
        l_idx = ly["index"] + 1
        z = round(ly["z_mm"], 2)
        for x0, y0, x1, y1, _, cat, _ in ly["part_segs"]:
            role = role_map.get(cat, 2)
            raw_segs.append([l_idx, role, round(x0, 2), round(y0, 2), z, round(x1, 2), round(y1, 2)])
            min_x = min(min_x, x0, x1)
            max_x = max(max_x, x0, x1)
            min_y = min(min_y, y0, y1)
            max_y = max(max_y, y0, y1)
            min_z = min(min_z, z)
            max_z = max(max_z, z)
        for x0, y0, x1, y1, _ in ly["support_segs"]:
            raw_segs.append([l_idx, 4, round(x0, 2), round(y0, 2), z, round(x1, 2), round(y1, 2)])
            min_x = min(min_x, x0, x1)
            max_x = max(max_x, x0, x1)
            min_y = min(min_y, y0, y1)
            max_y = max(max_y, y0, y1)
            min_z = min(min_z, z)
            max_z = max(max_z, z)

    if not raw_segs:
        min_x = min_y = min_z = 0.0
        max_x = max_y = max_z = 10.0

    stride = max(1, len(raw_segs) // max(1, int(max_segments)))
    sampled = raw_segs[::stride]
    payload = {
        "title": Path(gcode_path).name,
        "ok": bool(report.get("ok")),
        "layers": max(1, len(layers)),
        "total_segments": len(raw_segs),
        "shown_segments": len(sampled),
        "bounds": [
            round(min_x, 2),
            round(min_y, 2),
            round(min_z, 2),
            round(max_x, 2),
            round(max_y, 2),
            round(max_z, 2),
        ],
        "segments": sampled,
        "flags": report.get("flags", []),
    }
    data_json = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gate 1 Defect Viewer — {Path(gcode_path).name}</title>
<style>
  :root {{
    --bg: #0b141a; --panel: #101c24; --border: #203442; --text: #e6f1f5;
    --muted: #8ea5b4; --lime: #b5f542; --mint: #62e6b8; --blue: #7cb3e8;
    --amber: #f5be42; --red: #ff5a5f;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--bg); color: var(--text); font: 13px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; display: flex; height: 100vh; overflow: hidden; }}
  #sidebar {{ width: 340px; background: var(--panel); border-right: 1px solid var(--border); display: flex; flex-direction: column; padding: 14px; gap: 12px; overflow-y: auto; }}
  h1 {{ font-size: 15px; margin: 0; letter-spacing: .2px; }}
  .meta {{ color: var(--muted); font-size: 12px; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 11px; }}
  .badge.ok {{ background: rgba(181,245,66,.16); color: var(--lime); border: 1px solid rgba(181,245,66,.4); }}
  .badge.fail {{ background: rgba(255,90,95,.18); color: var(--red); border: 1px solid rgba(255,90,95,.5); }}
  .controls {{ background: rgba(255,255,255,.02); border: 1px solid var(--border); border-radius: 8px; padding: 10px; display: flex; flex-direction: column; gap: 8px; }}
  .row {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
  input[type=range] {{ width: 100%; accent-color: var(--lime); }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 6px 10px; font-size: 11px; color: var(--muted); }}
  .legend label {{ display: flex; align-items: center; gap: 4px; cursor: pointer; }}
  .swatch {{ width: 10px; height: 10px; border-radius: 2px; display: inline-block; }}
  button {{ background: #182b36; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px; cursor: pointer; font-size: 12px; }}
  button:hover {{ border-color: var(--lime); }}
  .flags {{ display: flex; flex-direction: column; gap: 8px; }}
  .flag {{ border: 1px solid var(--border); border-radius: 8px; padding: 9px 10px; cursor: pointer; background: rgba(255,255,255,.015); transition: border-color .15s, background .15s; }}
  .flag:hover, .flag.active {{ border-color: var(--lime); background: rgba(181,245,66,.06); }}
  .flag .hdr {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 4px; }}
  .flag .code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; font-weight: 600; }}
  .sev-fail {{ color: var(--red); }} .sev-warning {{ color: var(--amber); }}
  .flag .xyz {{ font-family: ui-monospace, monospace; font-size: 11px; color: var(--mint); margin-top: 4px; }}
  #stage {{ flex: 1; position: relative; }}
  canvas {{ width: 100%; height: 100%; display: block; cursor: grab; }}
  canvas:active {{ cursor: grabbing; }}
  #hud {{ position: absolute; left: 12px; bottom: 12px; background: rgba(11,20,26,.82); border: 1px solid var(--border); padding: 6px 10px; border-radius: 6px; font-size: 11px; color: var(--muted); pointer-events: none; }}
</style>
</head>
<body>
<aside id="sidebar">
  <div>
    <div class="row"><h1>Gate 1 Defect Viewer</h1><span id="statusBadge" class="badge"></span></div>
    <div id="metaLine" class="meta"></div>
  </div>
  <div class="controls">
    <div class="row"><span>Layer range</span><span id="layerLabel" class="meta"></span></div>
    <input id="minLayer" type="range" min="1" value="1">
    <input id="maxLayer" type="range" min="1" value="1">
    <div class="legend" id="legend"></div>
    <div class="row"><button id="resetBtn" type="button">Reset view</button><button id="clearSelBtn" type="button">Show all pins</button></div>
  </div>
  <div class="row"><strong>Diagnostics</strong><span id="flagCount" class="meta"></span></div>
  <div class="flags" id="flagList"></div>
</aside>
<main id="stage">
  <canvas id="view"></canvas>
  <div id="hud">Drag to orbit · Scroll to zoom · Click a defect to highlight its 3D pin</div>
</main>
<script>
const DATA = {data_json};
const ROLES = [
  {{ id: 0, name: "Outer wall", color: "#b5f542" }},
  {{ id: 1, name: "Inner wall", color: "#62e6b8" }},
  {{ id: 2, name: "Infill", color: "#7cb3e8" }},
  {{ id: 3, name: "Bridge / overhang", color: "#f5be42" }},
  {{ id: 4, name: "Support", color: "#ff5a5f" }}
];
const visibleRoles = new Set([0, 1, 2, 3, 4]);
const b = DATA.bounds;
const center = [(b[0]+b[3])/2, (b[1]+b[4])/2, (b[2]+b[5])/2];
const span = Math.max(b[3]-b[0], b[4]-b[1], b[5]-b[2], 10);

let yaw = -0.68, pitch = 0.58, zoom = 1.15, selectedFlag = -1;
const canvas = document.getElementById("view");
const ctx = canvas.getContext("2d");

const badge = document.getElementById("statusBadge");
badge.textContent = DATA.ok ? "GATE 1 OK" : "GATE 1 FAIL";
badge.className = "badge " + (DATA.ok ? "ok" : "fail");
document.getElementById("metaLine").textContent = `${{DATA.title}} · ${{DATA.layers}} layers · ${{DATA.shown_segments}}/${{DATA.total_segments}} segs`;

const minSlider = document.getElementById("minLayer");
const maxSlider = document.getElementById("maxLayer");
minSlider.max = maxSlider.max = DATA.layers;
maxSlider.value = DATA.layers;
function syncLayers() {{
  if (+minSlider.value > +maxSlider.value) maxSlider.value = minSlider.value;
  document.getElementById("layerLabel").textContent = `${{minSlider.value}} .. ${{maxSlider.value}} / ${{DATA.layers}}`;
  draw();
}}
minSlider.addEventListener("input", syncLayers);
maxSlider.addEventListener("input", syncLayers);

const leg = document.getElementById("legend");
for (const r of ROLES) {{
  const lbl = document.createElement("label");
  lbl.innerHTML = `<input type="checkbox" checked data-role="${{r.id}}"><span class="swatch" style="background:${{r.color}}"></span>${{r.name}}`;
  lbl.querySelector("input").addEventListener("change", e => {{
    if (e.target.checked) visibleRoles.add(r.id); else visibleRoles.delete(r.id);
    draw();
  }});
  leg.appendChild(lbl);
}}

const flagList = document.getElementById("flagList");
document.getElementById("flagCount").textContent = `${{DATA.flags.length}} flag(s)`;
if (!DATA.flags.length) {{
  flagList.innerHTML = '<div class="meta">No printability warnings or failures detected.</div>';
}}
DATA.flags.forEach((f, idx) => {{
  const el = document.createElement("div");
  el.className = "flag";
  const hdr = document.createElement("div");
  hdr.className = "hdr";
  const codeEl = document.createElement("span");
  codeEl.className = "code";
  codeEl.textContent = f.code;
  const sevEl = document.createElement("span");
  sevEl.className = "sev-" + f.severity;
  sevEl.textContent = String(f.severity || "").toUpperCase();
  hdr.append(codeEl, sevEl);
  const detEl = document.createElement("div");
  detEl.textContent = f.detail;
  const xyzEl = document.createElement("div");
  xyzEl.className = "xyz";
  xyzEl.textContent = f.location_xyz ? `XYZ: [${{f.location_xyz.join(", ")}}] mm` : "Global setting advisory";
  el.append(hdr, detEl, xyzEl);
  el.addEventListener("click", () => {{
    selectedFlag = (selectedFlag === idx) ? -1 : idx;
    [...flagList.children].forEach((c, i) => c.classList.toggle("active", i === selectedFlag));
    draw();
  }});
  flagList.appendChild(el);
}});

document.getElementById("resetBtn").addEventListener("click", () => {{
  yaw = -0.68; pitch = 0.58; zoom = 1.15; minSlider.value = 1; maxSlider.value = DATA.layers; syncLayers();
}});
document.getElementById("clearSelBtn").addEventListener("click", () => {{
  selectedFlag = -1;
  [...flagList.children].forEach(c => c.classList.remove("active"));
  draw();
}});

let dragging = false, lx = 0, ly = 0;
canvas.addEventListener("pointerdown", e => {{ dragging = true; lx = e.clientX; ly = e.clientY; }});
window.addEventListener("pointerup", () => {{ dragging = false; }});
window.addEventListener("pointermove", e => {{
  if (!dragging) return;
  yaw += (e.clientX - lx) * 0.008;
  pitch = Math.max(-1.45, Math.min(1.45, pitch + (e.clientY - ly) * 0.008));
  lx = e.clientX; ly = e.clientY;
  draw();
}});
canvas.addEventListener("wheel", e => {{
  e.preventDefault();
  zoom = Math.max(0.35, Math.min(6.0, zoom * (e.deltaY > 0 ? 0.9 : 1.1)));
  draw();
}}, {{ passive: false }});

function project(x, y, z, w, h) {{
  const dx = x - center[0], dy = y - center[1], dz = z - center[2];
  const cy = Math.cos(yaw), sy = Math.sin(yaw);
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  const rx = dx * cy - dy * sy;
  const ry = dx * sy + dy * cy;
  const rz = dz * cp - ry * sp;
  const depth = dz * sp + ry * cp;
  const scale = (Math.min(w, h) * 0.62 * zoom) / span;
  return [w * 0.5 + rx * scale, h * 0.54 - rz * scale, depth];
}}

function draw() {{
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  if (canvas.width !== Math.round(rect.width * dpr) || canvas.height !== Math.round(rect.height * dpr)) {{
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
  }}
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const w = rect.width, h = rect.height;
  ctx.fillStyle = "#0b141a";
  ctx.fillRect(0, 0, w, h);

  // Subtle build-plate grid at z = min_z
  ctx.strokeStyle = "rgba(124,179,232,0.12)";
  ctx.lineWidth = 1;
  const gx0 = b[0] - span * 0.15, gx1 = b[3] + span * 0.15;
  const gy0 = b[1] - span * 0.15, gy1 = b[4] + span * 0.15;
  const steps = 8;
  ctx.beginPath();
  for (let i = 0; i <= steps; i++) {{
    const t = i / steps;
    const x = gx0 + (gx1 - gx0) * t, y = gy0 + (gy1 - gy0) * t;
    const a = project(x, gy0, b[2], w, h), c = project(x, gy1, b[2], w, h);
    ctx.moveTo(a[0], a[1]); ctx.lineTo(c[0], c[1]);
    const d = project(gx0, y, b[2], w, h), e = project(gx1, y, b[2], w, h);
    ctx.moveTo(d[0], d[1]); ctx.lineTo(e[0], e[1]);
  }}
  ctx.stroke();

  const loL = +minSlider.value, hiL = +maxSlider.value;
  ctx.lineWidth = 1.2;
  for (let r = 0; r < ROLES.length; r++) {{
    if (!visibleRoles.has(r)) continue;
    ctx.strokeStyle = ROLES[r].color;
    ctx.globalAlpha = (r === 2) ? 0.42 : (r === 4 ? 0.65 : 0.88);
    ctx.beginPath();
    for (let i = 0; i < DATA.segments.length; i++) {{
      const s = DATA.segments[i];
      if (s[1] !== r || s[0] < loL || s[0] > hiL) continue;
      const p0 = project(s[2], s[3], s[4], w, h);
      const p1 = project(s[5], s[6], s[4], w, h);
      ctx.moveTo(p0[0], p0[1]);
      ctx.lineTo(p1[0], p1[1]);
    }}
    ctx.stroke();
  }}
  ctx.globalAlpha = 1.0;

  // 3D defect pins
  DATA.flags.forEach((f, idx) => {{
    if (!f.location_xyz) return;
    if (selectedFlag !== -1 && selectedFlag !== idx) return;
    const [fx, fy, fz] = f.location_xyz;
    const base = project(fx, fy, fz, w, h);
    const tip = project(fx, fy, fz + span * 0.14, w, h);
    const col = f.severity === "fail" ? "#ff5a5f" : "#f5be42";
    const active = selectedFlag === idx;
    ctx.strokeStyle = col;
    ctx.lineWidth = active ? 2.5 : 1.6;
    ctx.beginPath(); ctx.moveTo(base[0], base[1]); ctx.lineTo(tip[0], tip[1]); ctx.stroke();
    ctx.fillStyle = col;
    ctx.beginPath(); ctx.arc(base[0], base[1], active ? 6 : 4, 0, Math.PI * 2); ctx.fill();
    ctx.beginPath(); ctx.arc(tip[0], tip[1], active ? 8 : 5.5, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = "#e6f1f5";
    ctx.font = "600 11px ui-monospace, monospace";
    ctx.fillText(f.code, tip[0] + 9, tip[1] + 4);
  }});
}}
window.addEventListener("resize", draw);
syncLayers();
</script>
</body>
</html>
"""
    out = Path(out_html)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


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
    ap.add_argument(
        "--preview",
        type=Path,
        default=None,
        help="Optional output path for a zero-CDN interactive HTML5 3D defect viewer",
    )
    args = ap.parse_args()
    report = analyze_gcode(
        args.gcode,
        cad_size_mm=args.cad_size,
        line_width_mm=args.line_width,
    )
    if args.preview is not None:
        preview_path = write_preview_html(args.gcode, report, args.preview)
        report["preview_html"] = str(preview_path)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Linearise planar I/J G2/G3 arcs at <=0.2 mm chord intervals for analysis only."""

import math
import re


def points(code, x, y, nx, ny):
    offsets = {k: float(v) for k, v in re.findall(r"([IJRZP])([-0-9.]+)", code)}
    if not offsets or set(offsets) - {"I", "J"}:
        raise ValueError("Only planar single-turn I/J extrusion arcs supported")
    cx, cy = x + offsets.get("I", 0), y + offsets.get("J", 0)
    radius = math.hypot(x - cx, y - cy)
    if radius <= 0 or abs(math.hypot(nx - cx, ny - cy) - radius) > 0.05:
        raise ValueError("Inconsistent arc radius")
    start = math.atan2(y - cy, x - cx)
    sign = 1 if code.startswith("G3 ") else -1
    turn = sign * (
        (sign * (math.atan2(ny - cy, nx - cx) - start)) % math.tau or math.tau
    )
    n = max(2, math.ceil(abs(turn) * radius / 0.2))
    if n > 100000:
        raise ValueError("Arc outside supported scale")
    pts = [
        (
            cx + radius * math.cos(start + turn * k / n),
            cy + radius * math.sin(start + turn * k / n),
        )
        for k in range(1, n)
    ]
    return pts + [(nx, ny)]

"""Read tagged planar Bambu Studio toolpaths. Never execute G-code."""

import re
import hashlib
import json
import math
from pathlib import Path
from collections import Counter
import numpy as np


def require(condition, why):
    if not condition:
        raise ValueError(why)


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def extract(path, out):
    raw = Path(path).read_text()
    keys = "printer_settings_id filament_settings_id filament_type filament_diameter filament_density nozzle_temperature nozzle_diameter layer_height wall_loops sparse_infill_density sparse_infill_pattern filament_flow_ratio textured_plate_temp enable_support curr_bed_type".split()
    meta = {
        k: v.strip('"')
        for k, v in re.findall(r"^; (\w+) = (.*)$", raw, re.M)
        if k in keys
    }
    require(
        "BambuStudio" in raw[:200] and meta.get("enable_support") == "0",
        "Require single-material Bambu Studio slice without support",
    )
    diameter = float(meta["filament_diameter"])
    require(0 < diameter < 5, "Bad diameter")
    total = float(re.search(r"; total filament length \[mm\] : ([\d.]+)\s*\n", raw)[1])
    count = int(re.search(r"; total layer number: (\d+)", raw)[1])
    data = []
    labels = []
    by = Counter()
    x = y = z = None
    layer = 0
    feat = "Custom"
    relative = absolute = False
    top = 0
    h = height = None
    known = {
        "Inner wall",
        "Outer wall",
        "Overhang wall",
        "Gap infill",
        "Internal solid infill",
        "Sparse infill",
        "Top surface",
        "Bottom surface",
        "Floating vertical shell",
        "Bridge",
        "Internal bridge",
        "Brim",
        "Skirt",
        "Custom",
    }
    for line in raw.splitlines():
        if line.startswith("; CHANGE_LAYER"):
            layer += 1
            h = None
            continue
        if line.startswith("; Z_HEIGHT:"):
            height = float(line.split(":")[1])
            continue
        if line.startswith("; LAYER_HEIGHT:") and h is None:
            h = float(line.split(":")[1])
            require(
                height is not None and h > 0 and abs(top + h - height) < 0.002,
                "Non-contiguous layers",
            )
            top = height
            continue
        if line.startswith("; FEATURE: "):
            feat = line[11:].strip()
            require(feat in known, "Unsupported feature " + feat)
            continue
        cmd = line.partition(";")[0].strip().split()
        if not cmd:
            continue
        op = cmd[0]
        if op in ("G90", "G91"):
            absolute = op == "G90"
        if op in ("M83", "M82"):
            relative = op == "M83"
        if not layer or (
            layer == count and feat == "Custom" and data and data[-1][-1] == count
        ):
            continue
        if (
            op in ("G20", "G91", "M82", "M200")
            or op.startswith("T")
            or (op == "G92" and any(c[0] in "XYZ" for c in cmd[1:]))
        ):
            raise ValueError("Unsupported mode " + op)
        if op not in ("G0", "G1", "G2", "G3"):
            continue
        d = {c[0]: float(c[1:]) for c in cmd[1:] if c[0] in "XYZE"}
        X, Y, Z = d.get("X", x), d.get("Y", y), d.get("Z", z)
        e = d.get("E", 0)
        if e > 0 and op in ("G2", "G3"):
            raise ValueError("Linearise extruding arcs first")
        if e > 0 and (x, y) != (X, Y) and feat != "Custom":
            require(
                absolute
                and relative
                and op == "G1"
                and None not in (x, y, X, Y, z, h)
                and abs(Z - height) < 0.003
                and abs(z - height) < 0.003,
                "Expected planar G90/M83 extrusion",
            )
            by[feat] += e
            if feat not in ("Brim", "Skirt"):
                data.append((x, y, X, Y, height, h, e, layer))
                labels.append(feat)
        x, y, z = X, Y, Z
    a = np.asarray(data, float)
    require(
        len(a) > 0
        and np.isfinite(a).all()
        and set(a[:, 7]) == set(range(1, count + 1))
        and layer == count,
        "Missing or invalid deposition",
    )
    require(
        min(abs(total - sum(by.values()) - purge) for purge in (0, 30))
        <= max(0.05, total * 0.0001),
        "Extrusion mismatch including startup allowance",
    )
    area = math.pi * (diameter / 2) ** 2
    meta.update(
        layers=count,
        segments=len(a),
        feature_mm=dict(by),
        header_mm=total,
        unassigned_mm=total - sum(by.values()),
        part_mm3=float(a[:, 6].sum() * area),
        gcode_sha256=digest(path),
    )
    np.savez_compressed(out / "paths.npz", segments=a, feature=np.array(labels))
    (out / "paths.json").write_text(json.dumps(meta, indent=2, allow_nan=False))
    return a, meta


def material(meta, card=None):
    path = (
        Path(card)
        if card
        else Path(__file__).resolve().parents[1] / "references/pla-basic.json"
    )
    c = json.loads(path.read_text())
    require(
        meta["filament_settings_id"].split(" @")[0] == c["grade"]
        and meta["filament_type"] == c["polymer"],
        "No material data for this grade",
    )
    require(
        all(c.get(k) for k in ("source", "test", "basis", "limitations"))
        and c["source"].startswith("https://")
        and "nominal" in c["cases"]
        and len(c["cases"]) >= 2,
        "Need cited elastic data and sensitivity cases",
    )
    require(
        len(set(tuple(v) for v in c["cases"].values())) == len(c["cases"]),
        "Repeated sensitivity case",
    )
    for vals in c["cases"].values():
        v = np.asarray(vals, float)
        require(
            v.shape == (9,) and np.isfinite(v).all() and min(*v[:3], *v[6:]) > 0,
            "Invalid engineering constants",
        )
        i, j = np.triu_indices(3, 1)
        s = np.diag(1 / v[:3])
        s[i, j] = s[j, i] = -v[3:6] / v[i]
        require(np.linalg.eigvalsh(s).min() > 0, "Unstable elastic constants")
    require(bool(c.get("coupon_conditions")), "Missing coupon conditions")
    c["process_differences"] = {
        k: dict(coupon=v, slice=meta.get(k))
        for k, v in c["coupon_conditions"].items()
        if meta.get(k) != v
    }
    c["physical_grade_verified"] = False
    c["card_sha256"] = digest(path)
    return c


if __name__ == "__main__":
    import sys

    out = Path(sys.argv[2])
    out.mkdir(parents=True)
    a, m = extract(sys.argv[1], out)
    print(json.dumps(m, indent=2))

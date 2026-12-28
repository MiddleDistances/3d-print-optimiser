"""Find persistent stress concentrations in verified C3D10 fields on two meshes.
Coordinates, stresses and volumes are mm, MPa and mm³. Never infer material allowables."""

from pathlib import Path
import argparse, hashlib, json
import numpy as np
from scipy.spatial import cKDTree
from stress_view import read_run


def check(ok, message):
    if not ok:
        raise ValueError(message)


def layer_components(s, normal):
    """Normal is build +Z in the installed frame. Cauchy order xx yy zz xy xz yz."""
    n = np.asarray(normal, float)
    check(
        n.shape == (3,) and np.all(np.isfinite(n)) and np.linalg.norm(n) > 0,
        "Expected nonzero build normal",
    )
    a, b, c = n / np.linalg.norm(n)
    xx, yy, zz, xy, xz, yz = np.moveaxis(np.asarray(s), -1, 0)
    tx, ty, tz = (
        xx * a + xy * b + xz * c,
        xy * a + yy * b + yz * c,
        xz * a + yz * b + zz * c,
    )
    sigma = a * tx + b * ty + c * tz
    shear = np.sqrt(np.maximum(0, tx * tx + ty * ty + tz * tz - sigma * sigma))
    return np.maximum(sigma, 0), np.maximum(-sigma, 0), shear


def tail(values, volume, size):
    """Exact fractional volume of the most highly stressed material in a selection."""
    v = np.asarray(values).ravel()
    w = np.asarray(volume).ravel()
    check(
        len(v) == len(w) > 0
        and size > 0
        and np.all(np.isfinite(v))
        and np.all(w > 0)
        and w.sum() >= size * (1 - 1e-9),
        "Insufficient or invalid stressed volume",
    )
    order = np.argsort(-v)
    i = w[order]
    return float(
        v[order] @ np.minimum(i, np.maximum(0, size - (i.cumsum() - i))) / size
    )


def read(folder, step_hash, normal):
    x, t, v, src, cfg, rows = read_run(Path(folder), include_tensor=True)
    check(src["step_sha256"] == step_hash and np.all(v > 0), "Wrong STEP or mesh")
    if "twist" in cfg:
        cfg["twist"].pop("pad_forces_N", None)
    pts = x[t[:, :4]].mean(1)
    tree = cKDTree(pts)
    for name, row in rows.items():
        tension, compression, shear = layer_components(row.pop("stress"), normal)
        data = dict(vm=row["vm"], opening=tension, shear=shear, compression=compression)
        yield (
            name,
            dict(
                size=src["size"],
                config=cfg,
                mesh_version=src["gmsh"],
                pts=pts,
                v=v,
                tree=tree,
                metrics=row["metrics"],
                fields=data,
            ),
        )


def values(g, inds, size):
    w = np.repeat(g["v"][inds] * 0.25, 4)
    return {k: tail(y[inds], w, size) for k, y in g["fields"].items()}


def patch(g, point, radius, size):
    ids = g["tree"].query_ball_point(point, radius)
    if float(g["v"][ids].sum()) < size:
        return None
    return values(g, ids, size)


def near(point, boxes):
    p = np.asarray(point)
    return min(float(np.linalg.norm(p - np.clip(p, box[:3], box[3:]))) for box in boxes)


def scan(grid, radius, size, limit):
    # Local maxima seeded by any of three failure indicators. Rank by fixed volume,
    # keeping separate normal and shear maxima even when the VM rank is low.
    pts = grid["pts"]
    chosen = []
    seeds = []
    for name in ["vm", "opening", "shear"]:
        value = grid["fields"][name].mean(1)
        if value.max() <= 0:
            continue
        picked = []
        for i in np.argsort(-value):
            if value[i] <= 0 or len(picked) >= 3 * limit:
                break
            if picked and np.min(np.linalg.norm(pts[picked] - pts[i], axis=1)) < radius:
                continue
            picked.append(i)
            if i not in seeds:
                seeds.append(i)
    for i in seeds:
        y = patch(grid, pts[i], radius, size)
        if y is not None:
            chosen.append((pts[i], y))
    if not chosen:
        return []
    maxima = {k: max(row[1][k] for row in chosen) for k in ("vm", "opening", "shear")}

    def score(row):
        return max(row[1][k] / max(maxima[k], 1e-15) for k in maxima)

    result = []
    for row in sorted(chosen, key=score, reverse=True):
        if len(result) >= limit:
            break
        if all(np.linalg.norm(row[0] - p) > radius for p, _ in result):
            result.append(row)
    return result


def analyse(step, pairs, normal, radius, volume, sites=None, limit=8):
    check(
        radius > 0 and volume > 0 and limit > 0 and len(pairs) > 0,
        "Need patches, volume and load data",
    )
    step_hash = hashlib.sha256(Path(step).read_bytes()).hexdigest()
    normal = np.asarray(normal, float)
    check(
        normal.shape == (3,)
        and np.isfinite(normal).all()
        and np.linalg.norm(normal) > 0,
        "Invalid normal",
    )
    normal = normal / np.linalg.norm(normal)
    info = dict(
        step_sha=step_hash,
        layer_normal=normal.tolist(),
        radius_mm=radius,
        volume_mm3=volume,
        sites=sites or {},
        cases={},
    )
    for course, fine in pairs:
        for (name, c), (n, g) in zip(
            read(course, step_hash, normal), read(fine, step_hash, normal), strict=True
        ):
            check(
                n == name
                and n not in info["cases"]
                and c["config"] == g["config"]
                and c["size"] > g["size"] > 0
                and c["mesh_version"] == g["mesh_version"],
                "Unmatched grids or duplicate cases",
            )
            check(abs(c["v"].sum() / g["v"].sum() - 1) < 0.005, "Grid volumes differ")
            a, b = scan(c, radius, volume, limit), scan(g, radius, volume, limit)
            hot = []
            for p, y in b:
                old = patch(c, p, radius, volume)
                if old is None:
                    continue
                fixed = near(p, c["config"]["fixed"])
                load = near(p, c["config"]["pads"])
                hot.append(
                    dict(
                        xyz=p.tolist(),
                        fine=y,
                        coarse=old,
                        repeat=any(np.linalg.norm(p - q) < radius for q, _ in a),
                        distance_to_fixed_mm=fixed,
                        distance_to_load_mm=load,
                        at_boundary=min(fixed, load) <= g["size"],
                    )
                )
            check(
                hot,
                "No comparable patches. Review neighbourhood size and loaded volume",
            )
            data = dict(
                hotspots=hot, grids=[], config=g["config"], gmsh=g["mesh_version"]
            )
            for grid in (c, g):
                per_site = {
                    k: patch(grid, p, radius, volume) for k, p in (sites or {}).items()
                }
                check(
                    all(per_site.values()),
                    "A protected comparison region has insufficient material",
                )
                data["grids"].append(
                    dict(
                        size=grid["size"],
                        metrics=grid["metrics"],
                        volume_mm3=float(grid["v"].sum()),
                        sites=per_site,
                        global_tail=values(grid, slice(None), volume),
                    )
                )
            info["cases"][name] = data
    check(bool(info["cases"]), "No verified forces")
    return info


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument(
        "--pair", action="append", nargs=2, required=True, metavar=("COARSE", "FINE")
    )
    p.add_argument("--normal", type=float, nargs=3, required=True)
    p.add_argument("--radius", type=float, required=True)
    p.add_argument("--volume", type=float, required=True)
    p.add_argument("--sites", type=Path)
    a = p.parse_args()
    r = analyse(
        a.step,
        a.pair,
        a.normal,
        a.radius,
        a.volume,
        json.loads(a.sites.read_text()) if a.sites else {},
    )
    with a.out.open("x") as f:
        json.dump(r, f, indent=2, allow_nan=False)

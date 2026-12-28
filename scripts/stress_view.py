"""Turn verified optimiser CalculiX .dat fields into a portable offline Three.js viewer."""

import argparse, base64, csv, hashlib, json, re
from pathlib import Path
import numpy as np
from static_twist import patches, torque_forces


def data(array, dtype):
    return base64.b64encode(np.asarray(array, dtype).tobytes()).decode("ascii")


def skin(t):
    # Outward corner faces of positive-volume tetrahedra, with the three edge midpoints.
    maps = [
        [0, 2, 1, 6, 5, 4],
        [0, 1, 3, 4, 8, 7],
        [0, 3, 2, 7, 9, 6],
        [1, 2, 3, 5, 9, 8],
    ]
    f = t[:, maps].reshape(-1, 6)
    _, idx, count = np.unique(
        np.sort(f[:, :3], axis=1), axis=0, return_index=True, return_counts=True
    )
    if np.max(count) > 2:
        raise ValueError("Nonmanifold tetrahedral mesh")
    outer = f[idx[count == 1]]
    nodes, local = np.unique(outer.ravel(), return_inverse=True)
    faces = local.reshape(-1, 6)[
        :, [[0, 3, 5], [3, 1, 4], [5, 4, 2], [3, 4, 5]]
    ].reshape(-1, 3)
    return nodes, faces


def read_run(d, include_tensor=False):
    log = (d / "solver.log").read_text()
    if "Job finished" not in log or re.search(r"\*(ERROR|WARNING)", log, re.I):
        raise ValueError(f"Check solver log for {d}")
    src = json.loads((d / "source.json").read_text())
    cfg = json.loads((d / "config.json").read_text())
    with np.load(d / "mesh.npz", allow_pickle=False) as mesh:
        x, t, vol, fix = [mesh[k] for k in ["x", "t", "vol", "fixed"]]
        ids = patches(x, cfg["pads"])
        if (
            not np.array_equal(np.concatenate(ids), mesh["pads"])
            or not np.array_equal(np.concatenate(patches(x, cfg["fixed"])), fix)
            or np.intersect1d(fix, mesh["pads"]).size
            or not (np.isfinite(x).all() and np.isfinite(vol).all() and (vol > 0).all())
        ):
            raise ValueError("Mesh or boundary selections inconsistent")
    centres = np.array([x[sel].mean(0) for sel in ids])
    pivot = centres.mean(0)
    if "twist" in cfg:
        tc = cfg["twist"]
        forces = torque_forces(centres, tc["axis"], tc["torque_Nm"])
        if (
            not np.allclose(forces, tc["pad_forces_N"], rtol=1e-9, atol=1e-12)
            or "loads_N" in cfg
        ):
            raise ValueError("Torque configuration mismatch")
        steps = {"twist": forces}
    else:
        steps = {
            name: np.tile(np.array(vec, float) / len(ids), (len(ids), 1))
            for name, vec in cfg["loads_N"].items()
        }
    results = {}
    with (d / "part.dat").open() as f:

        def field(label, n, cols):
            for line in f:
                if line.strip().startswith(label + " ("):
                    break
            else:
                raise ValueError("Missing " + label)
            vals = np.loadtxt(f, max_rows=n, ndmin=2)
            if vals.shape != (n, cols) or not np.isfinite(vals).all():
                raise ValueError(label)
            return vals

        for name, F in steps.items():
            u = field("displacements", len(x), 4)
            rf = field("forces", len(fix), 4)
            s = field("stresses", 4 * len(vol), 8)
            s = s[np.lexsort((s[:, 1], s[:, 0]))]
            if not (
                np.array_equal(np.sort(u[:, 0]), np.arange(1, len(x) + 1))
                and np.array_equal(np.sort(rf[:, 0]), np.sort(fix) + 1)
                and np.array_equal(s[:, 0], np.repeat(np.arange(1, len(vol) + 1), 4))
                and np.array_equal(s[:, 1], np.tile(np.arange(1, 5), len(vol)))
            ):
                raise ValueError("Incomplete node, element or integration point IDs")
            u = u[u[:, 0].argsort(), 1:]
            R = rf[:, 1:]
            r = x[rf[:, 0].astype(int) - 1] - pivot
            reaction = np.cross(r, R).sum(0)
            moment = np.cross(centres - pivot, F).sum(0)
            normF = np.linalg.norm(F, axis=1).sum()
            if not np.isfinite(normF) or normF <= 0:
                raise ValueError("Invalid load magnitude")
            ferror = np.linalg.norm(R.sum(0) + F.sum(0)) / normF
            refM = (
                np.linalg.norm(moment)
                if "twist" in cfg
                else normF * np.linalg.norm(r, axis=1).max()
            )
            merror = np.linalg.norm(reaction + moment) / refM
            projected = sum(force @ u[sel].mean(0) for force, sel in zip(F, ids))
            if (
                max(ferror, merror) > 0.001
                or np.max(abs(u[fix])) > 1e-7
                or projected <= 0
            ):
                raise ValueError(
                    f"Check constraints and reactions {name}, {ferror}, {merror}"
                )
            a, b, c, xy, xz, yz = s[:, 2:].T
            vm = np.sqrt(
                0.5 * ((a - b) ** 2 + (b - c) ** 2 + (a - c) ** 2)
                + 3 * (xy**2 + xz**2 + yz**2)
            )
            order = vm.argsort()
            weights = vol[order // 4].cumsum()
            p99 = vm[order[weights.searchsorted(0.99 * weights[-1])]]
            peak = vm.argmax() // 4
            v = np.linalg.norm(u, axis=1)
            metrics = dict(
                max_mm=v.max(),
                vm_p99_MPa=p99,
                vm_peak_MPa=vm.max(),
                force_error=ferror,
                moment_error=merror,
            )
            if "twist" in cfg:
                metrics.update(
                    torque_Nm=tc["torque_Nm"],
                    effective_twist_deg=np.degrees(
                        projected / (1000 * tc["torque_Nm"])
                    ),
                    reaction_Nm=float(reaction @ np.asarray(tc["axis"]) / 1000),
                    net_reaction_N=np.linalg.norm(R.sum(0)),
                )
            else:
                metrics["force_N"] = float(normF)
            results[name] = dict(
                metrics=metrics,
                u=u,
                vm=vm.reshape(-1, 4),
                **({"stress": s[:, 2:].reshape(-1, 4, 6)} if include_tensor else {}),

                peak=x[t[peak, :4]].mean(0).tolist(),
                forces=F.tolist(),
                axis=cfg.get("twist", {}).get("axis"),
                pads=centres.tolist(),
                hot=x[v.argmax()].tolist(),
            )
        if any(line.strip().startswith("displacements (") for line in f):
            raise ValueError("Unexpected load steps")
    return x, t, vol, src, cfg, results


def build(dirs):
    scenes = {}
    entries = []
    model = None
    for d in dirs:
        x, t, vol, src, cfg, results = read_run(d)
        key = hashlib.sha256(x.tobytes() + t.tobytes()).hexdigest()
        meta = dict(
            step=src["step_sha256"],
            size=src["size"],
            E=cfg["E_MPa"],
            nu=cfg["nu"],
            fixed=cfg["fixed"],
        )
        if model is None:
            model = meta
        if model != meta:
            raise ValueError(
                "Use the same STEP, mesh size, restraints and elastic constants per view"
            )
        if key not in scenes:
            nodes, tri = skin(t)
            scenes[key] = dict(
                x=data(x[nodes], "<f4"),
                tri=data(tri, "<u4"),
                count=int(len(t)),
                nodes=nodes,
            )
        nodes = scenes[key]["nodes"]
        for name, r in results.items():
            if any(name == a["name"] for a in entries):
                raise ValueError("Duplicate case name")
            # Volume-weighted average of element means on adjacent nodes. Retain unsmoothed field for numerical metrics.
            vm = r.pop("vm")
            uv = r.pop("u")
            den = np.bincount(t.ravel(), np.repeat(vol, 10), minlength=len(x))
            sm = (
                np.bincount(
                    t.ravel(), np.repeat(vol * vm.mean(1), 10), minlength=len(x)
                )[nodes]
                / den[nodes]
            )
            if not np.isfinite(sm).all():
                raise ValueError("Bad surface samples")
            entries.append(
                dict(
                    r,
                    name=name,
                    mesh=key,
                    stress=data(sm, "<f4"),
                    u=data(uv[nodes], "<f4"),
                )
            )
    if not entries:
        raise ValueError("No load cases")
    for sc in scenes.values():
        sc.pop("nodes")
    return dict(scenes=scenes, entries=entries, meta=model)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("runs", type=Path, nargs="+")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--title", default="Structural study")
    p.add_argument("--coarse", nargs="+", type=Path)
    p.add_argument("--step", type=Path, required=True)
    a = p.parse_args()
    view = build(a.runs)
    if view["meta"]["step"] != hashlib.sha256(a.step.read_bytes()).hexdigest():
        raise ValueError("STEP identity mismatch")
    view["title"] = a.title
    if a.coarse:
        if len(a.runs) != len(a.coarse):
            raise ValueError("Match the comparison folders in the same order")
        ref = build(a.coarse)
        if (
            any(ref["meta"][k] != v for k, v in view["meta"].items() if k != "size")
            or ref["meta"]["size"] <= view["meta"]["size"]
        ):
            raise ValueError("Invalid grid comparison")
        for i, j in zip(a.runs, a.coarse):
            c, d = [json.loads((path / "config.json").read_text()) for path in (i, j)]
            for q in (c, d):
                q.get("twist", {}).pop("pad_forces_N", None)
            if c != d:
                raise ValueError("Mismatched load definitions")
        view["coarse"] = ref["meta"]["size"]
        for row, other in zip(view["entries"], ref["entries"], strict=True):
            if row["name"] != other["name"]:
                raise ValueError("Mismatched case order")
            row["coarse"] = other["metrics"]
    template = Path(__file__).resolve().parents[1] / "assets/stress.html"
    content = template.read_text().replace(
        "/*STRESS_DATA*/null",
        json.dumps(view, allow_nan=False, separators=(",", ":")).replace(
            "<", "\\u003c"
        ),
    )
    if content == template.read_text():
        raise ValueError("Unrecognised template")
    a.out.mkdir(parents=True, exist_ok=False)
    (a.out / "stress.html").write_text(content)
    rows = []
    for item in view["entries"]:
        for k, size in [
            ("metrics", view["meta"]["size"]),
            ("coarse", view.get("coarse")),
        ]:
            if k in item:
                rows.append(dict(case=item["name"], grid_mm=size, **item[k]))
    with (a.out / "metrics.csv").open("x", newline="") as f:
        w = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for row in rows for k in row))
        )
        w.writeheader()
        w.writerows(rows)
    (a.out / "metrics.json").write_text(
        json.dumps(dict(meta=view["meta"], cases=rows), indent=2, allow_nan=False)
    )


if __name__ == "__main__":
    main()

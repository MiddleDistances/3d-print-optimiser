"""Volume-weighted print-path elastic screen, mm N MPa. No strength certification."""

import numpy as np
import json
import os
import subprocess
import shutil
import math
from pathlib import Path
from print_paths import extract, material, require


def grid(a, meta, pitch, frame):
    from scipy.ndimage import label

    # Midpoint quadrature along each bead and across its volume-equivalent width.
    # Bin doubled angles because reversing extrusion does not rotate a fibre axis.
    R = np.asarray(frame["rotation"], float)
    origin = np.asarray(frame["origin"], float)
    require(
        R.shape == (3, 3)
        and np.allclose(R.T @ R, np.eye(3), atol=1e-7)
        and np.linalg.det(R) > 0
        and origin.shape == (3,)
        and np.isfinite(origin).all(),
        "Rigid build to installed transform required",
    )
    require(
        pitch >= a[:, 5].max() - 0.0001,
        "Grid finer than layer spacing needs vertical integration",
    )
    lo = np.r_[np.minimum(a[:, :2], a[:, 2:4]).min(0) - 1, 0.0]
    hi = np.r_[np.maximum(a[:, :2], a[:, 2:4]).max(0) + 1, a[:, 4].max()]
    shape = np.ceil((hi - lo) / pitch).astype(int)
    require(
        math.prod(map(int, shape)) < 15000000,
        "Local submodel or coarser global grid needed",
    )
    vol = np.zeros(shape)
    cs = np.zeros(shape)
    sn = np.zeros(shape)
    for b in np.array_split(a, 1 + len(a) // 1500):
        delta = b[:, 2:4] - b[:, :2]
        length = np.linalg.norm(delta, axis=1)
        angle = np.arctan2(delta[:, 1], delta[:, 0])
        V = b[:, 6] * math.pi * (float(meta["filament_diameter"]) / 2) ** 2
        w = V / (length * b[:, 5])
        require(w.max() < 2, "Unexpected bead width")
        n = np.ceil(length / min(0.16, pitch / 3)).astype(int)
        require(n.sum() < 2000000, "Sampling budget exceeded")
        ii = np.repeat(np.arange(len(n)), n)
        r = (np.arange(len(ii)) - np.repeat(n.cumsum() - n, n) + 0.5) / n[ii]
        mid = b[ii, :2] + delta[ii] * r[:, None]
        off = (delta[:, ::-1] * [-1, 1] * (w / length)[:, None])[ii]
        z = np.floor((b[ii, 4] - 0.5 * b[ii, 5]) / pitch).astype(int)
        for fraction in [-1 / 3, 0, 1 / 3]:
            x, y = np.floor((mid + off * fraction - lo[:2]) / pitch).astype(int).T
            mass = (V / n / 3)[ii]
            for dst, weight in [
                (vol, 1),
                (cs, np.cos(2 * angle[ii])),
                (sn, np.sin(2 * angle[ii])),
            ]:
                np.add.at(dst, (x, y, z), mass * weight)
    require(abs(vol.sum() / meta["part_mm3"] - 1) < 1e-6, "Lost extrusion")
    mask = vol >= 0.05 * pitch**3
    _, parts = label(mask)
    require(
        parts == 1,
        "Disconnected print regions. Use a separate single-part slice or refine grid",
    )
    cell = np.argwhere(mask)
    require(0 < len(cell) <= 150000, "Global CCX budget exceeded. Use local refinement")
    corner = np.array(
        [
            [0, 0, 0],
            [1, 0, 0],
            [1, 1, 0],
            [0, 1, 0],
            [0, 0, 1],
            [1, 0, 1],
            [1, 1, 1],
            [0, 1, 1],
        ]
    )
    xyz, idx = np.unique(
        (cell[:, None] + corner).reshape(-1, 3), axis=0, return_inverse=True
    )
    xyz = (xyz * pitch + lo - origin) @ R.T
    fill = np.clip(np.rint(vol[mask] / pitch**3 * 20), 1, 20).astype(int)
    theta = np.rint(np.arctan2(sn[mask], cs[mask]) * 6 / np.pi).astype(int) % 12
    err = fill.sum() / 20 * pitch**3 / meta["part_mm3"] - 1
    require(abs(err) < 0.15, "Excessive mapped volume loss")
    return xyz, idx.reshape(-1, 8), fill, theta, R, float(err)


def decks(out, model, cfg, card):
    x, t, fill, theta, R, err = model

    def select(box):
        lo, hi = np.asarray(box, float).reshape(2, 3)
        ids = np.flatnonzero(np.all((x >= lo) & (x <= hi), axis=1))
        require(
            len(ids) >= 3 and np.linalg.matrix_rank(x[ids] - x[ids[0]]) >= 2,
            "Insufficient pad nodes. Review voxel contact boxes",
        )
        return ids

    fixed = np.concatenate([select(b) for b in cfg["fixed"]])
    pads = [select(b) for b in cfg["pads"]]
    allids = np.concatenate([fixed, *pads])
    require(
        len(pads) > 0 and len(np.unique(allids)) == len(allids),
        "Empty or overlapping pads",
    )
    forces = {
        k: np.tile(np.array(val, float) / len(pads), (len(pads), 1))
        for k, val in cfg["loads_N"].items()
    }
    require(not forces.keys() & cfg.get("pad_cases", {}).keys(), "Repeated load name")
    forces.update(
        {k: np.asarray(v, float) for k, v in cfg.get("pad_cases", {}).items()}
    )
    require(
        bool(forces)
        and all(
            f.shape == (len(pads), 3) and np.isfinite(f).all() and np.linalg.norm(f) > 0
            for f in forces.values()
        ),
        "Invalid load cases",
    )
    np.savez_compressed(
        out / "grid.npz",
        x=x,
        t=t,
        fill=fill / 20,
        angle_deg=theta * 15,
        fixed=fixed,
        pads=np.concatenate(pads),
        pad_counts=list(map(len, pads)),
    )
    with (out / "mesh.inc").open("w") as f:
        print("*NODE,NSET=ALLN", file=f)
        np.savetxt(f, np.c_[np.arange(len(x)) + 1, x], fmt="%d,%.12g,%.12g,%.12g")
        print("*ELEMENT,TYPE=C3D8,ELSET=BODY", file=f)
        np.savetxt(f, np.c_[np.arange(len(t)) + 1, t + 1], fmt="%d", delimiter=",")
        print("*NSET,NSET=FIX", file=f)
        np.savetxt(f, fixed + 1, fmt="%d")
        for k in np.unique(theta):
            r = np.deg2rad(15 * k)
            u, v = (
                R @ np.array([np.cos(r), np.sin(r), 0]),
                R @ np.array([-np.sin(r), np.cos(r), 0]),
            )
            print(
                f"*ORIENTATION,NAME=A{k}",
                ",".join("%.10g" % i for i in [*u, *v]),
                sep="\n",
                file=f,
            )
        for k in np.unique(fill * 12 + theta):
            print(f"*ELSET,ELSET=S{k}", file=f)
            np.savetxt(f, np.flatnonzero(fill * 12 + theta == k) + 1, fmt="%d")
    with (out / "loads.inc").open("w") as f:
        print("*BOUNDARY\nFIX,1,3", file=f)
        for case in forces.values():
            print("*STEP\n*STATIC\n*CLOAD,OP=NEW", file=f)
            for ids, force in zip(pads, case):
                for i in ids:
                    for j, val in enumerate(force, 1):
                        if val:
                            print(f"{i + 1},{j},{val / len(ids):.12g}", file=f)
            print(
                "*NODE PRINT,NSET=ALLN\nU\n*NODE PRINT,NSET=FIX\nRF\n*EL PRINT,ELSET=BODY,GLOBAL=YES\nS\n*END STEP",
                file=f,
            )
    for name, values in card["cases"].items():
        require(name.isidentifier() and name.isascii(), "Invalid case name")
        with (out / (name + ".inp")).open("w") as f:
            print("*INCLUDE,INPUT=mesh.inc", file=f)
            for k in np.unique(fill):
                e = np.array(values, float)
                e[[0, 1, 2, 6, 7, 8]] *= k / 20
                print(
                    f"*MATERIAL,NAME=M{k}\n*ELASTIC,TYPE=ENGINEERING CONSTANTS",
                    ",".join("%.10g" % v for v in e[:8]),
                    "%.10g" % e[8],
                    sep="\n",
                    file=f,
                )
            for k in np.unique(fill * 12 + theta):
                print(
                    f"*SOLID SECTION,ELSET=S{k},MATERIAL=M{k // 12},ORIENTATION=A{k % 12}",
                    file=f,
                )
            print("*INCLUDE,INPUT=loads.inc", file=f)
    return fixed, pads, forces


def results(out, name, model, groups):
    x, t, fill, theta, R, err = model
    fixed, pads, forces = groups
    cases = {}
    with (out / (name + ".dat")).open() as f:

        def read(label, n):
            for line in f:
                if line.strip().startswith(label + " ("):
                    break
            else:
                raise ValueError("missing " + label)
            data = np.loadtxt(f, max_rows=n)
            require(len(data) == n and np.isfinite(data).all(), "Incomplete " + label)
            return data

        for key, F in forces.items():
            u = read("displacements", len(x))
            rf = read("forces", len(fixed))
            stress = read("stresses", 8 * len(t))
            require(
                np.array_equal(np.sort(u[:, 0]), np.arange(len(x)) + 1)
                and np.array_equal(np.sort(rf[:, 0]), np.sort(fixed) + 1)
                and np.array_equal(
                    np.sort(stress[:, 0]), np.repeat(np.arange(len(t)) + 1, 8)
                ),
                "Field ID mismatch",
            )
            u = u[u[:, 0].argsort(), 1:]
            r = rf[:, 1:]
            p = x[rf[:, 0].astype(int) - 1]
            C = np.array([x[g].mean(0) for g in pads])
            o = p.mean(0)
            scale = np.linalg.norm(F, axis=1).sum()
            fe = np.linalg.norm(F.sum(0) + r.sum(0)) / scale
            me = np.linalg.norm(
                np.cross(C - o, F).sum(0) + np.cross(p - o, r).sum(0)
            ) / (scale * np.linalg.norm(x - o, axis=1).max())
            require(
                max(fe, me) < 0.001
                and np.max(abs(u[fixed])) < 1e-7
                and sum(u[g].mean(0) @ v for g, v in zip(pads, F)) > 0,
                "Unbalanced solution",
            )
            s = stress[stress[:, 0].argsort(), 2:]
            a, b, c, xy, j, q = s.T
            vm = np.sqrt(
                0.5 * ((a - b) ** 2 + (b - c) ** 2 + (c - a) ** 2)
                + 3 * (xy * xy + j * j + q * q)
            )
            from riser_fields import layer_components

            opening, _, shear = layer_components(s, R[:, 2])
            np.savez_compressed(
                out / f"{name}_fields_{len(cases)}.npz",
                load=key,
                u_mm=u,
                vm_MPa=vm.reshape(-1, 8),
                opening_MPa=opening.reshape(-1, 8),
                shear_MPa=shear.reshape(-1, 8),
            )
            data = dict(
                force_error=fe, moment_error=me, max_mm=np.linalg.norm(u, axis=1).max()
            )
            for label, v in [("vm", vm), ("opening", opening), ("shear", shear)]:
                ix = v.argsort()
                w = np.repeat(fill, 8)[ix].cumsum()
                data[label + "_p99_MPa"] = v[ix[np.searchsorted(w, 0.99 * w[-1])]]
                data[label + "_peak_MPa"] = v.max()
            cases[key] = data
    return cases


def run(gcode, cfg, out, ccx="ccx", card=None):
    out.mkdir(parents=True, exist_ok=False)
    a, m = extract(gcode, out)
    c = material(m, card)
    spec = cfg["print_model"]
    require(
        spec["gcode_sha256"] == m["gcode_sha256"],
        "Slice changed or belongs to another candidate",
    )
    cfg = {**cfg, **{k: spec[k] for k in ("fixed", "pads") if k in spec}}
    sizes = spec.get("pitches_mm", [2.0, 1.5])
    require(
        len(sizes) >= 2 and all(u > v > 0 for u, v in zip(sizes, sizes[1:])),
        "At least two descending pitches required",
    )
    report = dict(
        status="comparative proxy only",
        strength_verified=False,
        cohesive_failure_model=False,
        material=c,
        slice=m,
        config=cfg,
        grids=[],
    )
    exe = Path(shutil.which(str(ccx)) or ccx).resolve(strict=True)
    for i, h in enumerate(sizes):
        d = out / f"grid{i}"
        d.mkdir()
        model = grid(a, m, h, spec)
        groups = decks(d, model, cfg, c)
        row = dict(pitch_mm=h, elements=len(model[1]), volume_error=model[-1], cases={})
        for name in c["cases"]:
            log = d / (name + ".log")
            with log.open("w") as f:
                subprocess.run(
                    [str(exe), name],
                    cwd=d,
                    stdout=f,
                    stderr=subprocess.STDOUT,
                    env={
                        **os.environ,
                        "OMP_NUM_THREADS": "2",
                        "OPENBLAS_NUM_THREADS": "1",
                    },
                    check=True,
                    timeout=1800,
                )
            s = log.read_text().upper()
            require(
                "JOB FINISHED" in s and "*WARNING" not in s and "*ERROR" not in s,
                "Check " + str(log),
            )
            row["cases"][name] = results(d, name, model, groups)
        report["grids"].append(row)
    left, right = report["grids"][-2:]
    report["mesh_change"] = {
        n: {
            q: {
                k: abs(left["cases"][n][q][k] - v) / max(abs(v), 1e-12)
                for k, v in vals.items()
                if not k.endswith("error")
            }
            for q, vals in loads.items()
        }
        for n, loads in right["cases"].items()
    }
    report["review_reasons"] = [
        "Published material proxy, no measured weld or failure response"
    ]
    if any(
        v > 0.10
        for loads in report["mesh_change"].values()
        for vals in loads.values()
        for k, v in vals.items()
        if "peak" not in k
    ):
        report["review_reasons"].append(
            "Mesh sensitive (>10% displacement or P99 change). Refine before ranking."
        )
    if any(abs(row["volume_error"]) > 0.05 for row in report["grids"]):
        report["review_reasons"].append(
            "Mapped volume differs by over 5%. Refine before ranking."
        )
    (out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    return report

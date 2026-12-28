"""Pure static torque on coplanar mount patches using a saved optimiser C3D10 mesh."""

from pathlib import Path
import os, json, argparse, subprocess, shutil
import numpy as np


def patches(x, boxes):
    groups = []
    for b in boxes:
        lo, hi = np.array(b, float).reshape(2, 3)
        ids = np.flatnonzero(((x >= lo) & (x <= hi)).all(axis=1))
        if len(ids) < 3 or np.linalg.matrix_rank(x[ids] - x[ids[0]]) < 2:
            raise ValueError("Invalid pad region")
        groups.append(ids)
    if not groups or len(np.unique(np.concatenate(groups))) != sum(map(len, groups)):
        raise ValueError("Missing or overlapping pads")
    return groups


def torque_forces(centres, axis, torque_nm):
    c = np.array(centres, float)
    a = np.asarray(axis, float)
    if (
        c.ndim != 2
        or c.shape[0] < 2
        or c.shape[1] != 3
        or a.shape != (3,)
        or not np.isfinite(c).all()
        or not np.isfinite(a).all()
        or not np.linalg.norm(a) > 0
        or not np.isfinite(torque_nm)
        or torque_nm == 0
    ):
        raise ValueError(
            "Use distinct coplanar pads, a normal axis and a finite nonzero torque"
        )
    a = a / np.linalg.norm(a)
    r = c - c.mean(0)
    if np.max(np.abs(r @ a)) > 1e-5 or np.sum(r * r) < 1e-8:
        raise ValueError(
            "Pad centres must lie in a common plane perpendicular to the requested axis"
        )
    target = 1000 * torque_nm * a
    force = np.cross(target, r) / np.sum(r * r)
    if np.linalg.norm(force.sum(0)) > 1e-9 * np.linalg.norm(force) or np.linalg.norm(
        np.cross(r, force).sum(0) - target
    ) > 1e-8 * np.linalg.norm(target):
        raise ValueError("Pure torque check failed")
    return force


def solve(src, out, axis, torque, ccx):
    cfg = json.loads((src / "config.json").read_text())
    srcinfo = json.loads((src / "source.json").read_text())
    mesh = np.load(src / "mesh.npz", allow_pickle=False)
    x, t, fix = mesh["x"], mesh["t"], mesh["fixed"]
    pads = patches(x, cfg["pads"])
    checks = [
        np.array_equal(np.concatenate(pads), mesh["pads"]),
        np.array_equal(np.concatenate(patches(x, cfg["fixed"])), fix),
        len(np.intersect1d(fix, mesh["pads"])) == 0,
        np.isfinite(x).all(),
        t.shape[1] == 10,
        t.min() >= 0,
        t.max() < len(x),
        np.all(mesh["vol"] > 0),
    ]
    if not all(checks):
        raise ValueError("Invalid mesh or support metadata")
    forces = torque_forces([x[ids].mean(0) for ids in pads], axis, torque)
    a = np.asarray(axis, float) / np.linalg.norm(axis)
    out.mkdir(parents=True, exist_ok=False)
    cfg.pop("loads_N", None)
    cfg["twist"] = {
        "axis": a.tolist(),
        "torque_Nm": torque,
        "pad_forces_N": forces.tolist(),
    }
    (out / "config.json").write_text(json.dumps(cfg, indent=2, allow_nan=False))
    (out / "source.json").write_text(json.dumps(srcinfo, allow_nan=False))
    shutil.copyfile(src / "mesh.npz", out / "mesh.npz")
    E, nu = cfg["E_MPa"], cfg["nu"]
    if not 0 < E < 1e9 or not 0 < nu < 0.5:
        raise ValueError("Check elastic constants")
    with (out / "part.inp").open("x") as f:

        def put(s):
            print(s, file=f)

        put("*NODE,NSET=ALLN")
        np.savetxt(f, np.c_[np.arange(1, len(x) + 1), x], fmt="%d,%.10g,%.10g,%.10g")
        put("*ELEMENT,TYPE=C3D10,ELSET=BODY")
        np.savetxt(f, np.c_[np.arange(1, len(t) + 1), t + 1], fmt="%d", delimiter=",")
        put("*NSET,NSET=FIX")
        np.savetxt(f, fix + 1, fmt="%d")
        put(
            f"*MATERIAL,NAME=TEST\n*ELASTIC\n{E:.8f},{nu:.8f}\n*SOLID SECTION,ELSET=BODY,MATERIAL=TEST\n*BOUNDARY\nFIX,1,3"
        )
        put("*STEP\n*STATIC\n*CLOAD,OP=NEW")
        for ids, force in zip(pads, forces):
            for n in ids:
                for j, v in enumerate(force, 1):
                    if v:
                        put(f"{n + 1},{j},{v / len(ids):.12g}")
        put(
            "*NODE PRINT,NSET=ALLN\nU\n*NODE PRINT,NSET=FIX\nRF\n*EL PRINT,ELSET=BODY\nS\n*END STEP"
        )
    binary = Path(shutil.which(ccx) or ccx).resolve(strict=True)
    with (out / "solver.log").open("x") as log:
        subprocess.run(
            [str(binary), "part"],
            cwd=out,
            env={**os.environ, "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "1"},
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=1800,
        )
    print(out, forces, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mount_case", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--axis", type=float, nargs=3, required=True)
    p.add_argument("--torque-nm", type=float, required=True)
    p.add_argument("--ccx", default="ccx")
    a = p.parse_args()
    solve(a.mount_case, a.out, a.axis, a.torque_nm, a.ccx)

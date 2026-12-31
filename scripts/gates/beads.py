"""Comparative C3D8 path model for explicitly loaded PLA Basic parts."""

from __future__ import annotations

from arcs import points
import ctypes as ct
import json
import math
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
from numpy.linalg import norm
from scipy.ndimage import label
from scipy.sparse import coo_matrix

HERE = Path(__file__).resolve().parent
PLA_CARD = HERE.parents[1] / "references/pla-basic.json"
DEFAULT_ORIGIN = np.zeros(3)
_NUM_RE = re.compile(r"([XYZE])([-0-9.]+)")


class CholmodFactor:
    def __init__(self, A):
        if not os.getenv("PRINT_CHOLMOD"):
            from scipy.sparse.linalg import splu

            self._lu = splu(A.tocsc())
            return
        self._lib = ct.CDLL(os.environ["PRINT_CHOLMOD"])
        A = A.tocsc()
        A.sort_indices()
        indptr = np.ascontiguousarray(A.indptr, dtype=np.int32)
        indices = np.ascontiguousarray(A.indices, dtype=np.int32)
        data = np.ascontiguousarray(A.data, dtype=np.float64)
        self._n = A.shape[0]
        rc = self._lib.factor(
            self._n,
            A.nnz,
            ct.c_void_p(indptr.ctypes.data),
            ct.c_void_p(indices.ctypes.data),
            ct.c_void_p(data.ctypes.data),
        )
        if rc != 0:
            raise RuntimeError(f"CHOLMOD factorization failed (rc={rc})")

    def solve(self, b: np.ndarray) -> np.ndarray:
        if hasattr(self, "_lu"):
            return self._lu.solve(b)
        b = np.ascontiguousarray(b, dtype=np.float64)
        x = np.empty(self._n, dtype=np.float64)
        rc = self._lib.solve(ct.c_void_p(b.ctypes.data), ct.c_void_p(x.ctypes.data))
        if rc != 0:
            raise RuntimeError(f"CHOLMOD solve failed (rc={rc})")
        return x

    def close(self) -> None:
        if hasattr(self, "_lib"):
            self._lib.cleanup()


def parse_gcode_segments(gcode_path: Path) -> tuple[np.ndarray, dict]:
    """Extract all part extrusion segments (x0, y0, x1, y1, z_top, layer_h, e_mm)."""
    raw = gcode_path.read_text(encoding="utf-8", errors="replace")
    m_diam = re.search(r"^; filament_diameter = ([\d.]+)", raw, re.M)
    diam = float(m_diam.group(1)) if m_diam else 1.75
    m_dens = re.search(r"^; filament_density = ([\d.]+)", raw, re.M)
    dens = float(m_dens.group(1)) if m_dens else 1.26

    data: list[tuple[float, float, float, float, float, float, float]] = []
    feat = "Custom"
    x = y = z = 0.0
    z_height = 0.0
    layer_h = 0.28
    in_layer = False
    abs_e = False
    e_pos = 0.0
    skip_feats = {
        "Custom",
        "Brim",
        "Skirt",
        "Support",
        "Support interface",
        "Support transition",
        "Prime tower",
    }

    for line in raw.splitlines():
        if line.startswith(";"):
            if line.startswith("; CHANGE_LAYER"):
                in_layer = True
            elif line.startswith("; Z_HEIGHT:"):
                z_height = float(line.split(":", 1)[1])
            elif line.startswith("; LAYER_HEIGHT:"):
                layer_h = float(line.split(":", 1)[1])
            elif line.startswith("; FEATURE:"):
                feat = line[10:].strip()
            continue
        if line.startswith("M82"):
            abs_e = True
            continue
        if line.startswith("M83"):
            abs_e = False
            continue
        if line.startswith("G92 "):
            for ax, val in _NUM_RE.findall(line.split(";", 1)[0]):
                if ax == "E":
                    e_pos = float(val)
            continue
        if not in_layer or not line.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
            continue
        code = line.split(";", 1)[0]
        nx, ny, nz = x, y, z
        de = 0.0
        for ax, val in _NUM_RE.findall(code):
            v = float(val)
            if ax == "X":
                nx = v
            elif ax == "Y":
                ny = v
            elif ax == "Z":
                nz = v
            elif ax == "E":
                if abs_e:
                    de = v - e_pos
                    e_pos = v
                else:
                    de = v
        if de > 0 and feat not in skip_feats and z_height > 0:
            if code.startswith(("G2 ", "G3 ")):
                steps = points(code, x, y, nx, ny)
                for px, py in steps:
                    data.append((x, y, px, py, z_height, layer_h, de / len(steps)))
                    x, y = px, py
            elif nx != x or ny != y:
                data.append((x, y, nx, ny, z_height, layer_h, de))
        x, y, z = nx, ny, nz

    segs = np.asarray(data, dtype=np.float64)
    if len(segs) == 0:
        raise ValueError(f"No extrusion segments parsed from {gcode_path}")
    area = math.pi * (diam / 2.0) ** 2
    part_mm3 = float(segs[:, 6].sum() * area)
    meta = {
        "filament_diameter": diam,
        "filament_density": dens,
        "segments": len(segs),
        "part_mm3": part_mm3,
        "part_grams": part_mm3 * dens / 1000.0,
    }
    return segs, meta


def voxelize_paths(
    segs: np.ndarray, meta: dict, pitch: float, origin: np.ndarray = DEFAULT_ORIGIN
) -> dict:
    """Map extruded beads onto a 3D voxel grid with fill fraction and 15-deg orientation."""
    lo = np.array(
        [
            min(segs[:, 0].min(), segs[:, 2].min()) - pitch,
            min(segs[:, 1].min(), segs[:, 3].min()) - pitch,
            0.0,
        ]
    )
    hi = np.array(
        [
            max(segs[:, 0].max(), segs[:, 2].max()) + pitch,
            max(segs[:, 1].max(), segs[:, 3].max()) + pitch,
            segs[:, 4].max() + 0.01,
        ]
    )
    shape = np.ceil((hi - lo) / pitch).astype(int)
    vol = np.zeros(shape, dtype=np.float64)
    cs = np.zeros(shape, dtype=np.float64)
    sn = np.zeros(shape, dtype=np.float64)

    fil_area = math.pi * (meta["filament_diameter"] / 2.0) ** 2
    step_target = min(0.25, pitch / 3.0)

    for chunk in np.array_split(segs, max(1, len(segs) // 2000)):
        delta = chunk[:, 2:4] - chunk[:, :2]
        length = np.linalg.norm(delta, axis=1)
        valid = length > 1e-6
        if not np.all(valid):
            chunk, delta, length = chunk[valid], delta[valid], length[valid]
        angle = np.arctan2(delta[:, 1], delta[:, 0])
        V = chunk[:, 6] * fil_area
        w = np.clip(V / (length * chunk[:, 5]), 0.1, 1.5)
        n = np.maximum(1, np.ceil(length / step_target).astype(int))
        ii = np.repeat(np.arange(len(n)), n)
        r = (np.arange(len(ii)) - np.repeat(n.cumsum() - n, n) + 0.5) / n[ii]
        mid = chunk[ii, :2] + delta[ii] * r[:, None]
        off = (delta[:, ::-1] * np.array([-1.0, 1.0]) * (w / length)[:, None])[ii]
        z_idx = np.clip(
            np.floor((chunk[ii, 4] - 0.5 * chunk[ii, 5]) / pitch).astype(int),
            0,
            shape[2] - 1,
        )
        mass = (V / n / 3.0)[ii]
        c2 = np.cos(2.0 * angle[ii])
        s2 = np.sin(2.0 * angle[ii])
        for frac in (-1.0 / 3.0, 0.0, 1.0 / 3.0):
            xy = np.floor((mid + off * frac - lo[:2]) / pitch).astype(int)
            xi = np.clip(xy[:, 0], 0, shape[0] - 1)
            yi = np.clip(xy[:, 1], 0, shape[1] - 1)
            np.add.at(vol, (xi, yi, z_idx), mass)
            np.add.at(cs, (xi, yi, z_idx), mass * c2)
            np.add.at(sn, (xi, yi, z_idx), mass * s2)

    cell_vol = pitch**3
    mask = vol >= 0.05 * cell_vol
    labeled, n_parts = label(mask)
    if n_parts > 1:
        # Keep the largest connected component (drops tiny stray purge/wipe voxels if any)
        counts = np.bincount(labeled.ravel())
        counts[0] = 0
        main_id = int(counts.argmax())
        dropped_vol = float(vol[mask & (labeled != main_id)].sum())
        if dropped_vol / meta["part_mm3"] > 0.01:
            raise ValueError(
                f"Disconnected print regions ({n_parts} parts, dropped {dropped_vol:.1f} mm3)"
            )
        mask = labeled == main_id

    cells = np.argwhere(mask)
    corners = np.array(
        [
            [0, 0, 0],
            [1, 0, 0],
            [1, 1, 0],
            [0, 1, 0],
            [0, 0, 1],
            [1, 0, 1],
            [1, 1, 1],
            [0, 1, 1],
        ],
        dtype=int,
    )
    grid_nodes, inv = np.unique(
        (cells[:, None, :] + corners[None, :, :]).reshape(-1, 3),
        axis=0,
        return_inverse=True,
    )
    nodes = grid_nodes * pitch + lo - origin
    elems = inv.reshape(-1, 8)
    fill = np.clip(vol[mask] / cell_vol, 0.05, 1.0)
    theta = np.rint(np.arctan2(sn[mask], cs[mask]) * 6.0 / np.pi).astype(int) % 12
    mapped_mm3 = float((fill * cell_vol).sum())
    vol_err = mapped_mm3 / meta["part_mm3"] - 1.0

    return {
        "nodes": nodes,
        "elems": elems,
        "fill": fill,
        "theta": theta,
        "pitch": pitch,
        "vol_err": vol_err,
        "mapped_mm3": mapped_mm3,
    }


def _ortho_D(constants: list[float]) -> np.ndarray:
    """Build 6x6 orthotropic stiffness matrix in Voigt order [xx, yy, zz, xy, yz, xz]."""
    E1, E2, E3, nu12, nu13, nu23, G12, G13, G23 = constants
    S = np.zeros((6, 6), dtype=np.float64)
    S[0, 0] = 1.0 / E1
    S[1, 1] = 1.0 / E2
    S[2, 2] = 1.0 / E3
    S[0, 1] = S[1, 0] = -nu12 / E1
    S[0, 2] = S[2, 0] = -nu13 / E1
    S[1, 2] = S[2, 1] = -nu23 / E2
    S[3, 3] = 1.0 / G12
    S[4, 4] = 1.0 / G23
    S[5, 5] = 1.0 / G13
    return np.linalg.inv(S)


def _rotate_D_z(D0: np.ndarray, angle_rad: float) -> np.ndarray:
    """Rotate 6x6 stiffness matrix around Z by angle_rad (Voigt: xx, yy, zz, xy, yz, xz)."""
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    # Strain transformation T_eps maps global engineering strain -> local engineering strain
    T = np.array(
        [
            [c * c, s * s, 0.0, c * s, 0.0, 0.0],
            [s * s, c * c, 0.0, -c * s, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
            [-2 * c * s, 2 * c * s, 0.0, c * c - s * s, 0.0, 0.0],
            [0.0, 0.0, 0.0, 0.0, c, -s],
            [0.0, 0.0, 0.0, 0.0, s, c],
        ],
        dtype=np.float64,
    )
    return T.T @ D0 @ T


def _c3d8_B(xi: float, eta: float, zeta: float, h: float) -> np.ndarray:
    """6x24 strain-displacement matrix B for an axis-aligned cube of side h."""
    signs = np.array(
        [
            [-1, -1, -1],
            [1, -1, -1],
            [1, 1, -1],
            [-1, 1, -1],
            [-1, -1, 1],
            [1, -1, 1],
            [1, 1, 1],
            [-1, 1, 1],
        ],
        dtype=np.float64,
    )
    inv_J = 2.0 / h
    B = np.zeros((6, 24), dtype=np.float64)
    for a in range(8):
        sx, sy, sz = signs[a]
        dNx = 0.125 * sx * (1.0 + sy * eta) * (1.0 + sz * zeta) * inv_J
        dNy = 0.125 * sy * (1.0 + sx * xi) * (1.0 + sz * zeta) * inv_J
        dNz = 0.125 * sz * (1.0 + sx * xi) * (1.0 + sy * eta) * inv_J
        c = 3 * a
        B[0, c] = dNx
        B[1, c + 1] = dNy
        B[2, c + 2] = dNz
        B[3, c] = dNy
        B[3, c + 1] = dNx
        B[4, c + 1] = dNz
        B[4, c + 2] = dNy
        B[5, c] = dNz
        B[5, c + 2] = dNx
    return B


def origin_from_3mf(
    project_3mf: Path,
    target: str,
    installed_center_xy: tuple[float, float] = (0.0, 0.0),
    installed_min_z: float = 0.0,
) -> np.ndarray:
    """Derive exact bed-to-installed origin [ox, oy, oz] from a Bambu 3MF <item transform>.

    Assumes identity rotation (standard flat bed placement). Returns origin such that:
        p_installed = p_bed - origin
    """
    with zipfile.ZipFile(project_3mf) as z:
        model = ET.fromstring(z.read("Metadata/model_settings.config"))
        main = ET.fromstring(z.read("3D/3dmodel.model"))
    oid = None
    for obj in model.findall("object"):
        name = next(
            (
                m.get("value", "")
                for m in obj.findall("metadata")
                if m.get("key") == "name"
            ),
            "",
        )
        if target in (obj.attrib.get("id", ""), name, Path(name).stem):
            oid = obj.attrib["id"]
            break
    if oid is None:
        raise ValueError(f"Object {target!r} not found in {project_3mf.name}")
    for item in main.findall(".//{*}item"):
        if item.attrib.get("objectid") == oid:
            vals = [float(v) for v in (item.attrib.get("transform") or "").split()]
            if len(vals) != 12:
                raise ValueError(f"Invalid transform on object {oid}")
            if vals[:9] != [1, 0, 0, 0, 1, 0, 0, 0, 1]:
                raise ValueError("Provide installed loads transformed to bed axes")
            tx, ty = vals[9], vals[10]
            return np.array(
                [
                    tx - installed_center_xy[0],
                    ty - installed_center_xy[1],
                    -installed_min_z,
                ],
                dtype=float,
            )
    raise ValueError(f"No <item> for object {oid} in {project_3mf.name}")


def _solve_generic_loads(vox: dict, constants: list[float], loads_cfg: dict) -> dict:
    """Solve orthotropic C3D8 from a generic loads.json spec (fixed/pads boxes + loads_N/pad_cases)."""
    nodes = vox["nodes"]
    elems = vox["elems"]
    fill = vox["fill"]
    theta = vox["theta"]
    h = vox["pitch"]
    n_nodes = len(nodes)
    n_elems = len(elems)

    D0 = _ortho_D(constants)
    gp = 1.0 / math.sqrt(3.0)
    gauss_pts = [(a, b, c) for a in (-gp, gp) for b in (-gp, gp) for c in (-gp, gp)]
    B_gp = [_c3d8_B(xi, eta, zeta, h) for xi, eta, zeta in gauss_pts]
    detJ = (h / 2.0) ** 3

    D_bins = np.array([_rotate_D_z(D0, math.radians(15.0 * k)) for k in range(12)])
    Ke_unit = np.zeros((12, 24, 24), dtype=np.float64)
    for k in range(12):
        Dk = D_bins[k]
        acc = np.zeros((24, 24), dtype=np.float64)
        for Bg in B_gp:
            acc += (Bg.T @ Dk @ Bg) * detJ
        Ke_unit[k] = acc

    dofs = (3 * elems[:, :, None] + np.arange(3)[None, None, :]).reshape(n_elems, 24)
    rows_list, cols_list, vals_list = [], [], []
    for start in range(0, n_elems, 4000):
        end = min(n_elems, start + 4000)
        d_c = dofs[start:end]
        ke_c = Ke_unit[theta[start:end]] * fill[start:end, None, None]
        rows_list.append(np.repeat(d_c, 24, axis=1).ravel())
        cols_list.append(np.tile(d_c, (1, 24)).ravel())
        vals_list.append(ke_c.ravel())

    K = coo_matrix(
        (
            np.concatenate(vals_list),
            (np.concatenate(rows_list), np.concatenate(cols_list)),
        ),
        shape=(3 * n_nodes, 3 * n_nodes),
    ).tocsc()

    z_planes = np.unique(np.round(nodes[:, 2], 5))
    snap_z = loads_cfg.get("snap_z")
    z_snap_plane = (
        float(z_planes[np.argmin(np.abs(z_planes - float(snap_z)))])
        if snap_z is not None
        else None
    )

    def select_box(box: list[float]) -> np.ndarray:
        lo, hi = np.asarray(box[:3], float), np.asarray(box[3:], float)
        if z_snap_plane is not None and lo[2] <= float(snap_z) <= hi[2]:
            mask = (
                (nodes[:, 0] >= lo[0])
                & (nodes[:, 0] <= hi[0])
                & (nodes[:, 1] >= lo[1])
                & (nodes[:, 1] <= hi[1])
                & (np.abs(nodes[:, 2] - z_snap_plane) < 1e-3)
            )
        else:
            mask = np.all((nodes >= lo) & (nodes <= hi), axis=1)
        ids = np.flatnonzero(mask)
        if len(ids) < 3:
            raise ValueError(f"Insufficient nodes ({len(ids)}) in box {box}")
        return ids

    fixed_ids = np.unique(np.concatenate([select_box(b) for b in loads_cfg["fixed"]]))
    pads = [select_box(b) for b in loads_cfg["pads"]]
    if any(np.intersect1d(fixed_ids, p).size for p in pads):
        raise ValueError("Loaded nodes overlap restraints")
    fix_mask = np.zeros(n_nodes, dtype=bool)
    fix_mask[fixed_ids] = True

    forces_map: dict[str, np.ndarray] = {}
    for cname, vec in loads_cfg.get("loads_N", {}).items():
        f_arr = np.zeros_like(nodes)
        per_pad = np.asarray(vec, float) / len(pads)
        for pids in pads:
            f_arr[pids] += per_pad / len(pids)
        forces_map[cname] = f_arr
    for cname, pvecs in loads_cfg.get("pad_cases", {}).items():
        f_arr = np.zeros_like(nodes)
        if len(pvecs) != len(pads) or cname in forces_map:
            raise ValueError("Invalid pad case")
        for pids, vec in zip(pads, pvecs):
            f_arr[pids] += np.asarray(vec, float) / len(pids)
        forces_map[cname] = f_arr
    if not forces_map:
        raise ValueError("loads_cfg must define loads_N or pad_cases")

    free = np.repeat(~fix_mask, 3)
    lu = CholmodFactor(K[free][:, free])
    B_c = _c3d8_B(0.0, 0.0, 0.0, h)
    S_unit = np.einsum("kij,jl->kil", D_bins, B_c)
    bead_ang = np.deg2rad(15.0 * theta)
    cos_b = np.cos(bead_ang)
    sin_b = np.sin(bead_ang)
    cos2_b = cos_b * cos_b
    sin2_b = sin_b * sin_b
    sc2_b = 2.0 * sin_b * cos_b

    def eval_case(f_vec: np.ndarray) -> dict:
        f_flat = f_vec.ravel()
        if not np.isfinite(f_flat).all() or not norm(f_flat):
            raise ValueError("Invalid load")
        u = np.zeros(3 * n_nodes, dtype=np.float64)
        u[free] = lu.solve(f_flat[free])
        rel_err = float(norm((K @ u - f_flat)[free]) / norm(f_flat))
        if not math.isfinite(rel_err) or rel_err >= 1e-5:
            raise RuntimeError(f"High solver residual {rel_err:.2e}")
        sig = np.einsum("eij,ej->ei", S_unit[theta], u[dofs]) * fill[:, None]
        sx, sy, sz, txy, tyz, txz = sig.T
        vm = np.sqrt(
            0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2)
            + 3.0 * (txy**2 + tyz**2 + txz**2)
        )
        opening = np.maximum(sz, 0.0)
        inter_shear = np.hypot(txz, tyz)

        # Bead-orientation vs. stress alignment across top 10% (p90+) von Mises voxels
        sig_par = sx * cos2_b + sy * sin2_b + txy * sc2_b
        sig_perp = sx * sin2_b + sy * cos2_b - txy * sc2_b
        p90_thresh = float(np.percentile(vm, 90.0))
        top_mask = vm >= p90_thresh
        peak_voxels = int(top_mask.sum())
        par_mag = np.abs(sig_par[top_mask])
        perp_mag = np.abs(sig_perp[top_mask])
        z_open = np.maximum(sz[top_mask], 0.0)
        is_z = (z_open > par_mag) & (z_open > perp_mag)
        is_perp = (~is_z) & (perp_mag > par_mag)
        is_par = (~is_z) & (~is_perp)
        aligned_pct = round(100.0 * float(is_par.sum()) / peak_voxels, 1)
        cross_bead_pct = round(100.0 * float(is_perp.sum()) / peak_voxels, 1)
        z_opening_pct = round(100.0 * float(is_z.sum()) / peak_voxels, 1)
        bead_alignment = {
            "peak_voxels": peak_voxels,
            "aligned_pct": aligned_pct,
            "cross_bead_pct": cross_bead_pct,
            "z_opening_pct": z_opening_pct,
            "weak_alignment": bool(
                aligned_pct < 50.0 and (cross_bead_pct + z_opening_pct) > 50.0
            ),
        }

        def wp99(arr: np.ndarray) -> float:
            idx = arr.argsort()
            cw = fill[idx].cumsum()
            return float(arr[idx[np.searchsorted(cw, 0.99 * cw[-1])]])

        U = u.reshape(-1, 3)
        return {
            "max_mm": round(float(norm(U, axis=1).max()), 4),
            "vm_p99_MPa": round(wp99(vm), 3),
            "vm_peak_MPa": round(float(vm.max()), 3),
            "opening_p99_MPa": round(wp99(opening), 3),
            "opening_peak_MPa": round(float(opening.max()), 3),
            "shear_p99_MPa": round(wp99(inter_shear), 3),
            "residual": rel_err,
            "bead_alignment": bead_alignment,
        }

    try:
        solved = {cname: eval_case(f_vec) for cname, f_vec in forces_map.items()}
    finally:
        lu.close()

    return {
        "elements": n_elems,
        "nodes": n_nodes,
        "fixed_nodes": int(fix_mask.sum()),
        "pad_nodes": [len(ids) for ids in pads],
        "pad_centres_mm": [nodes[ids].mean(axis=0).tolist() for ids in pads],
        "snap_plane_mm": z_snap_plane,
        **solved,
    }


def solve_loads_config(
    gcode_path: Path,
    loads_cfg: dict,
    pitches: tuple[float, ...] = (2.5,),
    cases: tuple[str, ...] = ("nominal",),
) -> dict:
    """Solve any printed part using a generic loads.json dictionary."""
    t0 = time.monotonic()

    def vector(v):
        a = np.asarray(v, dtype=float)
        if a.shape != (3,) or not np.isfinite(a).all():
            raise ValueError("Each origin and force must be three finite numbers")

    vector(loads_cfg["origin"])
    if not loads_cfg["fixed"] or not loads_cfg["pads"]:
        raise ValueError("Both fixed and loaded regions are required")
    for box in loads_cfg["fixed"] + loads_cfg["pads"]:
        if (
            len(box) != 6
            or not np.isfinite(box).all()
            or any(a > b for a, b in zip(box[:3], box[3:]))
        ):
            raise ValueError("Invalid contact box")
    for force in loads_cfg.get("loads_N", {}).values():
        vector(force)
    for forces in loads_cfg.get("pad_cases", {}).values():
        for force in forces:
            vector(force)
    card = json.loads(PLA_CARD.read_text())
    segs, meta = parse_gcode_segments(gcode_path)
    origin = np.asarray(loads_cfg.get("origin", [0.0, 0.0, 0.0]), dtype=float)
    grids = []
    for h in pitches:
        if not math.isfinite(h) or h <= 0:
            raise ValueError("Invalid grid pitch")
        vox = voxelize_paths(segs, meta, h, origin=origin)
        vol_err_pct = round(100.0 * vox["vol_err"], 2)
        row = {
            "pitch_mm": h,
            "elements": len(vox["elems"]),
            "nodes": len(vox["nodes"]),
            "vol_err_pct": vol_err_pct,
            "vol_ok": abs(vox["vol_err"]) <= 0.05,
            "mean_fill": round(float(vox["fill"].mean()), 4),
            "cases": {},
        }
        for cname in cases:
            row["cases"][cname] = _solve_generic_loads(
                vox, card["cases"][cname], loads_cfg
            )
        grids.append(row)
    return {
        "part": loads_cfg.get("name", "custom"),
        "gcode": str(gcode_path),
        "part_grams_gcode": round(meta["part_grams"], 2),
        "segments": meta["segments"],
        "elapsed_s": round(time.monotonic() - t0, 2),
        "grids": grids,
    }

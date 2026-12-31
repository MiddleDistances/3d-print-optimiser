"""Optimiser-ready Bambu Studio CLI for single-plate 3MFs. JSON on stdout.

Evaluates unchanged Bambu Studio 3MF projects or patched variants (global
settings, per-object overrides, STL mesh swaps, and single-object plate
screening via --only / --skip-objects) using the installed Bambu Studio
executable with isolated --datadir, parallel workers, and concurrency-safe
content-addressed caching.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from pathlib import Path

from arcs import points
import archive
import defaults
from archive import sha256 as digest
import printability
import reliable

MIXED_SCALE_WARNING = (
    "Mixed-scale plate: tiny part (<250 mm²) shares a plate with a ≥10× larger part; "
    "consider splitting tiny keys/pins onto a separate precision plate"
)

ENGINE = defaults.engine()
FIELDS = """printer_settings_id print_settings_id filament_settings_id nozzle_diameter
curr_bed_type layer_height filament_max_volumetric_speed wall_loops wall_generator
sparse_infill_density sparse_infill_pattern infill_direction bridge_speed enable_support support_type nozzle_volume_type""".split()

_MODEL_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_PROD_NS = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
_BAMBU_NS = "http://schemas.bambulab.com/package/2021"
ET.register_namespace("", _MODEL_NS)
ET.register_namespace("p", _PROD_NS)
ET.register_namespace("BambuStudio", _BAMBU_NS)

_FEED_RE = re.compile(r" F([0-9.]+)")
_NUM_RE = re.compile(r"([XYZE])([-0-9.]+)")
_STDERR_ERR_RE = re.compile(r"\[(error|fatal)\]", re.IGNORECASE)


def _attr(elem: ET.Element, name: str) -> str | None:
    for k, v in elem.attrib.items():
        if k == name or k.rsplit("}", 1)[-1] == name:
            return v
    return None


def _read_stl(
    path: Path,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Read binary or ASCII STL into deduplicated (vertices, triangles)."""
    raw = path.read_bytes()
    is_binary = False
    if len(raw) >= 84:
        tri_count = struct.unpack_from("<I", raw, 80)[0]
        if 84 + tri_count * 50 == len(raw):
            is_binary = True

    verts: list[tuple[float, float, float]] = []
    vmap: dict[tuple[float, float, float], int] = {}
    tris: list[tuple[int, int, int]] = []

    def add_v(x: float, y: float, z: float) -> int:
        key = (round(x, 6), round(y, 6), round(z, 6))
        idx = vmap.get(key)
        if idx is None:
            idx = len(verts)
            vmap[key] = idx
            verts.append((x, y, z))
        return idx

    if is_binary:
        tri_count = struct.unpack_from("<I", raw, 80)[0]
        offset = 84
        for _ in range(tri_count):
            _, _, _, x1, y1, z1, x2, y2, z2, x3, y3, z3, _ = struct.unpack_from(
                "<12fH", raw, offset
            )
            offset += 50
            tris.append((add_v(x1, y1, z1), add_v(x2, y2, z2), add_v(x3, y3, z3)))
    else:
        text = raw.decode("utf-8", errors="replace")
        cur: list[int] = []
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("vertex "):
                parts = s.split()
                cur.append(add_v(float(parts[1]), float(parts[2]), float(parts[3])))
                if len(cur) == 3:
                    tris.append((cur[0], cur[1], cur[2]))
                    cur = []
    if not verts or not tris:
        raise ValueError(f"Empty or unreadable STL: {path}")
    return verts, tris


def _build_object_model_xml(
    orig_bytes: bytes,
    verts: list[tuple[float, float, float]],
    tris: list[tuple[int, int, int]],
) -> bytes:
    """Replace <mesh> inside a 3D/Objects/object_N.model while preserving ids/UUIDs."""
    root = ET.fromstring(orig_bytes)
    mesh = root.find(f".//{{{_MODEL_NS}}}mesh")
    if mesh is None:
        raise ValueError("Target 3MF object model has no <mesh> element")
    mesh.clear()
    v_el = ET.SubElement(mesh, f"{{{_MODEL_NS}}}vertices")
    for x, y, z in verts:
        ET.SubElement(
            v_el, f"{{{_MODEL_NS}}}vertex", x=f"{x:.7g}", y=f"{y:.7g}", z=f"{z:.7g}"
        )
    t_el = ET.SubElement(mesh, f"{{{_MODEL_NS}}}triangles")
    for v1, v2, v3 in tris:
        ET.SubElement(
            t_el, f"{{{_MODEL_NS}}}triangle", v1=str(v1), v2=str(v2), v3=str(v3)
        )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def inspect_project(path: Path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if len(set(names)) != len(names):
            raise ValueError("Duplicate archive members")
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        model = ET.fromstring(z.read("Metadata/model_settings.config"))
    defaults.validate(cfg)
    plates = model.findall("plate")
    if len(plates) != 1 or not model.findall("object"):
        raise ValueError("Expected one populated plate per project")
    if (
        cfg.get("post_process")
        or len(cfg["filament_settings_id"]) < 1
        or len(cfg["nozzle_diameter"]) != 1
    ):
        raise ValueError(
            "Requires at least one filament, one nozzle and no post-processing"
        )

    # Map object_id -> identify_id from <plate><model_instance>
    identify_by_oid: dict[str, list[str]] = defaultdict(list)
    for inst in plates[0].findall("model_instance"):
        meta = {
            m.get("key"): m.get("value")
            for m in inst.findall("metadata")
            if m.get("key")
        }
        if "object_id" in meta and "identify_id" in meta:
            identify_by_oid[meta["object_id"]].append(meta["identify_id"])

    objects = {}
    for obj in model.findall("object"):
        oid = obj.attrib["id"]
        obj_meta = {
            m.get("key"): m.get("value")
            for m in obj.findall("metadata")
            if m.get("key")
        }
        parts = []
        for part in obj.findall("part"):
            p_meta = {
                m.get("key"): m.get("value")
                for m in part.findall("metadata")
                if m.get("key")
            }
            entry = {
                "id": part.attrib.get("id"),
                "subtype": part.attrib.get("subtype"),
                **p_meta,
            }
            parts.append(entry)
        if any(p.get("subtype") != "normal_part" for p in parts):
            obj_meta["_parts"] = parts
        if identify_by_oid.get(oid):
            obj_meta["_identify_ids"] = identify_by_oid[oid]
        objects[oid] = obj_meta

    expected = {}
    # Some single-spool P2S projects retain a value for each nozzle option.
    # Compare the actual Standard option only when explicitly identified.
    for key in dict.fromkeys(FIELDS + defaults.FIELDS):
        value = cfg[key]
        if isinstance(value, list):
            filament_keys = {
                "filament_max_volumetric_speed",
                "filament_flow_ratio",
                "nozzle_temperature",
                "nozzle_temperature_initial_layer",
            }
            process_keys = {
                "bridge_speed",
                "inner_wall_speed",
                "outer_wall_speed",
                "sparse_infill_speed",
                "travel_speed",
                "default_acceleration",
            }
            variants = cfg.get(
                "filament_extruder_variant"
                if key in filament_keys
                else "print_extruder_variant",
                [],
            )
            if (
                key in filament_keys | process_keys
                and len(cfg["filament_settings_id"]) == 1
                and cfg.get("nozzle_volume_type") == ["Standard"]
                and len(variants) == len(value) > 1
                and variants[0] == "Direct Drive Standard"
                and variants.count("Direct Drive Standard") == 1
            ):
                value = value[:1]
            expected[key] = value[0] if len(value) == 1 else list(value)
        else:
            expected[key] = value

    def _f(key: str, default: float) -> float:
        val = cfg.get(key, default)
        if isinstance(val, list):
            val = val[0]
        return float(val) if val not in (None, "") else default

    def _flist(key: str, default: float, count: int) -> list[float]:
        val = cfg.get(key, default)
        if isinstance(val, list):
            vals = [float(v) if v not in (None, "") else default for v in val]
            if len(vals) < count:
                vals.extend([vals[-1] if vals else default] * (count - len(vals)))
            return vals[:count]
        single = float(val) if val not in (None, "") else default
        return [single] * count

    n_fil = len(cfg["filament_settings_id"])
    default_lw = _f("line_width", 0.42)
    diff_sys = cfg.get("different_settings_to_system") or []
    proc_overrides = set(filter(None, diff_sys[0].split(";"))) if diff_sys else set()
    gui_parity_missing = []
    if str(cfg.get("enable_support", "0")) == "1":
        for req_key in ("enable_support", "support_type"):
            if req_key not in proc_overrides:
                gui_parity_missing.append(req_key)

    max_vol_val = expected["filament_max_volumetric_speed"]
    max_vol_num = (
        float(max_vol_val[0]) if isinstance(max_vol_val, list) else float(max_vol_val)
    )
    mixed_scale_plate = False
    try:
        mixed_scale_plate = bool(archive.audit_archive(path).get("mixed_scale_plate"))
    except ValueError:
        pass
    filament_meta = {
        "filament_count": n_fil,
        "filament_ids": list(cfg["filament_settings_id"]),
        "diameter_mm": _f("filament_diameter", 1.75),
        "density_g_cm3": _f("filament_density", 1.26),
        "diameters_mm": _flist("filament_diameter", 1.75, n_fil),
        "densities_g_cm3": _flist("filament_density", 1.26, n_fil),
        "max_volumetric_speed": max_vol_num,
        "layer_height": float(expected["layer_height"]),
        "line_width": default_lw,
        "gui_parity_missing": gui_parity_missing,
        "mixed_scale_plate": mixed_scale_plate,
        "feature_line_widths": {
            "Outer wall": _f("outer_wall_line_width", default_lw),
            "Inner wall": _f("inner_wall_line_width", default_lw),
            "Sparse infill": _f("sparse_infill_line_width", default_lw),
            "Internal solid infill": _f("internal_solid_infill_line_width", default_lw),
            "Top surface": _f("top_surface_line_width", default_lw),
            "Bottom surface": _f("line_width", default_lw),
            "Support": _f("support_line_width", default_lw),
        },
    }
    return cfg["version"], expected, objects, filament_meta


def patch_project(
    src: Path,
    dst: Path,
    set_globals: list[str],
    set_objects: list[str],
    swaps: list[str],
) -> None:
    """Create a patched copy of a Bambu 3MF with global, object, and mesh overrides."""
    with zipfile.ZipFile(src) as z:
        files = {name: z.read(name) for name in z.namelist()}

    cfg = json.loads(files["Metadata/project_settings.config"])
    model = ET.fromstring(files["Metadata/model_settings.config"])
    main = ET.fromstring(files["3D/3dmodel.model"])

    # 1. Global overrides
    for spec in set_globals:
        key, sep, val = spec.partition("=")
        if not sep or not key:
            raise ValueError(f"Invalid --set {spec!r}; expected key=value")
        if key not in cfg:
            raise ValueError(
                f"Unknown global setting {key!r} in project_settings.config"
            )
        if isinstance(cfg[key], list):
            cfg[key] = [val] * len(cfg[key])
        else:
            cfg[key] = val

    # Studio GUI merges only listed overrides into installed system presets.
    # P2S project slots are [process, filament_0, ..., filament_{N-1}, machine].
    n_fil = len(cfg["filament_settings_id"])
    groups = cfg.setdefault("different_settings_to_system", [""] * (2 + n_fil))
    if len(groups) != 2 + n_fil:
        raise ValueError(
            f"Expected {2 + n_fil} preset override slots (process, {n_fil} filament(s), machine)"
        )
    keys = [set() for _ in range(2 + n_fil)]
    keys[0].update({"enable_support", "support_type"})
    if set_globals:
        presets = [
            defaults.resolve(defaults.config_root(), kind, name)
            for kind, name in zip(
                defaults.KINDS,
                (
                    cfg["print_settings_id"],
                    cfg["filament_settings_id"][0],
                    cfg["printer_settings_id"],
                ),
            )
        ]
        for spec in set_globals:
            key = spec.partition("=")[0]
            slots = [i for i, preset in enumerate(presets) if key in preset]
            if len(slots) == 1:
                if slots[0] == 0:
                    keys[0].add(key)
                elif slots[0] == 1:
                    for fi in range(1, 1 + n_fil):
                        keys[fi].add(key)
                else:
                    keys[-1].add(key)
            elif key in {"different_settings_to_system", "inherits_group"}:
                raise ValueError("Preset metadata cannot be changed via --set")
            else:
                raise ValueError(f"Cannot identify preset for {key!r}")
    for i, additions in enumerate(keys):
        if additions:
            groups[i] = ";".join(
                sorted(set(filter(None, groups[i].split(";"))) | additions)
            )

    # Helper to resolve object target by id or name (or stem)
    def match_objects(target: str) -> list[ET.Element]:
        matched = []
        for obj in model.findall("object"):
            oid = obj.attrib.get("id", "")
            name = next(
                (
                    m.get("value", "")
                    for m in obj.findall("metadata")
                    if m.get("key") == "name"
                ),
                "",
            )
            if target in (oid, name, Path(name).stem):
                matched.append(obj)
        if not matched:
            raise ValueError(f"No object matching {target!r} in {src.name}")
        return matched

    # 2. Per-object overrides
    for spec in set_objects:
        target, sep1, rest = spec.partition(":")
        key, sep2, val = rest.partition("=")
        if not (sep1 and sep2 and target and key):
            raise ValueError(f"Invalid --object {spec!r}; expected target:key=value")
        if (
            key not in cfg
            or key
            in {
                "post_process",
                "name",
                "extruder",
                "curr_bed_type",
                "print_settings_id",
            }
            or "gcode" in key
            or key.startswith(("nozzle_", "machine_", "filament_", "printer_"))
        ):
            raise ValueError(f"Unknown or unsupported object process option {key}")
        for obj in match_objects(target):
            existing = next(
                (m for m in obj.findall("metadata") if m.get("key") == key), None
            )
            if existing is not None:
                existing.set("value", val)
            else:
                ET.SubElement(obj, "metadata", key=key, value=val)

    # 3. Mesh swaps (center mesh at origin and seat flat on bed at original XY)
    if swaps:
        roots = {
            _attr(node, "id"): node
            for node in main.findall(".//{*}object")
            if _attr(node, "id")
        }
        items_by_oid: dict[str, list[ET.Element]] = defaultdict(list)
        for item in main.findall(".//{*}item"):
            oid_it = _attr(item, "objectid")
            if oid_it:
                items_by_oid[oid_it].append(item)
        for spec in swaps:
            target, sep, stl_str = spec.partition("=")
            if not (sep and target and stl_str):
                raise ValueError(f"Invalid --swap {spec!r}; expected target=mesh.stl")
            stl_path = Path(stl_str).resolve()
            if not stl_path.is_file():
                raise FileNotFoundError(f"Swap STL not found: {stl_path}")
            verts, tris = _read_stl(stl_path)
            xs, ys, zs = (
                [v[0] for v in verts],
                [v[1] for v in verts],
                [v[2] for v in verts],
            )
            cx, cy, cz = (
                (min(xs) + max(xs)) / 2.0,
                (min(ys) + max(ys)) / 2.0,
                (min(zs) + max(zs)) / 2.0,
            )
            half_z = (max(zs) - min(zs)) / 2.0
            centered = [(x - cx, y - cy, z - cz) for x, y, z in verts]
            for obj in match_objects(target):
                oid = obj.attrib["id"]
                root_obj = roots.get(oid)
                if root_obj is None:
                    raise ValueError(f"Object id {oid} not found in 3D/3dmodel.model")
                comp = next((n for n in root_obj.iter() if _attr(n, "path")), None)
                if comp is None:
                    raise ValueError(f"Object id {oid} has no component path")
                comp_path = _attr(comp, "path").lstrip("/")
                if comp_path not in files:
                    raise ValueError(f"Missing component archive member {comp_path}")
                if (
                    len(obj.findall("part")) != 1
                    or sum(_attr(n, "path") == _attr(comp, "path") for n in main.iter())
                    != 1
                ):
                    raise ValueError("Cannot swap a shared mesh or multi-part object")
                ct = list(
                    map(float, comp.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0").split())
                )
                if ct[:9] != [1, 0, 0, 0, 1, 0, 0, 0, 1] or ct[9:11] != [0, 0]:
                    raise ValueError("Swap requires an upright centred component")
                files[comp_path] = _build_object_model_xml(
                    files[comp_path], centered, tris
                )
                for item in items_by_oid.get(oid, []):
                    t_vals = (
                        _attr(item, "transform") or "1 0 0 0 1 0 0 0 1 0 0 0"
                    ).split()
                    if len(t_vals) != 12 or list(map(float, t_vals[:9])) != [
                        1,
                        0,
                        0,
                        0,
                        1,
                        0,
                        0,
                        0,
                        1,
                    ]:
                        raise ValueError("Swap requires an upright object")
                    if len(t_vals) == 12:
                        t_vals[11] = f"{half_z - ct[11]:.6f}"
                        item.set("transform", " ".join(t_vals))
                # Keep face_count and source_offset_z metadata accurate
                for meta in obj.findall("metadata"):
                    if "face_count" in meta.attrib:
                        meta.set("face_count", str(len(tris)))
                for part in obj.findall("part"):
                    stat = part.find("mesh_stat")
                    if stat is not None:
                        stat.set("face_count", str(len(tris)))
                    for pmeta in part.findall("metadata"):
                        if pmeta.get("key") == "source_offset_z":
                            pmeta.set("value", f"{half_z:.6f}")
        files["3D/3dmodel.model"] = ET.tostring(
            main, encoding="utf-8", xml_declaration=True
        )

    files["Metadata/project_settings.config"] = json.dumps(cfg, indent=4).encode(
        "utf-8"
    )
    files["Metadata/model_settings.config"] = ET.tostring(
        model, encoding="utf-8", xml_declaration=True
    )
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)


def resolve_skip_ids(objects: dict[str, dict], only_targets: list[str]) -> list[str]:
    """Return identify_ids to skip so only *only_targets* are sliced."""
    if not only_targets:
        return []
    ids = [m.get("_identify_ids", []) for m in objects.values()]
    if any(len(x) != 1 for x in ids) or len({x[0] for x in ids}) != len(ids):
        raise ValueError("Isolation requires a unique instance id per object")
    keep_oids: set[str] = set()
    for target in only_targets:
        matched = [
            oid
            for oid, meta in objects.items()
            if target in (oid, meta.get("name", ""), Path(meta.get("name", "")).stem)
        ]
        if not matched:
            raise ValueError(
                f"--only target {target!r} did not match any object on plate"
            )
        keep_oids.update(matched)
    skip: list[str] = []
    for oid, meta in objects.items():
        if oid not in keep_oids:
            skip.extend(meta.get("_identify_ids", []))
    return skip


def run_bambu_slice(
    path: Path, destination: Path, skip_ids: list[str] | None = None
) -> dict:
    """Slice one immutable 3MF in an isolated BambuStudio datadir."""
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="optimiser-bambu-") as temp:
        run = Path(temp)
        (run / "data").mkdir()
        command = [
            str(ENGINE),
            "--datadir",
            str(run / "data"),
            "--arrange",
            "0",
            "--orient",
            "0",
            "--slice",
            "0",
            *(["--skip-objects", ",".join(skip_ids)] if skip_ids else []),
            "--outputdir",
            str(run),
            str(Path(path).resolve()),
        ]
        process = subprocess.run(
            command, cwd=run, text=True, capture_output=True, check=False, timeout=900
        )
        raw_path = run / "result.json"
        raw = json.loads(raw_path.read_text()) if raw_path.exists() else {}
        plates = raw.get("sliced_plates") or []
        sliced = plates[0] if plates else {}
        gcode = run / "plate_1.gcode"
        total_seconds = (
            float(sliced["total_predication"])
            if sliced.get("total_predication") is not None
            else None
        )
        grams = (
            sum(
                float(item.get("total_used_g", 0.0))
                for item in sliced.get("filaments", [])
            )
            if sliced
            else None
        )
        support_seconds = (
            sum(
                float(v)
                for k, v in sliced.get("feature_type_times", {}).items()
                if k.lower().startswith("support")
            )
            if sliced
            else None
        )
        report = {
            "input": str(path),
            "input_sha256": digest(path),
            "slicer": str(ENGINE),
            "command": command,
            "process_returncode": process.returncode,
            "slicer_returncode": raw.get("return_code"),
            "status": "sliced"
            if raw.get("return_code") == 0 and gcode.is_file()
            else "failed",
            "total_seconds": total_seconds,
            "grams": grams,
            "support_seconds": support_seconds,
            "gcode_bytes": gcode.stat().st_size if gcode.is_file() else None,
            "gcode_sha256": digest(gcode) if gcode.is_file() else None,
            "warnings": [raw.get("error_string")]
            if raw.get("error_string") not in (None, "Success.")
            else [],
            "stderr_tail": process.stderr[-1000:],
        }
        if gcode.is_file() and "T65535" in gcode.read_text(errors="replace"):
            report["warnings"].append("known T65535 end-sequence diagnostic")
        if gcode.is_file():
            shutil.copyfile(gcode, destination / "plate_1.gcode")
        if raw_path.exists():
            shutil.copyfile(raw_path, destination / "result.json")
        (destination / "slice.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        return report


def parse_gcode_stats(gcode_path: Path, filament_meta: dict) -> dict:
    """Stream plate_1.gcode for per-feature speeds, extrusion mass, travel, tool changes, and flow ceiling."""
    diams = filament_meta.get("diameters_mm") or [filament_meta["diameter_mm"]]
    densities = filament_meta.get("densities_g_cm3") or [filament_meta["density_g_cm3"]]

    def g_per_mm_for(tool_idx: int) -> float:
        idx = tool_idx if 0 <= tool_idx < len(diams) else 0
        d = diams[idx]
        rho = densities[idx] if idx < len(densities) else densities[0]
        return math.pi * (d / 2.0) ** 2 * rho / 1000.0

    # Per-feature rounded-bead volumetric speed ceiling (mm/s)
    h = filament_meta["layer_height"]
    max_vol = filament_meta["max_volumetric_speed"]
    default_lw = filament_meta["line_width"]
    feat_lws = filament_meta.get("feature_line_widths", {})

    def ceiling_for(feat: str) -> float:
        w = feat_lws.get(feat, default_lw)
        bead_area = h * (w - h * (1.0 - math.pi / 4.0))
        return max_vol / bead_area if bead_area > 0 else 0.0

    vol_ceiling_mm_s = ceiling_for("Inner wall")

    feature = "Unclassified"
    feed = 0.0
    x = y = 0.0
    abs_e = False
    e_pos = 0.0
    layers = 0
    total_extrude_dist = 0.0
    total_travel_dist = 0.0
    active_tool: int | None = None
    filament_changes = 0

    feat_max_feed: dict[str, float] = defaultdict(float)
    feat_g: dict[str, float] = defaultdict(float)
    feat_dist_mm: dict[str, float] = defaultdict(float)
    feat_flow_lim_mm: dict[str, float] = defaultdict(float)
    tool_g: dict[str, float] = defaultdict(float)

    with gcode_path.open("r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith(";"):
                if line.startswith("; FEATURE:"):
                    feature = line[10:].strip()
                elif line.startswith("; CHANGE_LAYER"):
                    layers += 1
                continue
            if line.startswith("M82"):
                abs_e = True
                continue
            if line.startswith("M83"):
                abs_e = False
                continue
            if line.startswith("G92 "):
                m = _NUM_RE.findall(line)
                for axis, val in m:
                    if axis == "E":
                        e_pos = float(val)
                continue
            if line.startswith("T") and len(line) > 1:
                tok = line.split(";", 1)[0].strip().split()[0]
                if tok[1:].isdigit():
                    idx = int(tok[1:])
                    if idx < 64:
                        if active_tool is not None and idx != active_tool:
                            filament_changes += 1
                        active_tool = idx
                continue
            if not line.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
                continue
            code_part = line.split(";", 1)[0]
            if " F" in code_part:
                fm = _FEED_RE.search(code_part)
                if fm:
                    feed = float(fm.group(1)) / 60.0
            nx, ny = x, y
            de = 0.0
            moved_xy = False
            for axis, val in _NUM_RE.findall(code_part):
                v = float(val)
                if axis == "X":
                    nx = v
                    moved_xy = True
                elif axis == "Y":
                    ny = v
                    moved_xy = True
                elif axis == "E":
                    if abs_e:
                        de = v - e_pos
                        e_pos = v
                    else:
                        de = v
            if moved_xy:
                dist = math.hypot(nx - x, ny - y)
                if de > 0 and code_part.startswith(("G2 ", "G3 ")):
                    curve = [(x, y)] + points(code_part, x, y, nx, ny)
                    dist = sum(math.dist(a, b) for a, b in zip(curve, curve[1:]))
                x, y = nx, ny
                if de > 0.0:
                    tool_idx = active_tool if active_tool is not None else 0
                    mass_g = de * g_per_mm_for(tool_idx)
                    total_extrude_dist += dist
                    feat_g[feature] += mass_g
                    feat_dist_mm[feature] += dist
                    tool_g[f"T{tool_idx}"] += mass_g
                    if feed > feat_max_feed[feature]:
                        feat_max_feed[feature] = feed
                    feat_ceil = ceiling_for(feature)
                    if feat_ceil > 0.0 and feed >= 0.98 * feat_ceil:
                        feat_flow_lim_mm[feature] += dist
                else:
                    total_travel_dist += dist

    by_feature = {}
    for k in sorted(set(feat_g) | set(feat_max_feed)):
        dist = feat_dist_mm[k]
        by_feature[k] = {
            "max_feed_mm_s": round(feat_max_feed[k], 2),
            "extruded_g": round(feat_g[k], 3),
            "path_mm": round(dist, 1),
            "flow_limited_pct": round(100.0 * feat_flow_lim_mm[k] / dist, 1)
            if dist > 0
            else 0.0,
        }
    total_path = total_extrude_dist + total_travel_dist
    return {
        "layers": layers,
        "volumetric_ceiling_mm_s": round(vol_ceiling_mm_s, 2),
        "extrude_path_mm": round(total_extrude_dist, 1),
        "travel_path_mm": round(total_travel_dist, 1),
        "travel_ratio_pct": round(100.0 * total_travel_dist / total_path, 2)
        if total_path > 0
        else 0.0,
        "filament_changes": filament_changes,
        "extruder_grams": {k: round(v, 3) for k, v in sorted(tool_g.items())},
        "features": by_feature,
    }


def verify(
    folder: Path,
    sha: str,
    project,
    include_gcode_stats: bool = False,
    include_printability: bool = False,
    history_summary: dict | None = None,
    reliability_audit: dict | None = None,
    printability_preview: Path | None = None,
) -> dict:
    version, expected, objects, filament_meta = project
    r = json.loads((folder / "slice.json").read_text())
    raw = json.loads((folder / "result.json").read_text())
    gcode = folder / "plate_1.gcode"
    if (
        r["input_sha256"] != sha
        or r["status"] != "sliced"
        or r["process_returncode"] != 0
        or raw["return_code"] != 0
        or len(raw["sliced_plates"]) != 1
        or digest(gcode) != r["gcode_sha256"]
    ):
        raise ValueError("Failed slice or inconsistent evidence")
    plate = raw["sliced_plates"][0]
    features = plate["feature_type_times"]
    seconds = plate["total_predication"]
    grams = sum(f["total_used_g"] for f in plate["filaments"])
    support = sum(v for k, v in features.items() if k.lower().startswith("support"))
    prime_tower_seconds = sum(
        float(v)
        for k, v in features.items()
        if any(tok in k.lower() for tok in ("prime tower", "wipe tower", "flush"))
    )
    if (
        not features
        or not all(math.isfinite(v) and v > 0 for v in (seconds, grams))
        or any(not math.isfinite(v) or v < 0 for v in features.values())
        or (seconds, grams, support)
        != (r["total_seconds"], r["grams"], r["support_seconds"])
    ):
        raise ValueError("Invalid or inconsistent predictions")
    actual = {}
    with gcode.open() as stream:
        if (
            stream.readline().strip() != "; HEADER_BLOCK_START"
            or stream.readline().strip() != f"; BambuStudio {version}"
        ):
            raise ValueError(f"Expected Bambu Studio {version} from project")
        for line in stream:
            if line.strip() == "; CONFIG_BLOCK_END":
                break
            key, sep, value = line[2:].strip().partition(" = ")
            if sep and key in expected:
                actual[key] = value.strip()
        else:
            raise ValueError("Incomplete G-code config")

    def _same_scalar(exp: str, got: str) -> bool:
        got_clean = got.strip().strip('"')
        exp_clean = str(exp).strip().strip('"')
        if got_clean == exp_clean:
            return True
        try:
            return math.isclose(
                float(exp_clean), float(got_clean), rel_tol=1e-9, abs_tol=1e-9
            )
        except ValueError:
            return False

    def _same_val(exp, got: str | None) -> bool:
        if got is None:
            return False
        if isinstance(exp, list):
            sep_char = ";" if ";" in got else ","
            parts = [p.strip().strip('"') for p in got.split(sep_char)]
            if len(parts) == len(exp):
                return all(_same_scalar(e, g) for e, g in zip(exp, parts))
            return False
        return _same_scalar(exp, got)

    mismatch = {
        k: [v, actual.get(k)]
        for k, v in expected.items()
        if not _same_val(v, actual.get(k))
    }
    if mismatch:
        raise ValueError(f"Project vs G-code mismatch {mismatch}")

    warnings = list(r.get("warnings") or [])
    if filament_meta.get("gui_parity_missing"):
        missing_str = ",".join(filament_meta["gui_parity_missing"])
        warnings.append(
            f"GUI parity risk: {missing_str} missing from different_settings_to_system[0]"
        )
    if filament_meta.get("mixed_scale_plate"):
        warnings.append(MIXED_SCALE_WARNING)
    for err_line in (r.get("stderr_tail") or "").splitlines():
        if _STDERR_ERR_RE.search(err_line) and "T65535" not in err_line:
            warnings.append(f"stderr: {err_line.strip()}")

    clean_globals = {
        k: (v.strip('"') if ";" not in v and "," not in v else v)
        for k, v in actual.items()
    }
    out = dict(
        input_sha256=sha,
        studio=version,
        globals=clean_globals,
        object_metadata=objects,
        seconds=seconds,
        grams=grams,
        filament_count=filament_meta.get("filament_count", 1),
        filaments=[
            {
                "id": item.get("id", idx + 1),
                "type": item.get("type"),
                "used_g": round(float(item.get("total_used_g", 0.0)), 3),
            }
            for idx, item in enumerate(plate.get("filaments", []))
        ],
        support_seconds=support,
        prime_tower_seconds=round(prime_tower_seconds, 2),
        feature_seconds=features,
        warnings=warnings,
        gcode_sha256=r["gcode_sha256"],
    )
    if include_gcode_stats:
        out["gcode_stats"] = parse_gcode_stats(gcode, filament_meta)
    if include_printability or printability_preview is not None:
        out["printability"] = printability.analyze_gcode(
            gcode, line_width_mm=filament_meta["line_width"]
        )
        if printability_preview is not None:
            preview_path = printability.write_preview_html(
                gcode, out["printability"], printability_preview
            )
            out["printability_preview"] = str(preview_path)
    if history_summary is not None:
        scripts_root = str(Path(__file__).resolve().parents[1])
        if scripts_root not in sys.path:
            sys.path.insert(0, scripts_root)
        import history as history_mod

        out["history_calibration"] = history_mod.apply_bias(
            seconds, grams, history_summary
        )
    if reliability_audit is not None:
        out["reliability_audit"] = reliability_audit
    return out


def _slice_once(
    path: Path,
    cache: Path,
    skip_ids: list[str],
    use_cache: bool,
    include_gcode_stats: bool,
    include_printability: bool = False,
    history_summary: dict | None = None,
    reliability_audit: dict | None = None,
    printability_preview: Path | None = None,
) -> dict:
    sha = digest(path)
    project = inspect_project(path)
    key_material = (
        sha
        if not skip_ids
        else hashlib.sha256(f"{sha}:skip={','.join(skip_ids)}".encode()).hexdigest()
    )
    dest = cache / key_material
    if use_cache and dest.exists():
        return dict(
            verify(
                dest,
                sha,
                project,
                include_gcode_stats,
                include_printability,
                history_summary,
                reliability_audit,
                printability_preview,
            ),
            cached=True,
            evidence=str(dest),
        )

    if use_cache:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            stage = Path(tmp) / "slice"
            result = run_bambu_slice(path, stage, skip_ids)
            if result["status"] != "sliced" or result["process_returncode"] != 0:
                raise ValueError((result["warnings"], result["stderr_tail"]))
            row = verify(
                stage,
                sha,
                project,
                include_gcode_stats,
                include_printability,
                history_summary,
                reliability_audit,
                printability_preview,
            )
            try:
                stage.rename(dest)
            except OSError:
                # Another concurrent worker published the same content-addressed key.
                if dest.exists():
                    return dict(
                        verify(
                            dest,
                            sha,
                            project,
                            include_gcode_stats,
                            include_printability,
                            history_summary,
                            reliability_audit,
                            printability_preview,
                        ),
                        cached=True,
                        evidence=str(dest),
                    )
                raise
        return dict(row, cached=False, evidence=str(dest))

    # Uncached run (e.g., --repeats > 1)
    run_dir = Path(tempfile.mkdtemp(prefix=f"rep-{key_material[:12]}-", dir=cache))
    result = run_bambu_slice(path, run_dir, skip_ids)
    if result["status"] != "sliced" or result["process_returncode"] != 0:
        raise ValueError((result["warnings"], result["stderr_tail"]))
    row = verify(
        run_dir,
        sha,
        project,
        include_gcode_stats,
        include_printability,
        history_summary,
        reliability_audit,
        printability_preview,
    )
    return dict(row, cached=False, evidence=str(run_dir))


def evaluate(
    path: Path,
    cache: Path,
    set_globals: list[str],
    set_objects: list[str],
    swaps: list[str],
    only_targets: list[str],
    repeats: int,
    include_gcode_stats: bool,
    export_patched: Path | None,
    include_printability: bool = False,
    history_path: Path | None = None,
    reliability_mode: str | None = None,
    printability_preview: Path | None = None,
) -> dict:
    if export_patched is not None and export_patched.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing --export-patched target: {export_patched}"
        )
    _, expected, _, _ = inspect_project(path)
    history_summary = None
    if history_path is not None:
        scripts_root = str(Path(__file__).resolve().parents[1])
        if scripts_root not in sys.path:
            sys.path.insert(0, scripts_root)
        import history as history_mod

        fil_exp = expected.get("filament_settings_id")
        fil_name = fil_exp[0] if isinstance(fil_exp, list) else fil_exp
        history_summary = history_mod.summarize_history(
            history_path,
            printer=expected.get("printer_settings_id"),
            nozzle_mm=float(expected["nozzle_diameter"])
            if expected.get("nozzle_diameter")
            else None,
            filament=fil_name,
        )

    needs_patch = bool(
        set_globals or set_objects or swaps or export_patched is not None
    )
    with tempfile.TemporaryDirectory(prefix="bambu-patch-") as tmp:
        work_path = path
        if needs_patch:
            work_path = Path(tmp) / path.name
            patch_project(path, work_path, set_globals, set_objects, swaps)

        def finish(row):
            if export_patched is not None:
                export_patched.parent.mkdir(parents=True, exist_ok=True)
                if digest(work_path) != row["input_sha256"]:
                    raise ValueError("Project changed during evaluation")
                with export_patched.open("xb") as out:
                    out.write(work_path.read_bytes())
            return row

        _, _, objects, _ = inspect_project(work_path)
        skip_ids = resolve_skip_ids(objects, only_targets)
        rel_audit = (
            reliable.audit_project(
                work_path, precision=(reliability_mode == "precision")
            )
            if reliability_mode
            else None
        )

        if repeats <= 1:
            row = _slice_once(
                work_path,
                cache,
                skip_ids,
                use_cache=True,
                include_gcode_stats=include_gcode_stats,
                include_printability=include_printability,
                history_summary=history_summary,
                reliability_audit=rel_audit,
                printability_preview=printability_preview,
            )
            if skip_ids:
                row["skipped_identify_ids"] = skip_ids
            return finish(row)

        runs = [
            _slice_once(
                work_path,
                cache,
                skip_ids,
                use_cache=False,
                include_gcode_stats=include_gcode_stats,
                include_printability=include_printability,
                history_summary=history_summary,
                reliability_audit=rel_audit,
                printability_preview=printability_preview if idx == 0 else None,
            )
            for idx in range(repeats)
        ]
        secs = [r["seconds"] for r in runs]
        gms = [r["grams"] for r in runs]
        median_idx = sorted(range(repeats), key=lambda i: secs[i])[repeats // 2]
        base = dict(runs[median_idx])
        base["repeats"] = {
            "count": repeats,
            "seconds_min": min(secs),
            "seconds_max": max(secs),
            "seconds_spread": round(max(secs) - min(secs), 4),
            "grams_min": min(gms),
            "grams_max": max(gms),
            "grams_spread": round(max(gms) - min(gms), 4),
            "unique_gcodes": len({r["gcode_sha256"] for r in runs}),
        }
        if skip_ids:
            base["skipped_identify_ids"] = skip_ids
        if printability_preview is not None:
            base["printability_preview"] = str(printability_preview)
        return finish(base)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("projects", nargs="+", type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument(
        "--jobs", type=int, default=4, help="Parallel Bambu Studio workers (default: 4)"
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=1,
        help="Independent uncached slices per plate to measure jitter",
    )
    parser.add_argument(
        "--set",
        dest="set_globals",
        action="append",
        default=[],
        help="Override global project_settings.config key=value",
    )
    parser.add_argument(
        "--object",
        dest="set_objects",
        action="append",
        default=[],
        help="Override object metadata target:key=value",
    )
    parser.add_argument(
        "--swap",
        dest="swaps",
        action="append",
        default=[],
        help="Replace object mesh target=path/to/mesh.stl",
    )
    parser.add_argument(
        "--only",
        dest="only_targets",
        action="append",
        default=[],
        help="Slice only matching object(s) on plate via --skip-objects",
    )
    parser.add_argument(
        "--gcode-stats",
        action="store_true",
        help="Parse G-code for per-feature speeds, mass, travel, and flow ceiling",
    )
    parser.add_argument(
        "--printability",
        action="store_true",
        help="Run Gate 1 G-code printability checks (unsupported spans, bridges, trapped supports, seams)",
    )
    parser.add_argument(
        "--printability-preview",
        type=Path,
        default=None,
        help="Write a zero-CDN HTML5 3D defect viewer (implies --printability; single input project only)",
    )
    parser.add_argument(
        "--history",
        type=Path,
        default=None,
        help="Optional print-history.jsonl for advisory time/mass bias calibration",
    )
    rel_group = parser.add_mutually_exclusive_group()
    rel_group.add_argument(
        "--check-reliable",
        action="store_true",
        help="Attach advisory P2S reliable profile audit (0.24 mm, 14 mm³/s, gyroid, >=5 top shells)",
    )
    rel_group.add_argument(
        "--check-precision",
        action="store_true",
        help="Attach advisory P2S precision profile audit (0.16 mm, 10 mm³/s, slow L1)",
    )
    parser.add_argument(
        "--export-patched",
        type=Path,
        default=None,
        help="Save patched 3MF (only valid with a single input project)",
    )
    args = parser.parse_args()

    if args.export_patched is not None and len(args.projects) != 1:
        raise SystemExit("--export-patched requires a single input project")
    if args.printability_preview is not None and len(args.projects) != 1:
        raise SystemExit("--printability-preview requires a single input project")
    if args.export_patched is not None and args.export_patched.exists():
        raise SystemExit(
            f"--export-patched destination already exists: {args.export_patched}"
        )
    if args.jobs < 1:
        raise SystemExit("--jobs must be >= 1")
    if args.repeats < 1:
        raise SystemExit("--repeats must be >= 1")

    start = time.monotonic()
    engine_sha = digest(ENGINE)
    code_sig = hashlib.sha256(
        (
            digest(Path(__file__))
            + digest(Path(defaults.__file__))
            + digest(Path(__file__).with_name("archive.py"))
            + digest(Path(__file__).with_name("printability.py"))
            + digest(Path(__file__).with_name("reliable.py"))
        ).encode()
    ).hexdigest()[:24]
    cache = args.cache.resolve() / engine_sha / code_sig
    cache.mkdir(parents=True, exist_ok=True)
    reliability_mode = (
        "precision"
        if args.check_precision
        else ("reliable" if args.check_reliable else None)
    )

    def run_item(path: Path) -> dict:
        try:
            row = evaluate(
                path.resolve(),
                cache,
                args.set_globals,
                args.set_objects,
                args.swaps,
                args.only_targets,
                args.repeats,
                args.gcode_stats,
                args.export_patched,
                include_printability=args.printability
                or args.printability_preview is not None,
                history_path=args.history,
                reliability_mode=reliability_mode,
                printability_preview=args.printability_preview,
            )
        except Exception as exc:
            row = {"error": f"{type(exc).__name__} {exc}"}
        return dict(file=str(path), **row)

    workers = min(args.jobs, len(args.projects))
    if workers == 1:
        rows = [run_item(p) for p in args.projects]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            rows = list(pool.map(run_item, args.projects))

    ok = all("error" not in row for row in rows)
    print(
        json.dumps(
            dict(
                ok=ok,
                engine_sha256=engine_sha,
                jobs=workers,
                elapsed_s=time.monotonic() - start,
                plates=rows,
            ),
            indent=2,
            allow_nan=False,
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

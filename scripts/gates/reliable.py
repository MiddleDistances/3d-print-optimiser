"""Project-local P2S standard 0.4 mm PLA Basic reliability audit and derating helper.

Never sends a job to a printer. Supports read-only auditing of an editable 3MF
project against reliable (0.24 mm / 14 mm³/s / gyroid) or precision (0.16 mm /
10 mm³/s / slow L1 for tiny keys and pins) limits, or creating a fresh derated
editable 3MF derivative while preserving Studio preset override slots.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

PROJECT = "Metadata/project_settings.config"
MODEL = "Metadata/model_settings.config"
FLOW = "filament_max_volumetric_speed"
CROSSING_INFILL = frozenset({"grid", "triangles", "cubic", "tri-hexagon", "stars"})
STALE_SUFFIXES = (
    ".gcode",
    ".gcode.md5",
    "slice_info.config",
    "filament_sequence.json",
    "model_settings.config.rels",
)


def limits(precision: bool = False) -> dict[str, float]:
    """Return P2S 0.4 mm PLA Basic speed and layer-height ceilings."""
    result: dict[str, float] = {
        "sparse_infill_speed": 120,
        "internal_solid_infill_speed": 120,
        "gap_infill_speed": 120,
        "initial_layer_infill_speed": 50,
        "initial_layer_speed": 50,
        "layer_height": 0.24,
    }
    if precision:
        result.update(
            layer_height=0.16,
            initial_layer_speed=25,
            initial_layer_infill_speed=30,
            outer_wall_speed=45,
            inner_wall_speed=60,
            sparse_infill_speed=60,
            internal_solid_infill_speed=60,
            top_surface_speed=45,
            gap_infill_speed=45,
        )
    return result


def flow_limit(precision: bool = False) -> int:
    """Return volumetric flow ceiling in mm³/s."""
    return 10 if precision else 14


def values(v) -> list:
    return v if isinstance(v, list) else [v]


def cap(v, ceiling: float):
    """Clamp scalar or list Studio setting values to at most ceiling."""
    if isinstance(v, list):
        return [cap(item, ceiling) for item in v]
    s = str(v).strip()
    if s.endswith("%"):
        if float(s[:-1]) == 0.0:
            return str(ceiling)
        raise ValueError(f"Relative speed requires an explicit reference: {v}")
    return v if 0.0 < float(s) <= ceiling else str(ceiling)


def _check_scope(process: dict, filament: dict | None = None) -> None:
    model = process.get("printer_model")
    pid = process.get("printer_settings_id")
    if model is not None and model != "Bambu Lab P2S":
        raise ValueError("Expected a Bambu Lab P2S printer")
    if model is None and pid is not None and "P2S" not in str(pid):
        raise ValueError("Expected a Bambu Lab P2S printer")
    if any(float(x) != 0.4 for x in values(process.get("nozzle_diameter", "0.4"))) or any(
        x != "Standard" for x in values(process.get("nozzle_volume_type", "Standard"))
    ):
        raise ValueError("Expected standard 0.4 mm nozzle")
    fil = process if filament is None else filament
    if any(x != "PLA" for x in values(fil.get("filament_type", "PLA"))):
        raise ValueError("Expected PLA filament")


def audit_config(
    cfg: dict,
    precision: bool = False,
    object_overrides: dict[str, dict[str, str]] | None = None,
) -> dict:
    """Read-only audit of a project config against P2S reliable or precision limits."""
    lims = limits(precision=precision)
    f_cap = flow_limit(precision=precision)
    violations: list[dict] = []

    def check_ceiling(key: str, raw_val, ceiling: float, scope: str = "global") -> None:
        for item in values(raw_val):
            s = str(item).strip()
            if s.endswith("%"):
                violations.append(
                    {
                        "scope": scope,
                        "key": key,
                        "actual": s,
                        "limit": ceiling,
                        "detail": f"{key}={s} uses relative percent; set an explicit value <= {ceiling}",
                    }
                )
                continue
            try:
                num = float(s)
            except ValueError:
                violations.append(
                    {
                        "scope": scope,
                        "key": key,
                        "actual": s,
                        "limit": ceiling,
                        "detail": f"{key}={s!r} is non-numeric; expected <= {ceiling}",
                    }
                )
                continue
            if num <= 0.0 or num > ceiling:
                violations.append(
                    {
                        "scope": scope,
                        "key": key,
                        "actual": num,
                        "limit": ceiling,
                        "detail": f"{key}={num:g} exceeds {ceiling:g}",
                    }
                )

    def check_mapping(mapping: dict, scope: str = "global") -> None:
        for key, ceiling in lims.items():
            if key in mapping:
                check_ceiling(key, mapping[key], ceiling, scope=scope)
        if FLOW in mapping:
            check_ceiling(FLOW, mapping[FLOW], f_cap, scope=scope)
        pat = str(mapping.get("sparse_infill_pattern") or "").strip().lower()
        if pat in CROSSING_INFILL:
            violations.append(
                {
                    "scope": scope,
                    "key": "sparse_infill_pattern",
                    "actual": pat,
                    "limit": "gyroid",
                    "detail": f"Crossing infill '{pat}' risks nozzle impacts; switch to non-crossing 'gyroid'",
                }
            )
        elif precision and pat == "rectilinear":
            violations.append(
                {
                    "scope": scope,
                    "key": "sparse_infill_pattern",
                    "actual": pat,
                    "limit": "zig-zag",
                    "detail": "Precision mode prefers 'zig-zag' (non-crossing) over 'rectilinear'",
                }
            )
        if "top_shell_layers" in mapping:
            try:
                shells = int(str(mapping["top_shell_layers"]).strip())
                if 0 < shells < 5:
                    violations.append(
                        {
                            "scope": scope,
                            "key": "top_shell_layers",
                            "actual": shells,
                            "limit": 5,
                            "detail": f"top_shell_layers={shells} is below recommended minimum 5",
                        }
                    )
            except ValueError:
                pass

    check_mapping(cfg, scope="global")
    if object_overrides:
        for oid, meta in object_overrides.items():
            check_mapping(meta, scope=f"object:{oid}")

    return {
        "ok": len(violations) == 0,
        "mode": "precision" if precision else "reliable",
        "flow_ceiling_mm3_s": f_cap,
        "limits": lims,
        "violations": violations,
    }


def audit_project(path: Path, precision: bool = False) -> dict:
    """Audit an editable Bambu Studio 3MF without modifying it."""
    p = Path(path)
    with ZipFile(p) as z:
        cfg = json.loads(z.read(PROJECT))
        overrides: dict[str, dict[str, str]] = {}
        if MODEL in z.namelist():
            root = ET.fromstring(z.read(MODEL))
            for obj in root.findall("object"):
                oid = obj.attrib.get("id", "unknown")
                meta = {
                    m.get("key"): m.get("value")
                    for m in obj.findall("metadata")
                    if m.get("key") and m.get("value") is not None
                }
                if meta:
                    overrides[oid] = meta
    result = audit_config(cfg, precision=precision, object_overrides=overrides)
    result["project"] = str(p)
    return result


def apply(process: dict, filament: dict | None = None, precision: bool = False) -> dict:
    """Modify a project config (or process + filament dict) in place to reliable/precision caps."""
    _check_scope(process, filament)
    fil = process if filament is None else filament
    keys: set[str] = set()
    for key, ceiling in limits(precision=precision).items():
        if key in process:
            process[key] = cap(process[key], ceiling)
            keys.add(key)
    if precision and process.get("sparse_infill_pattern") == "rectilinear":
        process["sparse_infill_pattern"] = "zig-zag"
    if process.get("sparse_infill_pattern") == "grid":
        process["sparse_infill_pattern"] = "gyroid"
    if "top_shell_layers" in process and 0 < int(process["top_shell_layers"]) < 5:
        process["top_shell_layers"] = "5"
    if FLOW in fil:
        fil[FLOW] = cap(fil[FLOW], flow_limit(precision=precision))
    if "different_settings_to_system" in process:
        groups = process["different_settings_to_system"]
        n_fil = len(values(fil.get("filament_type", "PLA")))
        if len(groups) != n_fil + 2:
            raise ValueError(
                f"Expected {n_fil + 2} Studio preset override slots (got {len(groups)})"
            )
        keys.update(
            {
                "top_shell_layers",
                "sparse_infill_pattern",
                "sparse_infill_density",
                "wall_loops",
                "enable_support",
                "support_type",
                "support_on_build_plate_only",
                "brim_type",
                "brim_width",
                "brim_object_gap",
                "print_sequence",
                "enable_prime_tower",
            }
            & process.keys()
        )
        for i in range(n_fil + 1):
            add = keys if i == 0 else ({FLOW} if FLOW in fil else set())
            groups[i] = ";".join(sorted(set(filter(None, groups[i].split(";"))) | add))
    return process


def apply_overrides(root: ET.Element, precision: bool = False) -> None:
    """Apply the same reliability caps to per-object XML metadata overrides."""
    lims = limits(precision=precision)
    for meta in root.iter("metadata"):
        key = meta.get("key")
        if key in lims or key in ("sparse_infill_pattern", "top_shell_layers", FLOW):
            updated = apply({key: meta.attrib["value"]}, precision=precision)
            meta.set("value", str(updated[key]))


def apply_archive(data: dict[str, bytes], precision: bool = False) -> None:
    """Apply reliable/precision policy to project and model XML buffers in place."""
    cfg = json.loads(data[PROJECT])
    if (
        FLOW not in cfg
        or ("printer_model" not in cfg and "printer_settings_id" not in cfg)
        or "filament_type" not in cfg
    ):
        raise ValueError("Need full printer and material settings")
    apply(cfg, precision=precision)
    data[PROJECT] = (json.dumps(cfg, indent=2) + "\n").encode("utf-8")
    if MODEL in data:
        root = ET.fromstring(data[MODEL])
        apply_overrides(root, precision=precision)
        data[MODEL] = ET.tostring(root, encoding="utf-8", xml_declaration=True)


def patch(src: Path, dst: Path, precision: bool = False) -> dict:
    """Create a fresh editable derated 3MF derivative, dropping stale sliced evidence."""
    src_p, dst_p = Path(src), Path(dst)
    if src_p.resolve() == dst_p.resolve():
        raise ValueError("Use a new filename")
    if dst_p.exists():
        raise FileExistsError(f"Refusing to overwrite existing output: {dst_p}")
    with ZipFile(src_p) as z:
        names = z.namelist()
        if not any(k.startswith("3D/") and k.endswith(".model") for k in names):
            raise ValueError("Missing editable geometry")
        data = {k: z.read(k) for k in names if not k.endswith(STALE_SUFFIXES)}
    apply_archive(data, precision=precision)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(dst_p, "x", ZIP_DEFLATED) as z:
        for k, v in data.items():
            z.writestr(k, v)
    return {
        "src": str(src_p),
        "dst": str(dst_p),
        "mode": "precision" if precision else "reliable",
        "audit": audit_project(dst_p, precision=precision),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_aud = sub.add_parser(
        "audit",
        help="Read-only audit of a 3MF against P2S reliable or precision limits",
    )
    p_aud.add_argument("project", type=Path, help="Editable Bambu Studio 3MF project")
    p_aud.add_argument(
        "--precision",
        action="store_true",
        help="Check stricter precision limits (0.16 mm, 10 mm³/s, 25–30 mm/s L1)",
    )

    p_pat = sub.add_parser(
        "patch",
        help="Create a fresh derated editable 3MF preserving Studio override slots",
    )
    p_pat.add_argument("src", type=Path, help="Source editable 3MF")
    p_pat.add_argument("dst", type=Path, help="New output 3MF path")
    p_pat.add_argument(
        "--precision",
        action="store_true",
        help="Apply precision limits for tiny keys/pins/tight-clearance plates",
    )

    args = ap.parse_args()
    if args.cmd == "audit":
        rep = audit_project(args.project, precision=args.precision)
        print(json.dumps(rep, indent=2))
        return 0 if rep["ok"] else 1
    if args.cmd == "patch":
        rep = patch(args.src, args.dst, precision=args.precision)
        print(json.dumps(rep, indent=2))
        return 0 if rep["audit"]["ok"] else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())

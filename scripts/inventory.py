#!/usr/bin/env python3
"""Inventory Bambu/3MF projects without opening, slicing, or changing them.

The scanner intentionally reads only 3MF metadata and XML model descriptions.
It never extracts members and never reads embedded G-code.  Paths are shortened by default. File names and project metadata can be sensitive.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree


DEFAULT_MAX_FILES = 10_000
MAX_METADATA_MEMBER = 64 * 1024 * 1024
MAX_METADATA_TOTAL = 64 * 1024 * 1024
HASH_LIMIT = 256 * 1024 * 1024


def hidden(path: Path) -> bool:
    """Return true when any path component is hidden."""
    return any(part.startswith(".") for part in path.parts if part not in (".", ".."))


def display_path(path: Path, roots: list[Path], full_paths: bool) -> str:
    """Make a path useful while avoiding an unnecessary home-directory leak."""
    resolved = path.resolve()
    if not full_paths:
        for idx, root in enumerate(roots, 1):
            try:
                return f"<root{idx}>/{resolved.relative_to(root.resolve())}"
            except ValueError:
                pass
        home = Path.home().resolve()
        try:
            return "~/" + str(resolved.relative_to(home))
        except ValueError:
            return resolved.name
    return str(resolved)


def iter_3mf(inputs: list[Path], limit: int) -> tuple[list[Path], list[dict[str, str]]]:
    """Walk explicit files/directories, skipping hidden entries and symlinks."""
    found: list[Path] = []
    skipped: list[dict[str, str]] = []

    def add(path: Path) -> None:
        if len(found) >= limit:
            return
        try:
            if path.is_symlink():
                skipped.append({"path": str(path), "reason": "symlink"})
            elif not path.is_file():
                skipped.append({"path": str(path), "reason": "not a regular file"})
            elif path.suffix.lower() == ".3mf" and not hidden(path):
                found.append(path)
            else:
                skipped.append({"path": str(path), "reason": "not a visible .3mf"})
        except OSError as exc:
            skipped.append(
                {"path": str(path), "reason": f"stat failed: {exc.__class__.__name__}"}
            )

    def walk(directory: Path) -> None:
        if len(found) >= limit:
            return
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name.lower())
        except OSError as exc:
            skipped.append(
                {
                    "path": str(directory),
                    "reason": f"scan failed: {exc.__class__.__name__}",
                }
            )
            return
        for entry in entries:
            if len(found) >= limit:
                break
            if entry.name.startswith("."):
                continue
            entry_path = Path(entry.path)
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    walk(entry_path)
                elif entry.is_file(
                    follow_symlinks=False
                ) and entry.name.lower().endswith(".3mf"):
                    add(entry_path)
            except OSError:
                skipped.append({"path": str(entry_path), "reason": "entry unreadable"})

    for original in inputs:
        path = Path(original).expanduser()
        if path.is_symlink():
            skipped.append({"path": str(path), "reason": "symlink input"})
        elif path.is_dir():
            walk(path)
        elif path.is_file():
            add(path)
        else:
            skipped.append({"path": str(path), "reason": "missing input"})
    return found, skipped


def sha256_limited(path: Path) -> str | None:
    try:
        if path.stat().st_size > HASH_LIMIT:
            return None
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def text_attr(element: ElementTree.Element, key: str) -> str | None:
    for child in element.iter():
        if child.tag.rsplit("}", 1)[-1] == "metadata" and child.get("key") == key:
            return child.get("value")
    return None


def parse_xml(data: bytes, name: str) -> ElementTree.Element:
    if len(data) > MAX_METADATA_MEMBER:
        raise ValueError(f"{name} exceeds metadata limit")
    return ElementTree.fromstring(data)


def safe_member(zf: zipfile.ZipFile, name: str) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > MAX_METADATA_MEMBER:
        raise ValueError(f"{name} exceeds metadata limit")
    return zf.read(name)


def classify(records: dict[str, Any]) -> str:
    if records["errors"]:
        return "invalid_or_unreadable"
    if not records["editable_project"] and records["toolpath"]:
        return "sliced_toolpath_only"
    if records["editable_project"] and records["toolpath"]:
        return "sliced_editable_project"
    if records["editable_project"]:
        return "editable_project"
    return "unknown_3mf"


def route(records: dict[str, Any]) -> str:
    if records["errors"]:
        return "manual_inspection"
    if not records["editable_project"]:
        return "sliced_result_only" if records["toolpath"] else "mesh_format_review"
    if records["toolpath"]:
        return "keep_as_reference_then_slice_editable_project"
    if (
        records["build_items"] == 1
        and records["components"] == 1
        and records["mesh_count"] == 1
    ):
        if records["p2s_04_pla"]:
            return "geometry_check_then_p2s_sweep"
        return "profile_or_material_review_then_sweep"
    return "multi_object_or_multi_plate_review_then_sweep"


def inspect(path: Path, roots: list[Path], full_paths: bool) -> dict[str, Any]:
    record: dict[str, Any] = {
        "path": display_path(path, roots, full_paths),
        "filename": path.name,
        "size_bytes": None,
        "sha256": None,
        "project_type": "invalid_or_unreadable",
        "editable_project": False,
        "toolpath": False,
        "toolpath_plate_count": 0,
        "plate_count_source": "none",
        "resource_object_count": 0,
        "build_items": 0,
        "components": 0,
        "mesh_count": 0,
        "materials": [],
        "printer_profile": None,
        "slicer": None,
        "settings": {},
        "p2s_04_pla": False,
        "errors": [],
        "warnings": [],
        "route": "manual_inspection",
    }
    try:
        record["size_bytes"] = path.stat().st_size
        record["sha256"] = sha256_limited(path)
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if len(names) != len(set(names)):
                record["errors"].append("duplicate ZIP member names")
            metadata_names = [
                n
                for n in names
                if n in ("Metadata/project_settings.config", "3D/3dmodel.model")
                or (n.startswith("3D/Objects/") and n.endswith(".model"))
                and not re.search(r"\.(?:gcode|png|jpg|jpeg|bmp|svg)$", n, re.I)
            ]
            total_metadata = sum(zf.getinfo(n).file_size for n in metadata_names)
            if total_metadata > MAX_METADATA_TOTAL:
                raise ValueError("model and settings exceed metadata budget")
            gcode_plates = sorted(
                {
                    int(m.group(1))
                    for n in names
                    if (m := re.search(r"(?:^|/)plate_(\d+)\.gcode$", n, re.I))
                }
            )
            record["toolpath_plate_count"] = len(gcode_plates)
            record["toolpath"] = bool(
                gcode_plates or any(n.lower().endswith(".gcode") for n in names)
            )
            if record["toolpath"]:
                record["plate_count_source"] = "embedded G-code"
            settings_name = "Metadata/project_settings.config"
            settings: dict[str, Any] = {}
            if settings_name in names:
                try:
                    settings = json.loads(safe_member(zf, settings_name))
                    if not isinstance(settings, dict):
                        raise ValueError("settings is not an object")
                except (ValueError, json.JSONDecodeError) as exc:
                    record["errors"].append(
                        f"invalid project settings: {exc.__class__.__name__}"
                    )
            record["printer_profile"] = settings.get("printer_settings_id")
            record["materials"] = settings.get("filament_settings_id") or []
            if isinstance(record["materials"], str):
                record["materials"] = [record["materials"]]
            record["settings"] = {
                k: settings.get(k)
                for k in (
                    "layer_height",
                    "wall_loops",
                    "sparse_infill_density",
                    "enable_support",
                    "support_type",
                )
                if k in settings
            }
            profile = str(record["printer_profile"] or "")
            material = " ".join(map(str, record["materials"]))
            record["p2s_04_pla"] = (
                profile == "Bambu Lab P2S 0.4 nozzle"
                and len(record["materials"]) == 1
                and "PLA Basic" in material
            )
            model_name = "3D/3dmodel.model"
            if model_name not in names:
                record["errors"].append("missing 3D model")
            else:
                root = parse_xml(safe_member(zf, model_name), model_name)
                record["resource_object_count"] = sum(
                    1 for x in root.iter() if x.tag.rsplit("}", 1)[-1] == "object"
                )
                record["build_items"] = sum(
                    1 for x in root.iter() if x.tag.rsplit("}", 1)[-1] == "item"
                )
                record["components"] = sum(
                    1 for x in root.iter() if x.tag.rsplit("}", 1)[-1] == "component"
                )
                record["slicer"] = text_attr(root, "Application") or next(
                    (
                        x.get("value") or x.text
                        for x in root.iter()
                        if x.tag.rsplit("}", 1)[-1] == "metadata"
                        and x.get("name") == "Application"
                    ),
                    None,
                )
            object_models = [
                n for n in names if n.startswith("3D/Objects/") and n.endswith(".model")
            ]
            for object_name in object_models:
                obj = parse_xml(safe_member(zf, object_name), object_name)
                record["mesh_count"] += sum(
                    1 for x in obj.iter() if x.tag.rsplit("}", 1)[-1] == "mesh"
                )
            record["editable_project"] = bool(
                settings_name in names and object_models and not record["errors"]
            )
    except (
        OSError,
        zipfile.BadZipFile,
        KeyError,
        ValueError,
        TypeError,
        RuntimeError,
        ElementTree.ParseError,
    ) as exc:
        record["errors"].append(f"{exc.__class__.__name__}: {exc}")
    record["project_type"] = classify(record)
    record["route"] = route(record)
    if record["p2s_04_pla"] and (warning := material_conflict(path.name)):
        record["warnings"].append(warning)
        if record["route"] == "geometry_check_then_p2s_sweep":
            record["route"] = "material_name_review"
    return record


def material_conflict(filename):
    """Filename hints only. Caller must first confirm an embedded PLA Basic profile."""
    hint = re.search(
        r"(?:^|[\W_])(TPU|TPE|ABS|PETG|ASA|PA6|PA12|Nylon|PC|PVA)(?:\d+\w*)?(?:[\W_]|$)",
        filename,
        re.IGNORECASE,
    )
    if hint:
        return f"Filename suggests {hint.group(1).upper()} but the project uses PLA Basic. Verify intended filament."
    return None


def csv_row(record: dict[str, Any]) -> dict[str, Any]:
    row = dict(record)
    for key in ("materials", "settings", "errors", "warnings"):
        row[key] = json.dumps(row[key], ensure_ascii=False, sort_keys=True)
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths", nargs="+", type=Path, help="explicit .3mf files or directories to scan"
    )
    parser.add_argument("--csv-out", type=Path, help="write a flat CSV report")
    parser.add_argument("--json-out", type=Path, help="write the JSON report")
    parser.add_argument(
        "--full-paths",
        action="store_true",
        help="include absolute paths instead of <root{idx}>/... or ~/...",
    )
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run the strict single-part sweep inspector on matching projects without slicing them",
    )
    args = parser.parse_args()
    if args.verify:
        import sweep
    for target in [args.json_out, args.csv_out]:
        if target and (target.exists() or target.is_symlink()):
            parser.error("Choose a fresh output path")
    if args.json_out and args.json_out == args.csv_out:
        parser.error("Use separate outputs")
    if args.max_files <= 0:
        parser.error("--max-files must be positive")
    files, skipped = iter_3mf(args.paths, args.max_files)
    roots = [p for p in args.paths if p.expanduser().is_dir()]
    records: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    seen_hashes: dict[str, str] = {}
    duplicate_count = 0
    for path in files:
        resolved = str(path.resolve())
        if resolved in seen_paths:
            duplicate_count += 1
            continue
        seen_paths.add(resolved)
        rec = inspect(path, roots, args.full_paths)
        digest = rec.get("sha256")
        if digest and digest in seen_hashes:
            duplicate_count += 1
            continue
        if digest:
            seen_hashes[digest] = rec["path"]
        if args.verify and rec["route"] == "geometry_check_then_p2s_sweep":
            try:
                sweep.inspect(path)
                rec["route"] = "recipe_preflight_passed"
            except Exception as exc:
                rec["route"] = "geometry_review"
                rec["warnings"].append(type(exc).__name__ + ": " + str(exc)[:90])
        records.append(rec)
    if not args.full_paths:
        for entry in skipped:
            entry["path"] = display_path(Path(entry["path"]), roots, False)
    report = {
        "schema_version": 1,
        "scanner": "3mf-inventory",
        "inputs": [
            str(p) if args.full_paths else f"input-{i}"
            for i, p in enumerate(args.paths, 1)
        ],
        "privacy": "absolute paths abbreviated unless --full-paths is supplied",
        "summary": {
            "files_seen": len(files),
            "records": len(records),
            "duplicates_excluded": duplicate_count,
            "skipped": len(skipped),
            "by_project_type": {
                k: sum(r["project_type"] == k for r in records)
                for k in sorted({r["project_type"] for r in records})
            },
            "by_route": {
                k: sum(r["route"] == k for r in records)
                for k in sorted({r["route"] for r in records})
            },
        },
        "skipped": skipped,
        "records": records,
    }
    rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        with args.json_out.open("x", encoding="utf-8") as f:
            f.write(rendered)
    if args.csv_out:
        args.csv_out.parent.mkdir(parents=True, exist_ok=True)
        fields = [
            "path",
            "filename",
            "size_bytes",
            "sha256",
            "project_type",
            "editable_project",
            "toolpath",
            "toolpath_plate_count",
            "plate_count_source",
            "resource_object_count",
            "build_items",
            "components",
            "mesh_count",
            "materials",
            "printer_profile",
            "slicer",
            "settings",
            "p2s_04_pla",
            "route",
            "errors",
            "warnings",
        ]
        with args.csv_out.open("x", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(csv_row(r) for r in records)
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

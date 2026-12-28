"""Run one safe Bambu P2S recipe evaluation for an existing single-part project.

This adapter deliberately has no CAD generator and no solver integration.  It is
the small, repeatable inner loop used by a higher-level optimiser.  The caller
must provide one unique output directory and an existing editable 3MF project.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess

from pathlib import Path
from typing import Any


REQUIRED_PARAMS = {"layer", "loops", "infill"}
REQUIRED_OPTIONS = {"template", "baseline", "scripts", "airflow"}
OPTIONAL_OPTIONS = {"structural"}
ALLOWED_DIAGNOSTIC = re.compile(r"Invalid T command \(T65535\)")
PROFILE = "Bambu Lab P2S"
AMS_TOKENS = ("M620 S65535", "T65535", "M621 S65535")


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _load_sweep(scripts: Path):
    path = scripts / "sweep.py"
    if not path.is_file():
        raise FileNotFoundError(f"missing optimiser sweep.py: {path}")
    spec = importlib.util.spec_from_file_location("print_optimiser_sweep", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _settings_from_gcode(path: Path) -> dict[str, str]:
    text = path.read_text(errors="replace")
    keys = (
        "nozzle_diameter",
        "printer_settings_id",
        "curr_bed_type",
        "filament_settings_id",
        "layer_height",
        "wall_loops",
        "sparse_infill_density",
        "printer_model",
        "filament_type",
        "support_type",
    )
    return dict(
        re.findall(r"^; (" + "|".join(keys) + r") = (.+)$", text, re.MULTILINE)
    ), text


def _canonical_ams_end_script(config: dict[str, Any]) -> bool:
    script = str(config.get("machine_end_gcode", ""))
    return all(token in script for token in AMS_TOKENS)


def _diagnostics(log: str) -> tuple[list[str], bool]:
    lines = [
        line
        for line in log.splitlines()
        if re.search(r"\[(?:error|warning|fatal)\]", line, re.IGNORECASE)
    ]
    if not lines:
        return [], False
    only_ams = all(ALLOWED_DIAGNOSTIC.search(line) for line in lines)
    return lines, only_ams


def _same(a: float, b: float, tolerance: float = 1e-6) -> bool:
    return abs(float(a) - float(b)) <= tolerance


def evaluate(
    params: dict[str, Any], out: Path, options: dict[str, Any]
) -> dict[str, Any]:
    """Slice one recipe and return JSON-serialisable evidence.

    ``out`` must already exist and be empty.  ``options`` contains absolute
    ``template`` and ``scripts`` paths, a boolean ``baseline`` flag, and the
    boolean ``airflow`` flag.  Airflow and structural checks are intentionally
    rejected here so a recipe trial cannot silently claim physical evidence.
    """
    if not isinstance(params, dict) or set(params) != REQUIRED_PARAMS:
        raise ValueError(f"params must contain exactly {sorted(REQUIRED_PARAMS)}")
    if (
        not isinstance(options, dict)
        or not REQUIRED_OPTIONS.issubset(options)
        or set(options) - REQUIRED_OPTIONS - OPTIONAL_OPTIONS
    ):
        raise ValueError(
            f"options must contain {sorted(REQUIRED_OPTIONS)} and may contain only {sorted(OPTIONAL_OPTIONS)}"
        )
    if options["airflow"] is not False:
        raise ValueError(
            "recipe adapter refuses airflow; use the optional CFD evaluator"
        )
    if options.get("structural", False) is not False:
        raise ValueError(
            "recipe adapter refuses structural evaluation; use the FEA evaluator"
        )
    if not isinstance(options["baseline"], bool):
        raise ValueError("baseline must be boolean")
    if not isinstance(out, Path) or not out.is_absolute() or not out.is_dir():
        raise ValueError("out must be an existing absolute directory")
    existing = {entry.name for entry in out.iterdir()}
    allowed_controller_files = {"evaluation.log", "request.json"}
    if existing - allowed_controller_files:
        raise ValueError(
            "out must be a unique trial directory with only controller metadata"
        )

    template = Path(options["template"])
    scripts = Path(options["scripts"])
    if not template.is_absolute() or not scripts.is_absolute():
        raise ValueError("template and scripts must be absolute paths")
    if not template.is_file() or not scripts.is_dir():
        raise FileNotFoundError("template or scripts path does not exist")
    if any(k in options for k in ("structure", "fea", "cfd", "loads", "solver")):
        raise ValueError("recipe adapter refuses structural or CFD options")

    layer = _number(params["layer"], "layer")
    loops = _number(params["loops"], "loops")
    infill = _number(params["infill"], "infill")
    if not 0.08 <= layer <= 0.28 or not _same(layer, round(layer, 2)):
        raise ValueError("layer must be a P2S recipe layer from 0.08 to 0.28 mm")
    if not loops.is_integer() or not 2 <= loops <= 8:
        raise ValueError("loops must be an integer from 2 to 8")
    if not infill.is_integer() or not 0 <= infill <= 100:
        raise ValueError("infill must be an integer from 0 to 100 percent")
    loops_i, infill_i = int(loops), int(infill)

    sweep = _load_sweep(scripts)
    source_hash = hashlib.sha256(template.read_bytes()).hexdigest()
    source_cfg, source_cm3 = sweep.inspect(template)
    if source_cfg.get("printer_settings_id") != "Bambu Lab P2S 0.4 nozzle":
        raise ValueError("only the Bambu Lab P2S 0.4 nozzle profile is supported")
    if (
        len(source_cfg.get("filament_settings_id", [])) != 1
        or "PLA Basic" not in source_cfg["filament_settings_id"][0]
    ):
        raise ValueError("only one PLA Basic filament profile is supported")

    from inventory import material_conflict

    warning = material_conflict(template.name)
    if warning:
        raise ValueError(
            warning + " Use a reviewed copy with the intended name and matching preset."
        )
    original = {
        "layer": float(source_cfg.get("layer_height")),
        "loops": int(source_cfg.get("wall_loops")),
        "infill": int(str(source_cfg.get("sparse_infill_density", "")).rstrip("%")),
    }
    recipe = f"{layer:.2f}/{loops_i}/{infill_i}"
    if options["baseline"]:
        if not (
            _same(layer, original["layer"])
            and loops_i == original["loops"]
            and infill_i == original["infill"]
        ):
            raise ValueError(f"baseline must match the original recipe {original}")
        recipe = "original"

    project = out / "project.3mf"
    try:
        if options["baseline"]:
            # Preserve the source archive byte-for-byte for the control trial.
            shutil.copyfile(template, project)
            if (
                hashlib.sha256(project.read_bytes()).hexdigest()
                != hashlib.sha256(template.read_bytes()).hexdigest()
            ):
                raise ValueError("baseline project copy changed")
            cfg = source_cfg
        else:
            cfg = sweep.make(template, project, source_cfg, recipe)
        _, made_cm3 = sweep.inspect(project)
        geometry_ok = _same(source_cm3, made_cm3, 0.002)
        if not geometry_ok:
            raise ValueError("recipe changed the geometry volume")
        log_path = out / "studio.log"
        slicer = sweep.slicer_path()
        if not slicer or not Path(slicer).is_absolute():
            raise ValueError("Absolute Bambu Studio executable path required")
        with log_path.open("w") as log:
            subprocess.run(
                [
                    slicer,
                    "--slice",
                    "0",
                    "--outputdir",
                    str(out),
                    "--export-3mf",
                    "check.3mf",
                    str(project),
                ],
                cwd=out,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=900,
            )
        result_path = out / "result.json"
        gcode_path = out / "plate_1.gcode"
        if not result_path.is_file() or not gcode_path.is_file():
            raise ValueError("Bambu Studio did not produce a complete plate")
        result = json.loads(result_path.read_text())
        if result.get("return_code") != 0 or len(result.get("sliced_plates", [])) != 1:
            raise ValueError("slice result is incomplete")
        plate = result["sliced_plates"][0]
        if plate.get("warning_message"):
            raise ValueError("Plate warning: " + str(plate["warning_message"])[:250])
        settings, gcode = _settings_from_gcode(gcode_path)
        diagnostics, only_ams = _diagnostics(log_path.read_text(errors="replace"))
        if diagnostics and not (
            only_ams
            and len(diagnostics) == 1
            and _canonical_ams_end_script(cfg)
            and gcode.count("\nT65535\n") == 1
            and "M620 S65535\nT65535\n" in gcode
            and "M621 S65535" in gcode
        ):
            raise ValueError("unreviewed slicer diagnostic: " + diagnostics[0][:240])
        expected = {
            "layer_height": layer,
            "wall_loops": loops_i,
            "sparse_infill_density": f"{infill_i}%",
        }
        if hashlib.sha256(template.read_bytes()).hexdigest() != source_hash:
            raise ValueError("Source changed")
        recipe_ok = (
            settings.get("printer_model") == PROFILE
            and settings.get("printer_settings_id") == cfg["printer_settings_id"]
            and settings.get("curr_bed_type") == cfg.get("curr_bed_type")
            and settings.get("filament_settings_id", "").strip('"')
            == cfg["filament_settings_id"][0]
            and _same(float(settings.get("nozzle_diameter", "nan")), 0.4)
            and settings.get("filament_type") == "PLA"
            and _same(float(settings.get("layer_height", "nan")), layer)
            and int(settings.get("wall_loops", "-1")) == loops_i
            and settings.get("sparse_infill_density")
            == expected["sparse_infill_density"]
        )
        if not recipe_ok:
            raise ValueError(
                f"sliced recipe does not match requested settings: {settings}"
            )
        filaments = plate.get("filaments", [])
        grams = sum(float(f["total_used_g"]) for f in filaments)
        seconds = float(plate["total_predication"])
        if not (
            math.isfinite(grams)
            and grams > 0
            and math.isfinite(seconds)
            and seconds > 0
        ):
            raise ValueError("missing slice estimate")
        layer = gcode.split("; CHANGE_LAYER", 2)
        if len(layer) < 2 or not re.search(
            r"; FEATURE: (?:Outer wall|Inner wall)\s", layer[1]
        ):
            raise ValueError("Check first layer manually: no model wall detected")
        feature_times = plate.get("feature_type_times", {})
        support_min = (
            sum(
                float(v)
                for k, v in feature_times.items()
                if k.lower().startswith("support")
            )
            / 60
        )
        try:
            from print_paths import extract

            _, path_info = extract(gcode_path, out)
            audit = dict(
                segments=path_info["segments"],
                layers=path_info["layers"],
                gcode_sha256=path_info["gcode_sha256"],
            )
        except (ImportError, ValueError, KeyError, TypeError) as exc:
            audit = dict(unavailable=str(exc))
        return {
            "path_audit": audit,
            "source_sha": source_hash,
            "slicer_version": gcode.splitlines()[1],
            "plate": settings["curr_bed_type"],
            "filament": settings["filament_settings_id"],
            "first_layer_wall": True,
            "toolpath_review": "Manual review of thin features, bridges and supports remains",
            "minutes": round(seconds / 60, 2),
            "grams": round(grams, 2),
            "support_min": round(support_min, 2),
            "geometry_ok": True,
            "slice_ok": True,
            "recipe_ok": True,
            "baseline": bool(options["baseline"]),
            "source_cm3": source_cm3,
            "sliced_cm3": made_cm3,
            "recipe": recipe,
            "settings": settings,
            "diagnostics": ["known P2S AMS T65535"] if diagnostics else [],
            "project_sha256": hashlib.sha256(project.read_bytes()).hexdigest(),
        }
    except Exception:
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--layer", type=float, required=True)
    parser.add_argument("--loops", type=int, required=True)
    parser.add_argument("--infill", type=int, required=True)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--scripts", required=True)
    parser.add_argument("--airflow", action="store_true")
    parser.add_argument("--structure", action="store_true")
    args = parser.parse_args()
    if args.airflow or args.structure:
        parser.error("recipe adapter refuses --airflow and --structure")
    result = evaluate(
        {"layer": args.layer, "loops": args.loops, "infill": args.infill},
        Path(args.out),
        {
            "template": args.template,
            "baseline": args.baseline,
            "scripts": args.scripts,
            "airflow": False,
        },
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

"""Read saved Bambu Studio selections, or make a new local STL control with native Studio."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

CFG = "Metadata/project_settings.config"
KINDS = ("process", "filament", "machine")
LOCK = ("Bambu Lab P2S 0.4 nozzle", "Standard", "Bambu PLA Basic @BBL P2S")
FIELDS = """printer_settings_id nozzle_diameter nozzle_volume_type filament_settings_id
filament_type print_settings_id curr_bed_type layer_height initial_layer_print_height
filament_flow_ratio filament_max_volumetric_speed nozzle_temperature nozzle_temperature_initial_layer
textured_plate_temp textured_plate_temp_initial_layer wall_loops sparse_infill_density
inner_wall_speed outer_wall_speed sparse_infill_speed travel_speed bridge_speed
default_acceleration enable_support support_type""".split()


def engine():
    explicit = os.getenv("BAMBU_STUDIO")
    if explicit:
        return Path(explicit).expanduser().resolve()
    for name in ("BambuStudio", "bambu-studio", "bambu-studio.exe"):
        if shutil.which(name):
            return Path(shutil.which(name))
    if os.name == "nt":
        return (
            Path(os.getenv("ProgramFiles", "C:/Program Files"))
            / "Bambu Studio/bambu-studio.exe"
        )
    return Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")


def config_root():
    if os.getenv("BAMBU_CONFIG_HOME"):
        return Path(os.environ["BAMBU_CONFIG_HOME"]).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/BambuStudio"
    return (
        Path(
            os.getenv("APPDATA")
            or os.getenv("XDG_CONFIG_HOME")
            or Path.home() / ".config"
        )
        / "BambuStudio"
    )


def first(value):
    return value[0] if isinstance(value, list) else value


def summary(c):
    out = {k: first(c[k]) for k in FIELDS if k in c and c[k] != []}
    if isinstance(c.get("filament_settings_id"), list):
        out["filament_count"] = len(c["filament_settings_id"])
    return out


def validate(c):
    s = summary(c)
    fil_ids = c.get("filament_settings_id") or []
    fil_types = c.get("filament_type") or []
    if not isinstance(fil_ids, list):
        fil_ids = [fil_ids]
    if not isinstance(fil_types, list):
        fil_types = [fil_types]
    if (
        (
            s.get("printer_settings_id"),
            s.get("nozzle_volume_type"),
        )
        != LOCK[:2]
        or c.get("nozzle_diameter") != ["0.4"]
        or not fil_ids
        or len(fil_ids) != len(fil_types)
        or any(f != LOCK[2] for f in fil_ids)
        or any(t != "PLA" for t in fil_types)
        or c.get("post_process")
    ):
        raise ValueError(
            "Outside validated P2S standard 0.4 PLA Basic scope or post-processing enabled"
        )
    return s


def read_project(path):
    with zipfile.ZipFile(path) as z:
        if z.namelist().count(CFG) != 1:
            raise ValueError("Expected one Bambu project configuration")
        return validate(json.loads(z.read(CFG)))


def resolve(root, kind, name, seen=()):
    if not name or name in seen or Path(name).name != name or len(seen) > 20:
        raise ValueError("Invalid preset inheritance")
    custom = [
        p / kind / (name + ".json")
        for p in (root / "user").glob("*")
        if (p / kind / (name + ".json")).is_file()
    ]
    if len(custom) > 1:
        raise ValueError("Ambiguous user preset. Supply the saved project.")
    locations = custom + [
        root / "system/BBL" / kind / (name + ".json"),
        engine().parent.parent / "Resources/profiles/BBL" / kind / (name + ".json"),
    ]
    path = next((p for p in locations if p.is_file()), None)
    if not path:
        raise ValueError(f"Missing {kind} preset {name}. Supply a Studio project.")
    c = json.loads(path.read_text(encoding="utf-8-sig"))
    if c.get("name", name) != name or c.get("type", kind) != kind:
        raise ValueError("Preset identity mismatch")
    base = (
        resolve(root, kind, c["inherits"], seen + (name,)) if c.get("inherits") else {}
    )
    for template in c.pop("include", []):
        base.update(resolve(root, kind, template, seen + (name,)))
    base.update(c)
    base.pop("inherits", None)
    base.update(name=name, type=kind, instantiation="true")
    if base.get("post_process"):
        raise ValueError("Refusing external post-processing")
    return base


def selected(root):
    # Never copy Studio.conf or log its contents. It also contains device credentials.
    c = json.loads((root / "BambuStudio.conf").read_text(encoding="utf-8-sig"))
    p = c["presets"]
    machine = p["machine"]
    filaments = p.get("filaments") or []
    if (
        not filaments
        or (machine, c.get("nozzle_volume_types", {}).get(machine)) != LOCK[:2]
        or any(f != LOCK[2] for f in filaments)
    ):
        raise ValueError(
            "Saved selection differs from P2S standard 0.4 PLA Basic. Supply a matching 3MF."
        )
    bed = (
        c.get("user_bed_type_list", {}).get(machine)
        if c["app"].get("user_bed_type")
        else None
    )
    if not bed and str(c["app"].get("curr_bed_type")) == "4":
        bed = "Textured PEI Plate"
    if bed != "Textured PEI Plate":
        raise ValueError("Unverified build surface. Use a saved editable project.")
    presets = [
        resolve(root, k, n)
        for k, n in zip(KINDS, (p["process"], filaments[0], machine))
    ]
    process, filament, printer = presets
    process["print_settings_id"] = p["process"]
    filament["filament_settings_id"] = [filaments[0]]
    printer["printer_settings_id"] = machine
    if printer.get("nozzle_diameter") != ["0.4"] or filament.get("filament_type") != [
        "PLA"
    ]:
        raise ValueError("Resolved printer or material mismatch")
    process["curr_bed_type"] = bed
    expected = summary({**printer, **filament, **process})
    expected.update(
        printer_settings_id=machine,
        filament_settings_id=filaments[0],
        filament_count=1,
        print_settings_id=p["process"],
        nozzle_volume_type=LOCK[1],
    )
    return presets, expected


def create(stl, out, profiles, expected):
    if stl.suffix.lower() != ".stl" or out.suffix.lower() != ".3mf" or out.exists():
        raise ValueError("Use a trusted oriented STL and a new .3mf path")
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "data").mkdir()
        for kind, p in zip(KINDS, profiles):
            (d / f"{kind}.json").write_text(json.dumps(p))
        cmd = [
            str(engine()),
            "--datadir",
            str(d / "data"),
            "--load-settings",
            "machine.json;process.json",
            "--load-filaments",
            "filament.json",
            "--arrange",
            "1",
            "--orient",
            "0",
            "--outputdir",
            str(d),
            "--export-3mf",
            "control.3mf",
            str(stl.resolve()),
        ]
        run = subprocess.run(cmd, cwd=d, capture_output=True, timeout=180)
        result = d / "control.3mf"
        if run.returncode or not result.is_file():
            raise ValueError(
                f"Studio could not create control ({run.returncode}). Use an editable Studio 3MF."
            )
        actual = read_project(result)
        mismatch = {
            k: (v, actual.get(k)) for k, v in expected.items() if actual.get(k) != v
        }
        if mismatch:
            raise ValueError(f"Studio did not preserve selected settings {mismatch}")
        out.parent.mkdir(exist_ok=True, parents=True)
        with out.open("xb") as f:
            f.write(result.read_bytes())
        return actual


def doctor() -> dict:
    """Inspect local machine capabilities without logging Studio credentials."""
    eng = engine()
    eng_ok = eng.is_file() and os.access(eng, os.X_OK)
    cfg_dir = config_root()
    conf_file = cfg_dir / "BambuStudio.conf"
    py_ver = ".".join(str(x) for x in sys.version_info[:3])
    py_ok = sys.version_info >= (3, 11)

    modules = {}
    for mod in ("numpy", "scipy", "trimesh", "cadquery", "build123d"):
        modules[mod] = importlib.util.find_spec(mod) is not None

    cholmod_env = os.getenv("PRINT_CHOLMOD")
    cholmod_ok = bool(cholmod_env and Path(cholmod_env).is_file())
    ccx = shutil.which("ccx")
    gmsh = shutil.which("gmsh")

    capabilities = {
        "native_slicing": eng_ok,
        "saved_defaults_reader": conf_file.is_file(),
        "printability_audit": True,
        "fit_and_coupons": True,
        "path_fea": modules["numpy"] and modules["scipy"],
        "path_fea_cholmod": modules["numpy"] and modules["scipy"] and cholmod_ok,
        "cad_build123d": modules["build123d"],
        "cad_cadquery": modules["cadquery"],
        "mesh_trimesh": modules["trimesh"],
        "legacy_calculix": bool(ccx and gmsh and modules["numpy"] and modules["scipy"]),
    }
    warnings = []
    if not py_ok:
        warnings.append(f"Python {py_ver} is below recommended 3.11+")
    if not eng_ok:
        warnings.append(f"Bambu Studio executable not found or not executable: {eng}")
    if not conf_file.is_file():
        warnings.append(
            "Saved Studio config not found; supply an editable 3MF or set BAMBU_CONFIG_HOME"
        )
    if not capabilities["path_fea"]:
        warnings.append(
            "numpy/scipy missing in this interpreter; Gate 2 path FEA unavailable"
        )
    return {
        "ok": eng_ok,
        "python": {
            "executable": sys.executable,
            "version": py_ver,
            "recommended_ok": py_ok,
        },
        "bambu_studio": {
            "path": str(eng),
            "available": eng_ok,
            "config_dir_exists": cfg_dir.is_dir(),
            "saved_config_present": conf_file.is_file(),
        },
        "python_modules": modules,
        "external_tools": {
            "PRINT_CHOLMOD": cholmod_ok,
            "ccx": bool(ccx),
            "gmsh": bool(gmsh),
        },
        "capabilities": capabilities,
        "warnings": warnings,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--project", type=Path)
    src.add_argument("--stl", type=Path)
    src.add_argument(
        "--doctor",
        action="store_true",
        help="Check Python, Bambu Studio, and solver capabilities without reading credentials",
    )
    ap.add_argument("--out", type=Path)
    ap.add_argument(
        "--history",
        type=Path,
        default=None,
        help="Optional print-history.jsonl to report empirical time/mass/fit calibration",
    )
    a = ap.parse_args()
    if a.doctor:
        if a.out:
            ap.error("--doctor cannot be combined with --out")
        print(json.dumps(doctor(), indent=2))
        return
    if bool(a.stl) != bool(a.out):
        ap.error("Use --stl with --out")
    if a.project:
        s = read_project(a.project)
    else:
        profiles, s = selected(config_root())
        if a.stl:
            s = create(a.stl, a.out, profiles, s)
    path = a.project or a.out
    payload = dict(
        source="project" if a.project else "Studio saved presets",
        settings=s,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest() if path else None,
    )
    if a.history:
        scripts_root = str(Path(__file__).resolve().parents[1])
        if scripts_root not in sys.path:
            sys.path.insert(0, scripts_root)
        import history as history_mod

        payload["history_calibration"] = history_mod.summarize_history(
            a.history,
            printer=s.get("printer_settings_id"),
            nozzle_mm=float(s["nozzle_diameter"]) if s.get("nozzle_diameter") else None,
            filament=s.get("filament_settings_id"),
        )
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()

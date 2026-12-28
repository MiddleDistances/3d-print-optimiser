"""Read saved Bambu Studio selections, or make a new local STL control with native Studio."""

import argparse
import hashlib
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
    return {k: first(c[k]) for k in FIELDS if k in c and c[k] != []}


def validate(c):
    s = summary(c)
    if (
        (
            s.get("printer_settings_id"),
            s.get("nozzle_volume_type"),
            s.get("filament_settings_id"),
        )
        != LOCK
        or c.get("nozzle_diameter") != ["0.4"]
        or c.get("filament_type") != ["PLA"]
        or len(c["filament_settings_id"]) != 1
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
    if (
        len(p["filaments"]) != 1
        or (machine, c.get("nozzle_volume_types", {}).get(machine), p["filaments"][0])
        != LOCK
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
        for k, n in zip(KINDS, (p["process"], p["filaments"][0], machine))
    ]
    process, filament, printer = presets
    process["print_settings_id"] = p["process"]
    filament["filament_settings_id"] = p["filaments"]
    printer["printer_settings_id"] = machine
    if printer.get("nozzle_diameter") != ["0.4"] or filament.get("filament_type") != [
        "PLA"
    ]:
        raise ValueError("Resolved printer or material mismatch")
    process["curr_bed_type"] = bed
    expected = summary({**printer, **filament, **process})
    expected.update(
        printer_settings_id=machine,
        filament_settings_id=p["filaments"][0],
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


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--project", type=Path)
    src.add_argument("--stl", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if bool(a.stl) != bool(a.out):
        ap.error("Use --stl with --out")
    if a.project:
        s = read_project(a.project)
    else:
        profiles, s = selected(config_root())
        if a.stl:
            s = create(a.stl, a.out, profiles, s)
    path = a.project or a.out
    print(
        json.dumps(
            dict(
                source="project" if a.project else "Studio saved presets",
                settings=s,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest() if path else None,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

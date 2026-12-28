"""Composable helpers for trusted CAD adapters. No printer or network operations."""

import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def finite(v):
    return type(v) in (float, int) and math.isfinite(v)


def slice_solid(out, template, options, cm3):
    """Keep one fixed recipe. Caller supplies oriented.stl and confirms the reference matches template."""
    from inventory import material_conflict
    import project
    import recipe
    import sweep

    template = Path(template).resolve(strict=True)
    config, volume = sweep.inspect(template)
    if warning := material_conflict(template.name):
        raise ValueError(warning)
    origin = sha(template)
    if options["baseline"]:
        source = template
    else:
        source = out / "generated.3mf"
        project.package(template, out / "oriented.stl", source)
        _, volume = sweep.inspect(source)
    if not finite(cm3) or cm3 <= 0 or abs(volume / cm3 - 1) > 0.005:
        raise ValueError("CAD and sliced volume mismatch")
    d = out / "slice"
    d.mkdir()
    settings = dict(
        layer=float(config["layer_height"]),
        loops=int(config["wall_loops"]),
        infill=int(config["sparse_infill_density"].rstrip("%")),
    )
    # Each part uses its original settings verbatim, independent of the CAD trial index.
    row = recipe.evaluate(
        settings,
        d,
        dict(
            template=str(source),
            scripts=options["scripts"],
            baseline=True,
            structural=False,
            airflow=False,
        ),
    )
    if sha(template) != origin:
        raise ValueError("Template changed")
    return {
        k: row[k]
        for k in (
            "minutes",
            "grams",
            "slice_ok",
            "recipe_ok",
            "support_min",
            "slicer_version",
            "plate",
            "filament",
            "project_sha256",
            "first_layer_wall",
            "settings",
            "diagnostics",
        )
    } | {"template_sha": origin}


def solve_local(out, configs, sizes, ccx="ccx"):
    """Run two structural grids for each named pad group, on this host only."""
    if (
        len(sizes) != 2
        or not all(finite(x) for x in sizes)
        or not sizes[0] > sizes[1] > 0
    ):
        raise ValueError("Use two positive mesh sizes, coarse then fine")
    loads = {}
    for i, (name, config) in enumerate(configs.items()):
        if not name.isidentifier():
            raise ValueError("Use simple config names")
        cfg = out / f"pads{i}.json"
        spec = dict(config["print_model"])
        gcode = out / "slice/plate_1.gcode"
        spec.setdefault("gcode_sha256", sha(gcode))
        cfg.write_text(json.dumps(dict(config, print_model=spec), allow_nan=False))
        dest = out / f"fea{i}"
        cmd = [
            os.environ.get("FEA_PYTHON", sys.executable),
            str(Path(__file__).with_name("simulate.py")),
            str(out / "part.step"),
            str(cfg),
            str(dest),
            "--sizes",
            *map(str, sizes),
            "--ccx",
            str(ccx),
        ]
        if os.environ.get("FEA_MATERIAL_CARD"):
            cmd.extend(["--material-card", os.environ["FEA_MATERIAL_CARD"]])
        subprocess.run(cmd, check=True)
        comparison = json.loads((dest / "comparison.json").read_text())
        evidence = comparison["print_model"]
        if evidence["slice"]["gcode_sha256"] != sha(gcode) or comparison[
            "step_sha256"
        ] != sha(out / "part.step"):
            raise ValueError("Print evidence changed")
        results = comparison["structure"]
        if len(results) != 2:
            raise ValueError("Incomplete mesh study")
        for size, mesh in zip(sizes, results):
            if mesh["config"] != {
                k: v for k, v in config.items() if k != "print_model"
            }:
                raise ValueError("Wrong solver configuration")
            mesh["config"] = config
            mesh["print_evidence"] = evidence
            loads[f"{name}-{size:g}"] = mesh
    (out / "loads.json").write_text(json.dumps(loads, allow_nan=False, indent=2))
    return loads


def structural_metrics(step, cm3, configs, sizes, loads):
    """Check evidence from solve_local or the same solver on an authorised host."""
    if (
        not configs
        or len(sizes) != 2
        or not all(finite(x) for x in sizes)
        or not sizes[0] > sizes[1] > 0
    ):
        raise ValueError("Two ordered grids and explicit load groups required")
    if not finite(cm3) or cm3 <= 0:
        raise ValueError("Positive CAD volume required in cm³")
    ref = sha(step)
    metrics = {}
    errors = []
    reactions = []
    changes = []
    peaks = []
    versions = set()
    for name, config in configs.items():
        if not config["loads_N"]:
            raise ValueError("Missing load case")
        pair = [loads[f"{name}-{size:g}"] for size in sizes]
        for size, mesh in zip(sizes, pair):
            if (
                mesh["step_sha256"] != ref
                or mesh["config"] != config
                or mesh["size"] != size
                or set(mesh["results"]) != set(config["loads_N"])
            ):
                raise ValueError("Wrong STEP, load, mesh or missing result")
            if not finite(mesh["volume_mm3"]) or mesh["volume_mm3"] <= 0:
                raise ValueError("Invalid mesh volume")
            versions.add(mesh["gmsh"])
            errors.append(abs(mesh["volume_mm3"] / (1000 * cm3) - 1))
            for val in mesh["results"].values():
                err = val["reaction_error"]
                if not finite(err) or err < 0:
                    raise ValueError("Invalid reaction error")
                reactions.append(err)
        coarse, fine = pair
        if "print_model" in config:
            evidence = fine["print_evidence"]
            if evidence != coarse["print_evidence"] or evidence["slice"][
                "gcode_sha256"
            ] != sha(Path(step).parent / "slice/plate_1.gcode"):
                raise ValueError("Missing or stale deposition evidence")
            metrics["print_review"] = True
            metrics["material_sha"] = evidence["material"]["card_sha256"]
            for case, values in evidence["grids"][-1]["cases"].items():
                for load, fields in values.items():
                    for key, value in fields.items():
                        metrics[f"struct_print_{case}_{load}_{key}"] = value
        for load in fine["results"]:
            for key in ("mean_loaded_mm", "max_mm", "vm_p99_MPa", "vm_peak_MPa"):
                label = f"struct_{load}_{key}"
                if label in metrics:
                    raise ValueError("Load names must be unique across pad groups")
                a, b = [mesh["results"][load][key] for mesh in (coarse, fine)]
                if not all(finite(x) and x >= 0 for x in (a, b)):
                    raise ValueError("Invalid structural metric")
                metrics[label] = b
                (peaks if key == "vm_peak_MPa" else changes).append(
                    abs(a - b) / max(b, 1e-20)
                )
    if len(versions) != 1 or not next(iter(versions)):
        raise ValueError("Inconsistent mesh versions")
    config_sha = hashlib.sha256(
        json.dumps([configs, sizes], sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    return dict(
        metrics,
        structure_ok=max(errors) < 0.005 and max(reactions) <= 0.001,
        step_sha=ref,
        load_spec_sha=config_sha,
        gmsh=next(iter(versions)),
        reaction_error=max(reactions),
        volume_error=max(errors),
        mesh_change=max(changes),
        peak_mesh_change=max(peaks),
    )

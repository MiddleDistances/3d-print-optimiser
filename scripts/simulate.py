"""Run structural comparisons. Only --airflow enables the optional project CFD case."""

import argparse
import json
import subprocess
import sys
import hashlib
from pathlib import Path
from airflow import evaluate


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", type=Path)
    p.add_argument("loads", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument(
        "--sizes", type=float, nargs="+", help="Also run diagnostic solid grids"
    )
    p.add_argument("--gcode", type=Path)
    p.add_argument("--material-card", type=Path)
    p.add_argument(
        "--solid-only", action="store_true", help="Diagnostic only, no print evidence"
    )
    p.add_argument("--ccx", default="ccx")
    p.add_argument("--airflow", action="store_true")
    p.add_argument("--flow-spec", type=Path)
    p.add_argument(
        "--case",
        type=Path,
        help="Completed OpenFOAM case, or fresh directory for runner",
    )
    p.add_argument(
        "--runner",
        type=Path,
        help="Trusted executable taking STEP path and new case directory",
    )
    a = p.parse_args()
    if a.airflow != bool(a.case and a.flow_spec) or (
        not a.airflow and (a.runner or a.case or a.flow_spec)
    ):
        p.error("Specify --airflow --case DIR --flow-spec JSON together for CFD")
    if a.solid_only and (not a.sizes or a.gcode or a.material_card):
        p.error("--solid-only requires --sizes and excludes print inputs")
    a.sizes = a.sizes or []
    if (
        a.sizes
        and len(set(a.sizes)) < 2
        or len(set(a.sizes)) != len(a.sizes)
        or not all(0 < h < 1e6 for h in a.sizes)
    ):
        p.error("Supply distinct positive mesh sizes, coarse first")
    if a.sizes != sorted(a.sizes, reverse=True):
        p.error("Use descending sizes")
    step = a.step.resolve(strict=True)
    a.out.mkdir(parents=True, exist_ok=False)
    result = dict(
        airflow="disabled",
        structure=[],
        strength_verified=False,
        solid_role="geometry diagnostic only",
        step_sha256=hashlib.sha256(step.read_bytes()).hexdigest(),
    )
    if not a.solid_only:
        from path_fea import run

        g = a.gcode or a.out.parent / "slice/plate_1.gcode"
        if not g.is_file():
            p.error("Provide the matching single-part --gcode")
        cfg = json.loads(a.loads.read_text())
        if "print_model" not in cfg:
            p.error("Missing print_model. See references/print-paths.md")
        result["print_model"] = run(g, cfg, a.out / "print", a.ccx, a.material_card)
    else:
        result["print_model"] = "disabled for geometry diagnostic"
    if a.airflow:
        if a.runner:
            if a.case.exists():
                raise FileExistsError(a.case)
            subprocess.run(
                [a.runner.resolve(strict=True), step, a.case.resolve()],
                check=True,
                timeout=7200,
            )
        result["airflow"] = dict(
            mode="fresh" if a.runner else "reviewed prior case",
            **evaluate(a.case, json.loads(a.flow_spec.read_text())),
        )
    if a.sizes:
        diagnostic = json.loads(a.loads.read_text())
        diagnostic.pop("print_model", None)
        if diagnostic.get("pad_cases"):
            p.error("Per-pad forces require print-only solver")
        solid_cfg = a.out / "solid-config.json"
        solid_cfg.write_text(json.dumps(diagnostic))
    for i, h in enumerate(a.sizes):
        d = a.out / f"grid{i}"
        subprocess.run(
            [
                sys.executable,
                Path(__file__).with_name("solid.py"),
                step,
                solid_cfg,
                d,
                "--size",
                str(h),
                "--ccx",
                a.ccx,
            ],
            check=True,
        )
        from collect_solid import collect

        collect(d)
        result["structure"].append(json.loads((d / "structural.json").read_text()))
    if a.sizes:
        left, right = result["structure"][-2:]
        result["relative_change_vs_finer"] = {
            k: {
                m: abs(v[m] - left["results"][k][m]) / max(abs(v[m]), 1e-20)
                for m in ["mean_loaded_mm", "max_mm", "vm_p99_MPa", "vm_peak_MPa"]
            }
            for k, v in right["results"].items()
        }
    (a.out / "comparison.json").write_text(
        json.dumps(result, indent=2, allow_nan=False)
    )


if __name__ == "__main__":
    main()

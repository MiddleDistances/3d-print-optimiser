"""Compare two complete trusted plates with explicit structural load cases."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import archive
import bambu
import beads
import printability

HERE = Path(__file__).resolve().parent


def recipes_for(
    obj_name: str, part_class: str = "flat_panel"
) -> dict[str, tuple[list[str], list[str]]]:
    """Return high-ROI Bambu Studio (--set, --object) recipes for P2S 0.4 mm PLA Basic.

    part_class:
      - 'flat_panel': decks/plates where top/bottom skins + 8% sparse infill dominate.
      - 'cantilever_3d': thick bearing towers/brackets where 4 walls + 25% grid dominate.
    """
    if part_class == "flat_panel":
        return {
            "stock": ([], []),
            "shells4_w3_g8_b60": (
                [],
                [
                    f"{obj_name}:top_shell_layers=4",
                    f"{obj_name}:top_shell_thickness=1.12",
                    f"{obj_name}:bottom_shell_layers=4",
                    f"{obj_name}:wall_loops=3",
                    f"{obj_name}:sparse_infill_density=8%",
                    f"{obj_name}:infill_direction=0",
                    f"{obj_name}:bridge_speed=60",
                ],
            ),
            "shells5_w3_g8_b60": (
                [],
                [
                    f"{obj_name}:top_shell_layers=5",
                    f"{obj_name}:top_shell_thickness=1.40",
                    f"{obj_name}:bottom_shell_layers=5",
                    f"{obj_name}:wall_loops=3",
                    f"{obj_name}:sparse_infill_density=8%",
                    f"{obj_name}:infill_direction=0",
                    f"{obj_name}:bridge_speed=60",
                ],
            ),
            "walls3_g8_b60": (
                [],
                [
                    f"{obj_name}:wall_loops=3",
                    f"{obj_name}:sparse_infill_density=8%",
                    f"{obj_name}:infill_direction=0",
                    f"{obj_name}:bridge_speed=60",
                ],
            ),
            "arachne_b60": (
                ["wall_generator=arachne"],
                [f"{obj_name}:bridge_speed=60"],
            ),
        }
    if part_class == "cantilever_3d":
        return {
            "stock": ([], []),
            "walls4_g25_a0_b60": (
                [],
                [
                    f"{obj_name}:wall_loops=4",
                    f"{obj_name}:sparse_infill_density=25%",
                    f"{obj_name}:infill_direction=0",
                    f"{obj_name}:bridge_speed=60",
                ],
            ),
            "shells4_w4_g25_a0_b60": (
                [],
                [
                    f"{obj_name}:top_shell_layers=4",
                    f"{obj_name}:top_shell_thickness=1.12",
                    f"{obj_name}:bottom_shell_layers=4",
                    f"{obj_name}:wall_loops=4",
                    f"{obj_name}:sparse_infill_density=25%",
                    f"{obj_name}:infill_direction=0",
                    f"{obj_name}:bridge_speed=60",
                ],
            ),
            "walls4": ([], [f"{obj_name}:wall_loops=4"]),
        }
    raise ValueError(f"Unknown part_class {part_class!r}")


def gate0_assembly_clearance(
    candidate_shape,
    assembly_step: Path,
    replace_suffix: str,
    vol_tol_mm3: float = 0.001,
) -> dict:
    """Gate 0: verify single valid solid and zero static overlaps against Assembly.step."""
    import build123d as b

    if not candidate_shape.is_valid or len(candidate_shape.solids()) != 1:
        return {
            "pass": False,
            "reason": "Invalid or multi-solid CAD candidate",
            "overlaps": [],
        }
    asm = b.import_step(assembly_step)
    if (
        not replace_suffix
        or len(asm.children) < 2
        or sum(p.label.endswith(replace_suffix) for p in asm.children) != 1
    ):
        raise ValueError("Need one identifiable replaced component and its neighbours")
    others = [p for p in asm.children if not p.label.endswith(replace_suffix)]
    cbb = candidate_shape.bounding_box()
    overlaps = []
    for p in others:
        pbb = p.bounding_box()
        if any(
            min(tuple(cbb.max)[k], tuple(pbb.max)[k])
            - max(tuple(cbb.min)[k], tuple(pbb.min)[k])
            < 1e-5
            for k in range(3)
        ):
            continue
        inter = candidate_shape & p
        vol = inter.volume if inter is not None else 0.0
        if vol > vol_tol_mm3:
            overlaps.append({"part": p.label, "volume_mm3": round(vol, 5)})
    return {
        "pass": len(overlaps) == 0,
        "checked_parts": len(others),
        "overlaps": overlaps,
    }


def gate0(project, target):
    audit = archive.audit_archive(project)
    _, _, objects, _ = bambu.inspect_project(project)
    matches = [
        oid
        for oid, obj in objects.items()
        if target in (oid, obj.get("name"))
        or (obj.get("name") and target == Path(obj["name"]).stem)
    ]
    ids = [obj.get("_identify_ids", []) for obj in objects.values()]
    if (
        len(matches) != 1
        or any(len(x) != 1 for x in ids)
        or len({x[0] for x in ids}) != len(ids)
    ):
        raise ValueError(
            "Need one uniquely identified part and one instance per object"
        )
    if (
        not audit["manifold"]
        or audit["xy_overlaps"]
        or any("_parts" in obj for obj in objects.values())
    ):
        raise ValueError("Check meshes, modifiers and plate spacing")
    audit["bed_origin_mm"] = beads.origin_from_3mf(project, matches[0]).tolist()
    return audit


def slice_plate(project, cache, *options):
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(HERE / "bambu.py"),
            str(project),
            "--cache",
            str(cache),
            "--gcode-stats",
            *options,
        ],
        capture_output=True,
        text=True,
        timeout=1800,
    )
    if not proc.stdout:
        raise ValueError(proc.stderr[-400:])
    row = json.loads(proc.stdout)["plates"][0]
    if proc.returncode:
        raise ValueError(row.get("error", "Slice failed"))
    if row["input_sha256"] != archive.sha256(project):
        raise ValueError("Input changed during slicing")
    return row


def gate1(project, target, loads, cache, pitch, cad_size_mm=None):
    row = slice_plate(project, cache, "--only", target)
    path = Path(row["evidence"]) / "plate_1.gcode"
    if archive.sha256(path) != row["gcode_sha256"]:
        raise ValueError("G-code changed")
    diag = printability.analyze_gcode(path, cad_size_mm=cad_size_mm)
    if not diag["ok"]:
        fails = "; ".join(
            f"{f['code']}: {f['detail']}"
            for f in diag["flags"]
            if f["severity"] == "fail"
        )
        raise ValueError(f"Gate 1 printability failed: {fails or 'unresolved failure'}")
    result = beads.solve_loads_config(path, loads, (pitch,))
    if not result["grids"][0]["vol_ok"]:
        raise ValueError("Coarse mapped volume error exceeds 5%")
    return dict(slice=row, printability=diag, coarse=result)


def stable_rank(pairs):
    if not pairs:
        return False
    return all(min(deltas) >= 0 or max(deltas) <= 0 for deltas in pairs.values())


def gate2(screens, loads, pitch):
    fine = []
    deltas = {}
    for screen in screens:
        path = Path(screen["coarse"]["gcode"])
        if archive.sha256(path) != screen["slice"]["gcode_sha256"]:
            raise ValueError("Screen G-code changed")
        grid = beads.solve_loads_config(
            path, loads, (pitch,), ("nominal", "lower_moduli")
        )["grids"][0]
        if not grid["vol_ok"]:
            raise ValueError("Fine mapped volume error exceeds 5%")
        fine.append(grid)
    for key in list(loads.get("loads_N", {})) + list(loads.get("pad_cases", {})):
        values = []
        for grids, case in (
            ([s["coarse"]["grids"][0] for s in screens], "nominal"),
            (fine, "nominal"),
            (fine, "lower_moduli"),
        ):
            a, b = [g["cases"][case][key]["max_mm"] for g in grids]
            values.append(round(b - a, 6))
        deltas[key] = values
    return dict(
        fine=fine, displacement_delta_mm=deltas, rank_stable=stable_rank(deltas)
    )


def gate3(project, cache, repeats=3):
    row = slice_plate(project, cache, "--repeats", str(repeats))
    audit = archive.audit_archive(project)
    if (
        row["input_sha256"] != audit["plate_sha256"]
        or not audit["manifold"]
        or audit["xy_overlaps"]
    ):
        raise ValueError("Stale or invalid plate")
    if audit.get("mixed_scale_plate") and bambu.MIXED_SCALE_WARNING not in row["warnings"]:
        row["warnings"].append(bambu.MIXED_SCALE_WARNING)
    row["gui_parity_ok"] = not any("GUI parity risk" in s for s in row["warnings"])
    row["pass"] = row["gui_parity_ok"]
    row["archive"] = audit
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("projects", nargs=2, type=Path)
    ap.add_argument("--target", required=True)
    ap.add_argument("--loads", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--pitch", nargs=2, type=float, default=(2.5, 1.6667))
    ap.add_argument("--repeats", type=int, default=3)
    a = ap.parse_args()
    if not 0 < a.pitch[1] < a.pitch[0] or a.repeats < 1:
        ap.error("Provide coarse then finer positive pitches and positive repeat count")
    a.out.mkdir(parents=True, exist_ok=False)
    cache = a.out / "cache"
    report = {
        "status": "incomplete",
        "assembly": "requires separate installed CAD check",
        "GUI_preview": "pending",
    }
    try:
        loads = json.loads(a.loads.read_text())
        report["loads"] = loads
        report["gate0"] = [gate0(p, a.target) for p in a.projects]
        if report["gate0"][0]["bed_origin_mm"] != report["gate0"][1]["bed_origin_mm"]:
            raise ValueError(
                "Part placement changed. Transform loads explicitly with an adapter"
            )
        report["gate1"] = [
            gate1(
                p,
                a.target,
                loads,
                cache,
                a.pitch[0],
                cad_size_mm=audit["mesh_checks"][0]["size_mm"]
                if len(audit.get("mesh_checks") or []) == 1
                else None,
            )
            for p, audit in zip(a.projects, report["gate0"])
        ]
        for audit, screen in zip(report["gate0"], report["gate1"]):
            if audit["plate_sha256"] != screen["slice"]["input_sha256"]:
                raise ValueError("Plate changed after Gate 0")
        report["gate2"] = gate2(report["gate1"], loads, a.pitch[1])
        if not report["gate2"]["rank_stable"]:
            raise ValueError("Displacement ranking reversed")
        report["gate3"] = [gate3(p, cache, a.repeats) for p in a.projects]
        for screen, row in zip(report["gate1"], report["gate3"]):
            if (
                not row["pass"]
                or screen["slice"]["input_sha256"] != row["input_sha256"]
            ):
                raise ValueError("GUI override risk or changed plate")
        report["status"] = "numerical checks complete"
    except Exception as exc:
        report["error"] = str(exc)
        raise
    finally:
        (a.out / "report.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n"
        )
    print(a.out / "report.json")


if __name__ == "__main__":
    main()

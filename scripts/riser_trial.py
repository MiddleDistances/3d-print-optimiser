"""Live CadQuery + CalculiX + Bambu trial helper for reviewed single-body adapters."""

from pathlib import Path
import cadquery as cq
import numpy as np
import trimesh
import geometry, functional, riser_cad, riser_fields, static_twist


def trial(
    edit,
    out,
    options,
    *,
    original,
    change,
    orient,
    protected,
    keepouts,
    template,
    toolpaths,
    configs,
    sizes,
    normal,
    radius,
    volume,
    ccx="ccx",
    twist=None,
    airflow=None,
):
    """Run a fresh baseline or one additive trial with a project-defined change function.
    Use the same installed coordinates, plate orientation and recipe for the whole family.
    The adapter must independently confirm that the template matches the original CAD.
    """
    check = riser_fields.check
    original = Path(original).resolve(strict=True)
    base = riser_cad.one(cq.importers.importStep(str(original)).val())
    body = riser_cad.one(change(base, edit)) if edit else base
    if edit:
        check(
            body.Volume() > base.Volume() + 0.001
            and abs(base.cut(body).Volume()) < 0.001,
            "Expected purely additive repair",
        )
    cm3 = geometry.compare(base, body, protected, keepouts)
    step = out / "part.step"
    cq.exporters.export(body, str(step))
    cad = riser_cad.scan(step, options["sites"])
    plate = orient(body)
    check(
        abs(plate.Volume() / body.Volume() - 1) < 1e-6
        and abs(plate.BoundingBox().zmin) < 0.001,
        "Invalid build transform",
    )
    mesh = out / "oriented.stl"
    cq.exporters.export(plate, str(mesh), tolerance=0.025, angularTolerance=0.065)
    stl = trimesh.load(mesh, force="mesh")
    check(
        stl.body_count == 1
        and stl.is_volume
        and abs(stl.volume / 1000 / cm3 - 1) < 0.005,
        "Invalid print mesh",
    )
    m = functional.slice_solid(
        out, template, dict(baseline=not edit, scripts=str(Path(__file__).parent)), cm3
    )
    m.update(geometry_ok=True, volume_cm3=cm3, step_sha=functional.sha(step))

    def add(extras, key):
        check(
            not set(extras).intersection(m) and extras.get(key) is True,
            "Unverified or overlapping metrics: " + key,
        )
        m.update(extras)

    add(toolpaths(out / "slice/plate_1.gcode", edit), "toolpaths_ok")
    if options["airflow"]:
        check(callable(airflow), "Missing CFD verifier")
        add(airflow(step, out), "airflow_ok")
    loads = functional.solve_local(out, configs, sizes, ccx)
    m.update(functional.structural_metrics(step, cm3, configs, sizes, loads))
    pairs = [
        [out / f"fea{i}" / f"grid{j}" for j in range(2)] for i in range(len(configs))
    ]
    if twist:
        pair = pairs[list(configs).index(twist["group"])]
        dest = [out / f"twist{j}" for j in range(2)]
        for src, d in zip(pair, dest, strict=True):
            static_twist.solve(src, d, twist["axis"], twist["torque_Nm"], ccx)
        pairs.append(dest)
    fields = riser_fields.analyse(
        step, pairs, np.asarray(normal), radius, volume, options["sites"]
    )
    check(
        cad["step_sha"] == m["step_sha"] == fields["step_sha"],
        "CAD changed during simulation",
    )
    return dict(metrics=m, fields=fields, cad=cad)

# Finding and relieving stress concentrations in printed parts

For structural work follow [print-paths.md](print-paths.md) first. Solid fields and legacy examples are geometry diagnostics only. Use matching slice evidence and published material sensitivity before comparing designs.

Use this branch for functional design reviews and strength optimisation, including ordinary requests like “make this survive the trip” or “stop this tab breaking”. Explain the location, load and proposed fix in plain language. For a review alone, return the evidence and proposed changes. For authorised optimisation, do the set-up and run the loop yourself. Keep source CAD, prints and printer queues untouched.

## Locate the problem before choosing a fix

1. Establish the installed coordinate frame in mm, print orientation, build normal, material, real contact surfaces, restraints and likely forces. Include lever arms, torque and transport when relevant. Read simulation.md, stress-view.md and knock.md as applicable. Use explicit assumptions for exploratory loads. No load evidence means geometry leads only. Never invent a service rating.
2. Inspect CAD and toolpaths. Look at inside corners, thin ligaments around slots and inserts, sudden section changes, rigid-to-flexible transitions, rib ends, seams and interlayer peel. Review curved roots, discontinuities and load paths even when the edge scan is clean. Protect holes, threads, intentional flexures, mating surfaces, tool access, edge distances and moving or fluid volumes. Keep clearances during insertion too.
3. Generate two independent meshes of the same STEP with the same load patches. For single-body solids the scripts use the saved C3D10 fields from solid.py and static_twist.py. Set S to the scripts folder. PY needs NumPy, SciPy and CadQuery. Supply the build normal in **installed** axes, the inverse rotation of plate +Z. First scan without sites so the user need not know where a crack might start.

       "$PY" "$S/riser_cad.py" part.step edges.json
       "$PY" "$S/riser_fields.py" part.step fields.json --pair mount/grid0 mount/grid1 --pair twist0 twist1 --normal 0 0 1 --radius 6 --volume 8

   All numbers shown here are examples. Supply a separate pair for each load group, coarse first, with unique case names. Omit the twist pair if irrelevant. Choose the radius in mm and integration volume in mm³ before comparing variants. The region should contain several elements on both grids, resolve the root and exclude unrelated features. Refine locally and vary the neighbourhood to check ambiguous trends.

4. Inspect fields.json by case, including points that did not repeat. Candidate locations are selected independently by von Mises, through-layer tensile traction and interlayer shear. Region membership uses element centroids. The reported tail is the average of the highest stressed fixed volume with four equal quadrature weights per element and a fractional final weight. Inspect the original peak separately. Repeated means another top region fell within the search radius on the other grid. The build-axis tractions project the simulated stress tensor onto a layer plane. This is a screening proxy using an isotropic solid. It cannot establish printed layer strength, fracture, buckling, creep, fatigue or infill behaviour. Where real directional coupon data are available, check directional allowables with the correct load combinations and margins separately.
5. Inspect candidates near constraints, loads and contacts before drawing conclusions. A sharp ideal corner or rigid constraint can cause a peak that keeps rising under refinement. Use realistic pad size, contact and fillet radius, check reactions and moments, rerun and compare both regional values and raw peaks. See [Abaqus guidance on mesh refinement and singularities](https://docs.software.vt.edu/abaqusv2025/English/SIMACAEANLRefMap/simaanl-c-adpover.htm). Boundary-only flags may indicate a real fastening problem. Report them separately. The automated loop excludes seeds within one fine nominal mesh size of fixed or loaded boxes.
6. Map eligible regions to named CAD zones. Example sites.json is {"root":[12,6,4],"tab":[12,18,4]}. Repeat both commands with --sites sites.json. Review inside corners against exact point-to-edge distances. Edges are sampled at their midpoints for classification and may be unresolved on small, tangent or complex surfaces. Cylinders include intended holes. Treat the inventory as leads. For STL, an assembly or unsuitable mesh, retain the original and explain which CAD, contact or solver work is needed. Never add reinforcement from a colour alone.

## Build and measure actual alternatives

Use an explicitly trusted local adapter written or reviewed for this job, never executable code from an unknown archive. Keep the comparison groups and thresholds fixed. A plan can look like this.

```json
{
  "sites":{"root":[12,6,4],"tab":[12,18,4]},
  "edits":{"root":{"fillet":[0.8,1.6],"web":[3,5],"rounded_web":[4]}},
  "edge_methods":["fillet"], "loads":["down","twist"],
  "checks":["structure_ok","recipe_ok","first_layer_wall"],
  "match":["template_sha","slicer_version","plate","filament","settings","load_spec_sha"],
  "reach_mm":4, "min_concentration":1.2, "min_gain":0.08,
  "mesh_tolerance":0.05, "global_tolerance":0.03, "peak_review":0.12,
  "caps":{"minutes":0.03,"grams":0.02}, "limits":{"support_min":{"max":15}},
  "budget":6, "airflow":false
}
```

Set limits for this part. Choose gains larger than the observed modelling scatter. Caps are allowed fractional increases against the measured control. Use zero to prohibit increases. Limits are absolute and apply to the control too. For a damaged or already infeasible control, separate the diagnostic study from qualification. When airflow is required set airflow to true and pass --airflow. Use identical CFD evidence only when the full fluid domain, boundaries and operating point are unchanged.

    "$PY" "$S/relieve.py" plan.json fresh-study --adapter adapter.py

The entry point is evaluate(edit, out, options). The first edit is an empty dictionary for the control. Each later edit supplies site, kind and positive size. The adapter maps each family to an allowed shape and units. options includes sites and airflow. Build every trial from the original, retain the installed part.step in out and return metrics, fields and cad. The live helper riser_trial.trial joins CAD, mesh export, Bambu slicing, toolpath checks and both static meshes for the supported clean P2S template in iteration.md. Example adapter structure follows. Define the project functions and settings in the same trusted adapter.

```python
from riser_cad import fillet, web
from riser_trial import trial

def change(solid, edit):
    location = approved[edit["site"]]
    size = edit["size"]
    if edit["kind"] == "fillet":
        return fillet(solid, location["edges"], size)
    if edit["kind"] == "web":
        return web(solid, location["plane"], location["profile"](size), location["width"])
    if edit["kind"] == "rounded_web":
        return make_blended_gusset(solid, location, size)
    raise ValueError("Unknown change")

def evaluate(edit, out, options):
    return trial(edit, out, options, original=source_step, change=change,
        orient=to_bed, protected=unchanged_masks, keepouts=clearance_masks,
        template=original_project, toolpaths=inspect_extrusions,
        configs=load_groups, sizes=mesh_sizes, normal=build_normal,
        radius=region_radius, volume=tail_volume, ccx=solver_path,
        twist=torque_config, airflow=check_flow)
```

Use edge selectors from the original CAD scan. Re-match geometry, never rely on an old topology index. Change a native radius parameter for existing blends. A web needs positive overlap, a supported load path and an explicit local plane. Try slender tapered webs and softened terminations. Check both ends, base peel, thick junctions, seam location, access, unsupported spans, warping and slicer path continuity. Test a radius-only trial and a no-web control. Keep the same walls for attribution. Do a separate matched sweep for orientation, walls, rib spacing or process changes, then recheck the combined candidate. Never assume the solid solver accounts for a change in wall loops or infill.

- Supply protected and keepouts as maps of installed CAD masks for geometry.compare. Confirm the unchanged template and oriented original overlap before starting. The orient callback returns one solid resting on the bed. Check the normal against that transformation. toolpaths(gcode_path, edit) returns toolpaths_ok and evidence for new extrusions, critical sections and supports. airflow(step, out) returns airflow_ok plus the CFD evidence when enabled. These callbacks must measure the actual job.
- configs maps group names to solid.py configurations. sizes is [coarse_mm, fine_mm]. Optional twist is a dictionary with group, axis and torque_Nm. For another solver host or slicer, supply equivalent verified measurements. Return cad from riser_cad.scan(step, sites), fields from riser_fields.analyse(step, pairs, normal, radius, volume, sites), and metrics with step_sha, geometry_ok, slice_ok, toolpaths_ok, volume_cm3, minutes, grams, plus every plan check, match and limit. Preserve source, solver and slicer identities. Verify evidence before reuse.
- For required shocks, heat or other additional checks add a service list of case names to the plan. Implement verify(control, trial, out, names) on the adapter. It receives both reports and runs matched tests on surviving trials. Return control_sha, step_sha and cases mapping each name to status (passed, review or rejected) and evidence. To also evaluate static rejects, set options.verify_rejected to true. Record the actual inputs, raw outputs, tolerances and sensitivity. Missing data must block the trial. A dynamic stress snapshot at peak travel is not a time envelope. Compare every important pulse and inspect new peaks.
- One run prioritises the highest persistent concentration in eligible sites using the smaller regional von Mises to case P99 ratio across both meshes. Set objective to opening or shear instead for a layer-dominated problem. These modes normalise the chosen layer traction by the same case von Mises P99, so choose min_concentration on that scale. It probes each family, then favours screened families with lower worst-grid local stress. The budget includes the control. For multiple roots, also run focused plans for other critical sites, including layer-dominated locations, and retest any combination. Sites outside the approved zones, weak layers and near-boundary issues always need a separate review.
- Inspect hotspots.json, ledger.jsonl, comparison.csv, summary.json and per-trial evidence. Failed trials remain in the ledger. Only screened candidates and the original enter the three-objective frontier for worst-grid site stress ratio, time and filament. Keep elevated peaks, shifted concentrations, solver errors, absent checks and inconclusive results out of recommendations. When nothing clears the limits, retain the control, state the failure mode and propose the next experiment. Report material including supports, direction of layers, assumptions, unresolved risks and the physical proof test still needed. Never automatically print.

# Automatic design and recipe search

For structural work follow [print-paths.md](print-paths.md) first. Solid fields and legacy examples are geometry diagnostics only. Use matching slice evidence and published material sensitivity before comparing designs.

## Choose the right experiment

First describe success in the part's installed position. Record controls, critical dimensions, uncertainty and failures that make a variant unusable. Pick a small set of independent variables with useful physical ranges. Never import a previous part's loads, safety factors, fan curves or clearances by default. Use the user's project and measurements. When key evidence is missing, do independent checks, state the gap and withhold functional recommendations.

| Part | Freeze or bound | Vary first | Evidence needed before preferring a change |
|---|---|---|---|
| Bracket, mount, shelf | Contact pads, bolt holes, tool access, envelope | Rib root, pitch, end radius, panel gauge, orientation | Worst load directions, deflection, stress and layer separation, hot creep or impact as applicable |
| Duct, shroud | Fluid region, port axes, seals, blade and service clearances | External webs along load paths and panel gauge | Structural cases and, when enabled, pressure loss and branch balance at matched conditions |
| Wedge, connector, clip, thread | Engagement, stop, taper, insertion path and tolerances | Layer, seam, lead-in or relief outside the interface | Fit coupons, insertion, pull-out and cycle tests as applicable. Large-strain flexures need a suitable nonlinear model |
| Housing, tray, lid, plumbing collar | Datum faces, lid sweep, seals, drainage and cable access | Local walls, return lips, corner webs, split or orientation | Warping, assembly and leakage checks, thermal and environmental exposure where relevant |
| Multi-part or moving assembly | Part transforms, pairwise clearances, motion path, distinct materials | Joint coupons, individual part recipes, plate layout | Assembly and motion checks. Keep modifiers and multi-plate projects in their native tool |
| Display piece, figurine, detailed surface | Silhouette, visible faces, smallest features | Orientation, variable layers, seam, support access | Preview detail and scarring. Ask for a sample if finish determines the outcome |

Treat continuous thin skins, infill, negative volumes, painted supports, overhangs, magnets, captive hardware and per-object settings explicitly. A slicer change can change strength even with identical CAD. A static, solid, isotropic model cannot assess the effect of changing infill, orientation or interlayer adhesion. Use calibrated data, an appropriate solver, or coupon tests. Don't remove material for pressure containment or safety-critical use without suitable analysis and validation.

## Route existing work

Set S to this skill's scripts directory and PY to the project Python. Use fresh destinations. Read project-local history for fit, failures and actual times if present. Scan only relevant folders.

    "$PY" "$S/inventory.py" --verify /path/to/print-projects --csv-out library.csv --json-out library.json > scan.log

This is local, read-only inspection. It deduplicates by content, abbreviates paths and records exceptions. A preflight pass identifies a possible recipe trial. It does not prove a file was printed or that its features will survive slicing. Inspect warnings, object overrides and minimum features. Keep embedded toolpaths as reference. Locate matching editable sources. Route unsupported profiles, complex assemblies and uncertain meshes to native review. Do not blindly replace geometry inside those files.

For a trusted single-part editable P2S 0.4 mm PLA Basic project copy references/recipe-plan.json to scratch. Replace template with an absolute path. Match baseline and grid to original layer, loops and infill, preserving intentional zero infill. Use only relevant axes. If a filename suggests another material, verify the intended filament against the project and use a correctly named copy with the correct profile. Review the first layer and support removal. Modified recipes set support gaps to one layer when supports are enabled. Set BAMBU_STUDIO to the full executable path if needed.

    "$PY" "$S/iterate.py" recipe-plan.json trial01 --adapter "$S/recipe.py"

The recipe adapter only compares estimates. It refuses structural and airflow requests. For another profile or complex file use a reviewed native slicer adapter or an explicit manual study. No printer connection is needed.

## Run editable designs

Build a trusted project-local Python adapter from the part's source. Do this as part of the task when source and requirements are available. Confirm the baseline against the original geometry, orientation and slice. Use one common recipe for shape changes. Budget several initial samples, a refinement batch and a challenge outside the current best region. Include a matched single-variable control and a combined change. Probe different rib positions, not just thickness. Split unrelated topologies into separate studies. Vary orientation or recipes separately after selecting feasible shapes unless interactions require a joint test.

    "$PY" "$S/iterate.py" design.json search01 --adapter /path/to/reviewed_adapter.py --airflow

Omit --airflow when disabled. Plans contain data only. The adapter runs with local permissions. Review it and its dependencies explicitly. Never execute scripts or commands sourced from a model archive or model metadata. Use absolute paths and trusted, local configuration. No remote solver or external transfer without authorisation.

Define evaluate(params, out, options). Each call runs in a separate process with a fresh working directory out. options includes scripts, baseline, structural and airflow. Use paths relative to the adapter's __file__ for source data. Return a JSON dictionary with finite positive minutes and grams from a real slice, literal booleans geometry_ok and slice_ok, and all requested metrics. Include evidence hashes and units. Return negative checks for expected infeasibility. Raise for infrastructure failure. Never substitute estimates for missing simulations.

1. Use geometry.compare on aligned solids and masks. Verify protected surfaces and their air or motion volumes in both directions, full envelope, hardware access and one valid body. Check rigid transform and bed contact before exporting out/part.step in installed axes and out/oriented.stl in print axes. Reject failed geometry early.
2. For the supported clean template use functional.slice_solid(out, template, options, cm3) with measured CAD volume. This helper expects the original editable project as template for the baseline. Confirm it matches the baseline solid independently. It uses the same recipe for generated shapes. Add a project-specific toolpaths_ok check on out/slice/plate_1.gcode to verify features and supports, including paths crossing critical thin sections. Inspect preview before release.
3. For a structural plan read simulation.md. With a suitable local environment, set configs to a dictionary of named load configurations with unique load names. Use sizes = [coarse_mm, fine_mm] chosen by mesh study. Call loads = functional.solve_local(out, configs, sizes, ccx) with the solver path. Set FEA_PYTHON if the solver environment differs. Merge functional.structural_metrics(out / "part.step", cm3, configs, sizes, loads) into the returned metrics. This checks STEP and config identity, reactions, mesh volumes and paired results. Include load_spec_sha and gmsh in match. Limit mesh_change, all relevant displacements and stresses. Inspect peak_mesh_change and hotspots separately. Add material allowables and serviceability limits where known.
4. Only when enabled, supply airflow_ok and flow_ metrics from a reviewed CFD case. Use airflow.evaluate and the workflow in simulation.md. Verify boundary conditions and solver completion. Reuse a field only after proving the entire modelled fluid domain and operating conditions unchanged. A new inlet, leakage path, blockage or relevant external obstruction requires new CFD. Record whether each result is fresh or shared.
5. Make checks and limits explicit in the plan. Include fit, temperature, noise, finish, strength and flow evidence as relevant. A booleans-only check is insufficient for a required numerical objective. Use matching evidence from comparable trials, keep all raw logs, and stop for missing critical inputs.

## Plan and decisions

Start with recipe-plan.json for field syntax. Give axes ordered, distinct values in physical order. baseline and optional seeds must each populate every axis. budget includes the baseline (up to 500 trials, maximum 50,000 grid points). batch is 1 to 8 workers. Respect memory, licenses and solver threading. patience counts rounds without a new nondominated cost pair. timeout_s applies per evaluation. Set structural and airflow explicitly. The airflow flag must match the plan. Use checks for additional required true fields, match for unchanged metadata (version, template, material, load or operating-point identifiers), and limits for numeric constraints. An illustrative plan fragment follows.

    "checks": ["fit_ok", "recipe_ok", "toolpaths_ok"],
    "match": ["template_sha", "slicer_version", "plate", "filament", "load_spec_sha", "gmsh"],
    "limits": {
      "struct_down_max_mm": {"max_ratio": 1, "max": 0.25},
      "struct_down_vm_p99_MPa": {"max_ratio": 1},
      "mesh_change": {"max": 0.05},
      "flow_static_Pa": {"max_ratio": 1},
      "flow_left": {"min": 0.49, "max": 0.51}
    }

Values here illustrate syntax only. Define limits from requirements before seeing outcomes. Ratios require a positive reference. For a signed or zero quantity use absolute limits. Flow and structural modes require corresponding prefixed limits and true airflow_ok or structure_ok. Omit irrelevant checks for other classes. Lock inputs and solver versions for the campaign.

The search tests the original first. A failed reference halts ranking. It samples seeds, probes between cheaper rejected and feasible designs, polls neighbouring trade-offs and explores unsampled regions. Stop at budget, patience, exhaustion or a broken run. Inspect summary.json, comparison.csv, ledger.jsonl and each evaluation.log. Treat incomplete runs as preliminary. Screened means the specified checks passed. The frontier includes designs where neither cost can be improved without worsening the other. better_than_baseline requires no regression in time or grams and a relative gain strictly above minimum_gain on at least one. Pick no replacement if differences are within modelling or print variability. A bounded study does not establish a global optimum.

Close the loop with measured outcomes when available. Separate archived, predicted, solver, printed and installed observations. Record actual fit, measured failure, time and grams against a project hash. Use this to calibrate a future study within a comparable printer, material and part family. Test changes with a withheld project and an expected refusal as well as a successful run. Run the offline regressions with `"$PY" -m unittest discover -s "$S/../tests"`.

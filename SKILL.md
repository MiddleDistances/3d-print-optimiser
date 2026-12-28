---
name: 3d-print-optimiser
description: Use the four-gate Bambu Studio workflow, automatic saved printer defaults, GUI support checks and extrusion-aware FEA. Optimise FDM parts, compare previous prints and automatically iterate CAD or slicer settings for time and material under strength, fit, finish and support constraints. Use for lightweighting, rib and strut layouts, material removal, topology searches, CPPN-NEAT, SIMP, competing solvers, 3MF, CadQuery, ducts, functional parts, variable walls, ribbing, print orientation, slicer trials, print history, static loads, torsion, knocks, transit shock, stress maps, Three.js views, G-code print lines, published directional material data, orthotropic FEA, optional airflow CFD, DFM, stress risers, crack prevention, weak points, layer splitting, fillets and gussets. Use when asked to toughen a part, keep it from snapping, or make it survive handling even without technical terms.
---

# Functional print optimisation

On a new setup read references/portable.md. Use the actual printer, nozzle, material and plate. Prefer the user's existing editable project. Keep all inputs unchanged. Separate CAD checks, slicer estimates, physical prints and installed results. Never initiate an upload or print as part of optimisation alone.

## Default workflow for new and existing projects

Read [the four gates](references/four-gates.md) before running optimisation. They govern all full comparisons. The search tools below generate and rank trials within these gates. For advice or inventory only, answer without starting a search.

1. Import the owner's defaults first. Set G to this skill's absolute scripts/gates directory. For a trusted editable project run `python3 -B "$G/defaults.py" --project input.3mf`. Its embedded settings and object overrides take precedence over the last GUI selection. For bare CAD or STL run `python3 -B "$G/defaults.py"` and create a fresh control using `--stl oriented.stl --out control.3mf`. Never borrow another job's profile. Do not read device credentials, copy the Studio configuration, sync an AMS or change printer settings.
2. Use the bundled native Bambu Studio CLI and four-gate runner for P2S, standard 0.4 mm and Bambu PLA Basic. Use project-specific load maps and validated adapters where available. Never substitute another slicer or infer hardware from a file name. If selected settings conflict with the brief, recover a matching saved project or request the missing information. Preserve other supported workflows for separately requested hardware.
3. Check geometry and assembly, screen isolated slices, verify finalists at two resolutions and material cases, then re-slice and audit the complete plate. Use the exact exported bytes for checks. A failed check excludes that trial. Missing evidence stays unresolved. For cost-only comparisons omit structural solves and make no stiffness claim. Record whether GUI totals were actually observed. Never send a print.
4. Read [the manufacturing findings](references/manufacturing-findings.md) for process choices. Treat past results as hypotheses. Never import old loads, coordinates or historical winners as defaults.

## 1. Establish a baseline
Read the project brief and any local print-history.jsonl. Protect mating faces, fasteners, internal passages, assembly access, thermal limits and critical directions of load. Distinguish measured dimensions from assumptions. Use the original geometry and recipe as control. Use a fresh work directory. Set S to this skill's scripts directory and PY to a Python interpreter with numpy and trimesh, plus cadquery for CAD generation. Check imports.

## 2. Optimise geometry before the recipe

For a full optimisation with editable geometry, **run a geometry comparison before tuning slicer settings**. Import the baseline first. Protect the exterior, fit, motion, service access, loads and material interfaces. Put any required revision changes in both control and candidate so their effect is separate. Keep the original and compare on identical hardware, orientation, wall and skin settings, infill, support, materials and plate layout.

1. Map the actual print direction, available depth, load paths and support contacts. Separate permanent infill from removable support and purge. Identify unnecessary volume and operations. Look for hidden underside overhangs as well as internal voids.
2. Where feasible, model a scalloped or hollow version. Compare sloped or vaulted closures, split spans with short webs, and preserve local attachment lands. Derive the slope from available rise, span, layer height and actual bead overlap. Treat 45 degrees as a trial, never a universal limit. A zero-infill slice is a useful boundary case but cannot substitute for shaping the CAD. If a cavity is unsuitable, document the specific reason and test another geometry lever where possible.
3. Verify the exported solid and interfaces. Inspect the first closing layer, unsupported spans, thin walls, trapped support and underside contacts in actual slices. Count new internal perimeters and solid skins. Reject a change if it loses a required feature. Report slower or heavier trials too. Retain the control if it wins.
4. Only then optimise the recipe and recheck finalists on the full plate. Report geometry-only, recipe-only and combined effects separately when applicable. For locked geometry, print-only requests or unsupported edits, explain the limitation and stay within scope. A single-filament runner rejecting a mixed plate does not block CAD work. Preserve actual colour assignments and use matched native Studio comparisons, clearly marking any unavailable gates. Never claim structural validation from a cost comparison.

### Choose the search

For whole assemblies, movable mounts, load paths or a request to fix only named points, follow [assembly search](references/assembly-search.md) and use scripts/assembly_search.py. Regenerate the connected geometry and validate independent installed coordinates, clearances and retained contact before ranking. Show the resulting assemblies in 3D.

For competing solvers, beam search, evolutionary design, CPPN-NEAT or zoned material removal studies read [competing searches](references/contest.md). Use scripts/compete.py with a trusted live adapter for a bounded spatial search or replay a complete verified grid for equal-budget benchmarking. Use this route in place of iterate.py for these studies. Preserve the four gates and check the finalists separately.

For every full optimisation use references/lightweight.md and scripts/lightweight.py by default. Build and run the project adapter, including the automatic material-removal loop where geometry and evidence permit. Return lightest, fastest and balanced options or state which objectives remain unresolved. Keep specific models, measurements, file locations, prior results and machine presets in the project directory outside this skill. Never inherit another project’s inputs. For locked shapes constrain the search to permitted settings.
For iterative optimisation or past projects read references/iteration.md. Identify the part's function, non-negotiable interfaces and failure modes first. Use scripts/inventory.py for a library review. Treat previous projects as examples, and only confirmed observations as print outcomes.

For other optimisation requests, use scripts/iterate.py to run a bounded feedback search when the inputs support it. Build a project adapter for editable geometry and vary only reviewed parameters. Run matched controls and include a new region of the design space. For a locked shape use scripts/recipe.py on compatible projects. Keep unmodelled functions unresolved. Never silently turn off required checks to get a winner. Do not launch work for a request limited to advice or a file inventory.

### Find and relieve weak points
For a functional DFM review, cracking, weakness, impact durability or a request to optimise strength, follow references/risers.md. Use ordinary language as a trigger. Look for stress raisers even when the user has not picked a location. Scan the CAD and paired load fields, then use scripts/relieve.py for a bounded repair loop when design changes are in scope. The agent prepares the editable regions, load paths and protected interfaces. Run this branch alongside the cost search. Recheck all service cases after changing a fillet, web, wall, orientation or recipe. Report unresolved hotspots. For inspection only, stop at findings. Do not redesign a locked part or a print-only job.

## 3. Explore alternatives
Preserve native CAD. Use the geometry helper in references/guide.md when applicable. Generate panels of different thicknesses with and without local ribs, including a control at the same thickness. Keep load paths and sealing faces. Consider external gussets, short webs, curvature, fillets and self-supporting shoulders. Check rib roots, weak layer directions, assembly torque, heat and fan vibration. For a duct, keep supports and ribs out of the passage. Compare the air solid and ports to the baseline. For requested airflow checks repeat CFD if they change. Never infer structural adequacy from a mesh or CFD check.

## 4. Simulate functional variants
For every structural assessment read references/print-paths.md and references/simulation.md first. Use the four-gate path solver for supported Bambu comparisons. For the legacy CalculiX workflow run scripts/simulate.py on each matching slice with installed restraints and loads, directional published material data, sensitivity cases and mesh refinement. Check the actual filament against the preset. Search primary sources for missing properties. Default to published evidence without requesting experiments. Report mismatches and keep proxy results comparative. Never silently fall back to generic PLA, a solid-only model or a strength rating. Treat layer opening, shear, creep and weld failure separately.

The bundled generic orthotropic C3D8 solver needs NumPy and SciPy. Use its optional CHOLMOD backend for large grids. It does not require ccx or gmsh. Keep project-specific tests for specialised loads. Do not relax refinement or volume checks when switching backends.

When attributing a gain to reinforcement include an equal-thickness unribbed control. For placement studies hold the rib count and section fixed for matched comparisons. Identify assumed inputs and unresolved strength risks. Enable --airflow when requested or the airflow flag is ticked. Otherwise skip CFD. If a required solver, case or boundary condition is unavailable, report the gap and continue independent checks.

For exposed or transported assemblies read references/knock.md. Use scripts/knock.py to compare direct knocks at reachable lever points and steady inertial moments. Use a separate transient model for bump duration and dynamic amplification.

For twist or stress views read references/stress-view.md. Choose relevant static cases from the real load path. Use scripts/static_twist.py for a separate pure torque on suitable coplanar mounting pads. Use scripts/stress_view.py with the saved raw fields and matching STEP to create a self-contained Three.js viewer and export a PNG. Check force and moment balance and mesh sensitivity. Distinguish assumed torque, projected stress colours and solver peaks. Never infer torsional performance from a sideways load alone.

## 5. Measure actual slices
Run scripts/gates/bambu.py for the native P2S path. See references/four-gates.md for commands, scope, supported inputs and failure handling. Older project.py and sweep.py are limited single-component helpers. Recheck any resulting finalist with the current gates.

Read the report and any slicer logs, including failed trials. Inspect toolpaths around thin features, sealing faces, first-layer contact, inaccessible supports, bridges, hardware and body seams. Review diagnostic rows individually. A successful slice can still omit a rib. Check effective settings. Compare matched controls before varying more than one factor. Refine promising candidates, then stop when gains no longer justify the risk.

## 6. Decide and report
Reject failed constraints. Present time, grams, support minutes if available, and unresolved risks. Show the fastest and preferred acceptable choices and why they differ. Use optional reviewed scoring in references/guide.md only when its ratings are justified. Keep editable CAD and one preferred project with the comparison. Keep check.3mf and raw toolpaths internal. State when strength, fit or heat performance remains untested. Append actual outcomes to project-local history only when supplied or observed and authorised.

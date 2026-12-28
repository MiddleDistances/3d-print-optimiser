# Structural checks and optional airflow

For structural work follow [print-paths.md](print-paths.md) first. Solid fields and legacy examples are geometry diagnostics only. Use matching slice evidence and published material sensitivity before comparing designs.

Use a fresh output path and a trusted single-solid STEP in mm. Use the same installed coordinate system and boundary conditions on each design. Run on an authorised host with Python 3, NumPy, Gmsh and CalculiX ccx. The solver is external. In an ordinary shell, point S to this skill's scripts and PY to the solver Python. Supply --ccx /absolute/path/to/ccx if needed. Never send files to a new host without authorisation.

    "$PY" "$S/simulate.py" part.step loads.json run01 --gcode plate_1.gcode --sizes 5 3.2

The structural check is the default for this command. For print-only requests the existing sweep still works without FEA dependencies. Use explicit flags or the user's equivalent plain-language request. The airflow flag is a command-line option, not a change to Bambu Studio.

## Boundary conditions

Each box is [xmin,ymin,zmin,xmax,ymax,zmax] in mm. Select real contact regions with narrow bounds normal to each face. Check their coordinates, separation, node counts and the generated mesh. All translations are fixed on selected fixed nodes. Each load vector is a separate static case in newtons, split equally across pads and equally among nodes within a pad. This is a force approximation, not a pressure distribution. Use another config for different pad locations. Review reaction balance. Use the printed build axes when evaluating layer separation. Record modulus and Poisson ratio provenance.


Check comparison.json and every solver.log. Gmsh linear-sided quadratic tetrahedra are exported to CalculiX C3D10. Verify volume against CAD, positive elements, sufficient through-wall and joint refinement, convergence under further mesh reduction, and the reaction residual (limit 0.1%). Compare mean pad displacement projected along the applied force, maximum displacement and volume-weighted 99th percentile von Mises stress. Report peak stresses separately as potentially mesh-sensitive. If changes are similar to mesh variation treat differences as unresolved. Do not infer a safe load, fatigue life, resonance, creep resistance or layer strength. An isotropic solid model omits extrusion paths, infill, bolt contact, preload and thermal effects. Use applicable published data and explicitly flag unresolved screw-seat and rib-root risks.

## Airflow switch

Without --airflow no CFD is launched or read. With it, supply --flow-spec and --case. For a fresh run supply --runner explicitly with an executable you reviewed. The runner receives absolute STEP and new case directory paths and must create check and log there. Use the project's geometry-specific mesh and boundary builder. Do not infer a fluid region from the external shell. Without a runner the command checks prior results only. Confirm the flow passage, openings, surface conditions, surrounding restrictions, fan placement and operating point match before reusing results. Flag changed exterior ribs near any external inlet. Run a new case if these affect flow. Never silently use stale data.

    "$PY" "$S/simulate.py" part.step loads.json run02 --gcode plate_1.gcode --sizes 5 3.2 --airflow --flow-spec flow.json --case completed_case
    "$PY" "$S/simulate.py" part.step loads.json run03 --gcode plate_1.gcode --sizes 5 3.2 --airflow --flow-spec flow.json --case new_case --runner ./trusted_case_builder

This adapter supports steady incompressible OpenFOAM with a single inlet, named outlets, kinematic p and volumetric phi. Log sum(patch) of phi and areaAverage(patch) of p for every patch, including the final iteration. It checks checkMesh, completion, signs, mass error and final five pressure samples. Review residuals, mesh and patch areas independently. Report area-average inlet static pressure minus flux-weighted outlet patch pressures, split and imposed CFM. Inspect pressure maps and fan curves separately. CFD and FEA are separate here. Mapping local pressure onto structural faces requires explicit traction transfer with units, normals and force balance. Never apply the duct pressure drop uniformly as a wall load.


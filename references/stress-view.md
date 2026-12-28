# Static torque and Three.js field views

For structural work follow [print-paths.md](print-paths.md) first. Solid fields and legacy examples are geometry diagnostics only. Use matching slice evidence and published material sensitivity before comparing designs.

Use this workflow for requests for stress maps, deflection, torque and torsion. The usual structural solver runs independent static forces. A side force can bend or twist a part as a consequence of its lever arm. A pure torque needs its own balanced load case. These checks exclude dynamic response, vibration, impact, fatigue, buckling, thermal creep and large strains. Identify missing tests explicitly. Never infer a safety factor from a colour map.

## Choose tests for the part

Check dimensions, clearance at assembly, holes, interfaces, contact and printable features first. Establish the actual restraint surfaces, material and build axes. Choose test directions and magnitudes from the use case. Consider separate normal, transverse, local flexure and torsional cases. Include combined loads when they occur together and are relevant. Separate maxima from different load cases cannot be added as a stress field. Airflow remains separately enabled. See simulation.md for structural setup and CFD checks.

## Run an optional twist case

Use completed optimiser mesh folders for one set of coplanar pads on a flange. Each input must have source.json, config.json and mesh.npz from solid.py. Confirm the selected patches, fixed locations, material and installed orientation. The normal direction is in installed coordinates, signed torque is in N·m. The script reuses the existing C3D10 mesh and writes a new, independent CalculiX deck and run directory. Use a solver host with Python, NumPy and ccx. Preserve prior inputs, run in a fresh directory and use the real paths.

    "$PY" "$S/static_twist.py" mounts/grid0 twist0 --axis 0 1 0 --torque-nm 0.10 --ccx "$CCX"
    "$PY" "$S/static_twist.py" mounts/grid1 twist1 --axis 0 1 0 --torque-nm 0.10 --ccx "$CCX"

The axis and magnitude above illustrate an example only. For pad centroids relative to their mean, use F_i = (M × r_i) / sum(|r_j|²) with torque expressed in N·mm. The forces are split equally among nodes in each respective pad. The script checks that net applied force is zero and the requested moment is recovered. It rejects noncoplanar pad centres, an axis misaligned with the plane normal and zero torque. Use a more appropriate fixture model for nonplanar contacts, bearings or bolt preload.

Run the postprocessor below before relying on any result. Its residual checks use vector sums of the applied and reaction forces and moments. Force error is normalised by the sum of pad-force magnitudes. Moment error uses applied torque magnitude for twist and a force-times-support-distance scale for force cases. Both must be within 0.1%. The effective rotation is sum(F_i · u_i) / M in radians, with mean pad displacements, then converted to degrees. It is a small-angle equivalent rotation under the applied loading, not a measured rigid-body rotation. Check mesh sensitivity and the load path separately.

## Create an offline viewer and a simple PNG

The viewer needs the matching STEP and raw mesh.npz, config.json, source.json, solver.log and part.dat in each result folder. Retain these files on the authorised compute host when asking for fields. Scalar summary tables alone cannot reconstruct the colour map. Run on that host or use verified local copies. The exporter uses Python 3.10+, NumPy, static_twist.py and the adjacent assets/stress.html. The template includes Three.js r180 and OrbitControls with their MIT licence. It needs no online scripts or printer connection.

    "$PY" "$S/stress_view.py" mounts/grid1 panel/grid1 twist1 --coarse mounts/grid0 panel/grid0 twist0 --step part.step --title "Mount study" --out study01

For a single force study supply just mounts/grid1 and --coarse mounts/grid0. Use distinct load names. Omitting --coarse explicitly leaves mesh sensitivity unresolved. Never combine different STEP files, material properties, constraints or nominal mesh sizes in the same view. Compare the STEP hash, mesh volumes, solver versions and numerical results with the source study. If the raw results are absent, re-solve on an authorised host or explicitly withhold a field view.

Open study01/stress.html in a WebGL 2 browser. Rotate, select the case, move the pointer over the surface and toggle displacement. Amplified deformation is labelled. Save PNG draws one undeformed stress plot per case at the current view direction. Select a common scale when comparing stress magnitude across cases. Include the HTML, image, metrics.csv and limitations for a user asking for stress results. Keep source geometry and private project paths out of public shares.

The colour map is a visual interpolation. The exporter finds exterior faces and uses quadratic edge nodes for displacement. For stress it averages the four integration-point von Mises values per tetrahedron, then takes a volume-weighted average over adjacent elements at each node. It shows unsmoothed maxima and volume-weighted 99th percentiles separately. The stress scale saturates at the selected 99th percentile and implies no strength limit. Local peaks around fixed boundaries may change substantially with mesh. See the [CalculiX C3D10 element description](https://www.feacluster.com/CalculiX/ccx_2.18/doc/ccx/node34.html) for the element formulation.

The standard controller does not require torque on every print. When a design brief requires torsional performance, run both meshes on each candidate, including the reference. Read metrics.json with the project adapter. Map absolute twist and relevant stresses to explicit struct_ limits, check for missing or stale evidence and reject failed balance or mesh checks. Regenerate the views from that candidate’s own fields. A reference-only twist result cannot rank other designs.

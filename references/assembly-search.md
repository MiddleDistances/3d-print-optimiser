# Searching a complete assembly

Use this workflow when a user frees part shapes or asks to fix only selected locations. Establish the job, world frame, units and named coordinates. Never freeze a whole deck or housing just to preserve a point. Distinguish prescribed positions from functional constraints and the limited range your generator can reach. Record any common hole patterns, interfaces or hardware assumptions.

1. Write a project adapter importing scripts/assembly_search.py. Define ordered families with the control first. Each option can regenerate several coupled parts together. Generate real installed solids, including changes to seat exteriors, section shapes, connections, joint locations, hardware poses and routing. Recompute dependent geometry. Arbitrary shapes need a project CAD generator. A catalogue cannot explore outside its options.
2. Call compile_study(output_directory, families, targets, tolerance_mm, plan, evaluate). For example families can be dict(frame=['stock','arch','fork'], drive=['stock','raised']). targets maps unique names to XYZ triples in mm. Use the compete.py plan schema without points. Supply one site per non-control option in family order. The compiler encodes mutually exclusive choices as one-hot edits with zero for stock. Spatial proposals, especially density methods, are heuristic with categorical sites. Document the mapping and physics proxy.
3. evaluate(candidate) receives id, choice (family to zero-based index), parts (family to option name) and vector. Return a four-tuple of measured installed coordinates keyed by target name, named boolean tests including clearance and seating, ordinary compete metrics including measured CPU seconds, and a map of artifact names to SHA-256 strings. Compute centres from the installed seats independently. Never copy the target list as measurements. Use a fresh output directory and verify input hashes against the measurements before replay.
4. Check real contact lands as well as collisions. Removing a screw boss can improve clearance while destroying a joint. Test bores, axis alignment, shoulders, insertion, access, swept motion, belt adjustment and tolerance extremes when applicable. Include each tested condition as a separate boolean. Mark omitted tests pending and withhold release. Keep failed candidates in the budget.
5. Hold printer defaults, profile, orientation policy, load cases and scoring constant. Account for all changed prints and multiplicities. Use the native slicer and charge each replay query a cold evaluation even on cache hits. Run the command below with `S` set to this skill's `scripts` directory. Report both the common CPU prefix and fixed-call result. Compare against the complete feasible grid where available. Watch for ties.
6. Show installed CAD for the control and each selection, including moving hardware, markers and rejected alternatives. Distinguish solver selections from the designs the generator supplied. Recheck finalists with refined analysis and the full four gates, including complete-plate slicing and GUI parity, before promotion.

```sh
python3 -B "$S/compete.py" study/plan.json results --replay study/data.json --budget 12 --seeds 30
```

Use a budget no larger than the product of the option counts. The compiler writes assemblies.json for the ID mapping and hashes it into data.json. It checks supplied evidence fields and coordinates. The project adapter owns CAD, interference, physics and manufacturing measurements.

## Moving joints together

If shared holes or contact patches would silently constrain a search, pass coupled=[dict(frame='spar', drive='offset')] to compile_study for the two-family example. Supply every family in each matched set. These complete alternatives append one site each after the ordinary sites. For each family, their choice indexes start immediately after its base options. The adapter can regenerate both sides of a joint from the same parameters. A matched set stays together during proposal and scoring. Never mix the resulting parts with incompatible base options.

Test installation with a swept hardware solid from an accessible starting position. A seated bearing alone can miss an intervening rib. Check each solid of a multi-solid purchased assembly separately with bounding-box rejection. Preserve the rejected geometry and its reason before re-cutting. Hash and evaluate the new geometry again.

## Reusable assembly check helpers

Use `scripts/assembly_checks.py` (also re-exported from `scripts/assembly_search.py`) instead of rewriting CAD clash and sweep loops per project:

- `check_clearances(parts, pairs=None, vol_tol_mm3=0.001, min_gap_mm=0.0)`: multi-solid AABB-rejected static overlap and optional minimum-gap check.
- `check_insertion_sweeps(obstacles, sweeps, vol_tol_mm3=0.001)`: checks swept hardware/bearing solids (`{name, start_xyz, end_xyz, diameter_mm}` or prebuilt `shape`) from accessible entry to seated pose.
- `check_tool_access(obstacles, access_specs, vol_tol_mm3=0.001)`: sweeps screwdriver/hex-key shafts and head clearances outward along fastener axes.
- `check_seating_contacts(part_shape, contact_probes, min_overlap_mm3=0.01)`: confirms bearing shoulders, screw bosses, and mating lands retain real material.
- `pack_interface_tests(clearance_report, seating_report, insertion_report=None, tool_access_report=None)`: builds the boolean `interface_tests` dict expected by `compile_study`.

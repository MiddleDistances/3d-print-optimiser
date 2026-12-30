# Extrusion-path material cards and legacy CalculiX path FEA

For supported Bambu P2S PLA Basic structural comparisons, the **primary default** is the bundled SciPy/CHOLMOD four-gate orthotropic C3D8 solver (`scripts/gates/pipeline.py` + `scripts/gates/beads.py`, which supports linear moves and planar I/J arcs via `scripts/gates/arcs.py` and needs no CalculiX or Gmsh — see [four-gates.md](four-gates.md)). Use the material-card rules below for both solvers; use the `Run and inspect` section below only for the optional legacy CalculiX `ccx` path-FEA workflow (`scripts/print_paths.py`, `scripts/path_fea.py`, `scripts/simulate.py`).

Start from the matching final single-part slice for every baseline and candidate. Re-slice a copy if needed, preserving the job's recipe, modifiers, seam, orientation and placement. Record any difference from the print job. Never edit the source job or contact the printer for a simulation. A print-only time or cost comparison needs no solver.

## Select data first

1. Check available spool records and the filament preset. Treat the preset alone as provisional. A known conflicting spool invalidates that card. Identify the actual material family, product, additives and conditioning where available.
2. Use published evidence by default. Search for an exact manufacturer's printed-specimen data sheet and peer-reviewed directional testing for missing inputs. Read the tables and methods. Prefer the closest grade, direction, layer height, nozzle, flow, speed, cooling, temperature, infill and conditioning. Record URLs, units, test method, variability and all mismatches. Do not ask for new coupons or experiments. Never use bulk injection moulding data or a universal PLA modulus as printed properties.
3. Use pla-basic.json only for Bambu PLA Basic. Its primary XY and Z elastic moduli come from the linked Bambu TDS. The sensitivity runs shift these moduli by the reported spreads. Both in-plane axes use XY. The Poisson and shear estimates come from a separate PLA study, Table 4. These runs do not bound all uncertainty. Check process_differences plus unrecorded conditions, especially annealing and service temperature. This is a mixed-source proxy even if the grade matches.
4. For other grades build a project-local card following that file, citing the source for each group of constants. Match grade to the filament preset before the printer suffix and polymer exactly. Include coupon_conditions keyed to G-code metadata and two or more distinct cases including nominal. In order, supply E1 E2 E3 nu12 nu13 nu23 G12 G13 G23, MPa and dimensionless ratios, along the bead, across it and through layers. Use dense printed properties with this fill model. Applying sparse coupon stiffness again would double count voids. Check credible ranges for borrowed inputs. Missing defensible data means stop that structural claim and continue independent fit, slice and geometry work. Never rename another grade to pass the check.

## Run and inspect (optional legacy CalculiX path)

This legacy path uses Python with NumPy and SciPy plus CalculiX `ccx` (for the default four-gate path without `ccx`, run `scripts/gates/pipeline.py` per [four-gates.md](four-gates.md)). S points to scripts. Work in a fresh output directory.

    "$PY" "$S/print_paths.py" plate_1.gcode audit
    "$PY" "$S/simulate.py" part.step loads.json run01 --gcode plate_1.gcode --ccx /path/to/ccx

The first command is optional. The second includes extraction. The default slice is run01's sibling slice/plate_1.gcode. Override with --material-card FILE or set FEA_MATERIAL_CARD for functional.solve_local. Review placement against CAD, the slicer's transforms and identifiable landmarks. The hash binds the input bytes, it cannot establish geometric correspondence. Add this block to the installed-frame fixed, pads and loads_N in simulation.md. Replace illustrative values and use the digest in paths.json.

    "print_model": {
      "gcode_sha256": "<digest>",
      "origin": [0,0,0],
      "rotation": [[1,0,0],[0,1,0],[0,0,1]],
      "pitches_mm": [2,1.5]
    }

Installed point = rotation times (build point minus origin), in mm. Verify the transformed build normal, lever arms, reaction locations and pad centres on every grid. Set fixed and pads within print_model if voxel nodes need wider selection boxes than CAD faces. Inspect grid.npz for unintended interior clamps. For unequal pad forces the standalone print solver also accepts pad_cases mapping each case to one XYZ force per pad and an empty loads_N. Verify the resulting moment at each refinement.

In this legacy `print_paths.py` reader, only tagged planar, single-material, unsupported Bambu Studio G90/M83 paths with linear extrusion are supported (the default four-gate reader in `scripts/gates/beads.py` also handles planar I/J arcs via `scripts/gates/arcs.py`). Exclude skirt and brim. Check the filament reconciliation including any 30 mm startup allowance. Reject multi-object plates, unsupported features and unresolved contacts. paths.npz stores segment endpoints, top Z, thickness, filament length, layer and feature. Check thin walls, seams and bridges at the critical location.

## Interpret the outputs

Inspect comparison.json, print/report.json and each solver log. The C3D8 model samples filament volume along and across each path at layer mid-height. It bins the dominant in-plane axis in 15 degree increments, rounds fill to 5% and scales elastic moduli linearly with fill. This smears subcell gaps, intersections and alternating raster directions. Thin paths can disappear or fuse. It assumes perfect bonding. The grid is a screening approximation. It does not resolve bead interfaces or predict fracture.

Compare all cases on at least two grids. Inspect *_fields_*.npz in grid element order for displacement and integration-point von Mises, opening and shear stress. Check reactions, mapped volume, local peaks and fill-weighted P99 separately. Refine if volume error exceeds 5%, displacement or P99 changes exceed 10%, or the candidate gain is comparable to mesh variation. These are review triggers, never accuracy guarantees. Reject rankings that reverse across cases, move to a different failure site or depend on unsupported properties. For delamination flag tensile opening and shear as risks. Quantitative failure needs applicable published interface laws and an independently validated interface model. Long-term hanging loads also need relevant creep data. Leave unsupported capacity, safety factor and lifetime unresolved.

Adding --sizes 5 3.2 requests independent Gmsh solid diagnostics with explicit E_MPa and nu. Only --solid-only --sizes 5 3.2 bypasses the path analysis for geometry debugging. Never substitute those fields for print results. For functional.solve_local include print_model in each config, leaving the digest absent only for a freshly generated trial slice bound by that adapter. Supply the installed transform for each candidate. The solid viewer, pure twist and automated hotspot search still use the diagnostic fields. Check their hypotheses against path results. structure_ok describes numerical checks only. Report provisional comparisons as such, with no strength approval.

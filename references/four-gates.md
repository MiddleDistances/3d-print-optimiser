# Four-gate comparison

Work in a new local project directory. Set G to the absolute scripts/gates directory beside this skill and PY to an interpreter with NumPy and SciPy. Use Python 3.11+ and trusted editable inputs. The CLI, defaults reader and archive checks need only the standard library and installed Bambu Studio. Check for project-specific guidance and installed capabilities. No MotionKit checkout is needed.

## Import the control

Run a quick preflight on a new machine first, then inspect an existing one-plate project or create a fresh control from an oriented STL:

    python3 -B "$G/defaults.py" --doctor
    python3 -B "$G/defaults.py" --project control.3mf --history print-history.jsonl
    python3 -B "$G/defaults.py"
    python3 -B "$G/defaults.py" --stl oriented.stl --out control.3mf

The reader selects the last saved Studio machine, process, nozzle flow, filament and surface. It resolves inherited presets and included machine templates locally. It compares key fields against Studio's actual exported configuration. This is separate from unsaved GUI edits, hardware, loaded spool, dynamic calibration and speed mode. Use BAMBU_CONFIG_HOME for a nonstandard Studio configuration directory and BAMBU_STUDIO for the native executable. Never log the configuration or account records. A missing, ambiguous or unsupported selection requires a matching Studio project. On macOS a sandboxed graphical export can abort. Use the permitted native execution environment or a saved project. Do not switch slicers.

For bare STLs, the new-model importer (`defaults.py --stl --out`) builds a single-filament control using a standard 0.4 mm P2S nozzle, Bambu PLA Basic and Textured PEI. Multi-filament/multicolour P2S PLA Basic plates (where all filament slots use Bambu PLA Basic) and other verified bed choices are supported through existing editable `.3mf` projects (`defaults.py --project` and `bambu.py`). Preserve first-layer settings, support gaps, nozzle and bed temperatures, cooling, filament flow, volumetric cap, movement limits, per-object colour/extruder assignments and project overrides. Inspect the resulting header and object metadata. A preset label can differ from the effective layer height. Never assume new projects require supports off just because that is the saved default.

## Gate 0. Geometry and interfaces

Verify validity, manifoldness, units, print orientation (including `orient.py` near-bed `standoff_warning` checks for micro-protrusions `0.15–1.0 mm` lifting a large flat face off `Z=0`), printed fit allowances (`scripts/fit.py`), and protected features before slicing. For changing CAD, check mating surfaces, holes, wall continuity, fastener lands, moving envelopes, assembly insertion sweeps and tool access (`scripts/assembly_checks.py`). Use `pipeline.gate0_assembly_clearance` with a build123d candidate in installed coordinates, labelled STEP assembly and unique replacement suffix for a flat assembly hierarchy. Its default 0.001 mm³ intersection tolerance is a numerical screen. Review physical gaps and swept volumes separately. For a standalone part explicitly record which assembly checks are inapplicable. The CLI checks archive geometry only. Use a project adapter for multi-body, painted, shared, rotated or modifier meshes.

## Gate 1. Isolated screening

Example with a unique object name from the control. Use numeric object IDs for repeated names. Always use new output filenames. Examples below assume an object named oriented.stl.

    python3 -B "$G/bambu.py" control.3mf --cache cache --gcode-stats --printability --check-reliable
    python3 -B "$G/bambu.py" control.3mf --cache cache --gcode-stats --printability --printability-preview defects.html
    python3 -B "$G/printability.py" plate_1.gcode --preview defects.html
    python3 -B "$G/bambu.py" control.3mf --cache cache --object oriented.stl:wall_loops=4 --export-patched trial.3mf
    python3 -B "$G/bambu.py" trial.3mf --cache cache --only oriented.stl --gcode-stats --printability --history print-history.jsonl
    python3 -B "$G/reliable.py" audit control.3mf
    python3 -B "$G/reliable.py" patch control.3mf reliable.3mf --precision

Read JSON, check ok, warnings, project and G-code hashes, feature time, supports, prime-tower seconds, per-filament grams, extrusion mass, travel, feed ceilings, `reliability_audit` (from `--check-reliable` / `--check-precision`), and `printability` flags (every flag carries a 3D `location_xyz` coordinate where local, plus `thermal`, `stability`, and `fan` telemetry). Pass `--preview defects.html` to `printability.py` (or `--printability-preview defects.html` to `bambu.py` on a single project) to export a self-contained, zero-CDN HTML5 3D defect viewer with orbit/zoom, a layer slider, role-coloured toolpaths, and clickable 3D defect pins. `reliable.py` audits or patches editable P2S 0.4 PLA Basic `.3mf` copies to derated reliable (`0.24 mm`, `14 mm³/s`, `120 mm/s`, `gyroid`, `≥5` top shells) or precision (`0.16 mm`, `10 mm³/s`, `60 mm/s`, `25–30 mm/s` L1, `zig-zag`) limits while preserving `different_settings_to_system` override slots. `pipeline.py` runs `printability.analyze_gcode` automatically during Gate 1. Use --set only for intentional whole-project changes, --object for local process options and --swap target=path.stl only for upright simple independent components. Confirm position and bed seating after swaps. Keep original CAD, generated meshes and hashes in the project. The cache keys include archive, engine, code and skipped IDs. --jobs 4 is the default for independent plates. Use fresh repeats for close results. Never print an isolated screening slice.

### Gate 1 error-code remediation

| Code | Trigger (`printability.py` / `orient.py`) | Concrete remediation |
|---|---|---|
| `standoff_warning` | Flat underside face (`≥2×` contact or `≥200 mm²`) sits `0.15–1.0 mm` above `Z=0` (`orient.py`) | Flush/recess the micro-protrusion or re-orient flat before creating `control.3mf`. |
| `unsupported_roof_or_wall` | Long unbacked ceiling/wall overhang (e.g., lightning infill roof) | Increase infill density, switch to `gyroid`/vaulted geometry, or add targeted supports. |
| `long_bridge` | Bridge span exceeds safe sag limit | Split span with a short web, shorten bridge orientation, or add support. |
| `unanchored_bridge` | Bridge endpoint terminates in open air | Extend bridge anchor land onto prior-layer walls or redesign the ceiling closure. |
| `bridge_low_fan` | Bridge length `≥5 mm` with average part fan `<60%` | Raise bridge fan speed (`≥80–100%`) so spans freeze before sagging. |
| `single_perimeter_layers` | Layer(s) drop to outer wall with zero inner wall | Check `fit.py wall-gauges`; test `wall_generator=arachne` first or size rigid ribs to `≥2` packed lines. |
| `missing_cad_feature_or_size_loss` | Sliced bounds drop thin CAD features vs. `--cad-size` | Compare `wall_generator=arachne` on the same plate or widen non-flexure ribs to a packed multiple. |
| `trapped_supports` | Enclosed support structure capped top and bottom | Re-orient, vault/chamfer the cavity to self-support, or open an extraction channel. |
| `first_transition_undercut` | Layer 1→2 outer-wall bead overlap `<0.05 mm` over `≥3 mm` | Reduce elephant-foot compensation (e.g., `0.05 mm`), soften the bottom chamfer, or use finer local L2 height (`0.12 mm`). |
| `narrow_first_layer_contact` | Tiny 1–2 line contact islands (`adhesion.first_layer_islands`) | Test `wall_generator=arachne`, add an outer brim/mouse-ears, or widen rigid (non-flexure) contact feet. |
| `compare_arachne` | Classic generator lost inner walls or thin features | Run a matched single-variable `wall_generator=arachne` trial on the same plate; never auto-widen flexures (`t³`). |
| `crossing_infill_high_speed` | `grid`/`triangles`/`cubic`/`tri-hexagon`/`stars` at `>150 mm/s` or `>16 mm³/s` | Switch to non-crossing `gyroid` or derate with `reliable.py patch` (`≤120 mm/s`, `≤14 mm³/s`). |
| `thermal_layer_too_fast` | Non-terminal layer time `<6.0 s` (heat slump on tips/towers) | Raise minimum layer time, slow upper-tower speed, or print two copies/a cooling tower together. |
| `cold_weld_risk` | Layer time `>55.0 s` while average part fan `≥80%` | Lower part cooling fan on large slow layers to preserve interlayer weld strength. |
| `slow_layer_overcooling` | `≥5` slow precision layers (`<35 mm/s`) at `≥95%` part fan | Reduce fan percentage on slow precision layers so beads bond instead of freezing brittle. |
| `stability_tip_risk` | 3D extrusion COM sits outside (`<-1 mm`, fail) or near (`<2 mm`, warn) Layer-0 convex hull | Re-orient for a wider base, add a brim/support buttress, or split tall overhanging geometry. |
| `aligned_vertical_seam` | Stacked outer-wall Z-seam column along one vertical line | Switch seam placement (`aligned` → `random`/`nearest`/painted non-critical edge) away from tension zones. |

## Gate 2. Matched structural verification

Use the same physically justified installed supports and loads across variants. Prepare a local loads.json. The following only illustrates the format for a hypothetical beam centred on bed XY 128,128 with its underside at Z0. Replace every coordinate and force. Do not guess service loads.

    {"origin":[128,128,0],"fixed":[[-40,-18,-1,-30,18,10]],"pads":[[30,-18,-1,40,18,10]],"loads_N":{"bend":[0,0,-1]}}

Coordinates are bed coordinates minus origin in mm. Boxes use xmin,ymin,zmin,xmax,ymax,zmax. Restraints fix all translations. Each loads_N vector is total force in N shared equally between pads. For a torque use pad_cases with one vector per pad, opposite forces and verified moment arms. Optional snap_z selects a single nearest node plane for all contact boxes spanning that Z. Transform all boxes and forces to print axes for rotated installations. Check mapped nodes, force balance, moments and mesh sensitivity. Do not use mismatched bed poses. A plate with mixed objects must isolate exactly one instance.

    "$PY" -B "$G/pipeline.py" control.3mf trial.3mf --target oriented.stl --loads loads.json --pitch 2.5 1.6667 --out run01

Choose pitches based on feature thickness. For small parts go finer. Use separate processes for concurrent solves. For large grids compile the bundled fast.c against local SuiteSparse and set PRINT_CHOLMOD to the trusted absolute library path. Example on Apple Silicon with Homebrew SuiteSparse

    cc -O3 -dynamiclib -I/opt/homebrew/include "$G/fast.c" -L/opt/homebrew/lib -lcholmod -o "$PWD/fast.dylib"
    export PRINT_CHOLMOD="$PWD/fast.dylib"

Without that variable the solver uses SciPy sparse LU. Check available memory before large runs. Read report.json even on failure. Require absolute mapped volume error ≤5% at both pitches, residual below 1e-5 and no reversal of the displacement ranking between coarse nominal, fine nominal and fine lower moduli. Check stress rankings, per-case `bead_alignment` (`aligned_pct` along continuous beads vs. `cross_bead_pct` and `z_opening_pct` across the top 10% von Mises voxels; investigate orientation or infill angle whenever `weak_alignment` is true), and application limits separately. Ties and large pitch sensitivity remain inconclusive. Compare opening, shear and von Mises percentiles and peaks. Inspect the material card and its conditioning mismatches. This is a comparative elastic model, with no weld strength, fatigue or creep prediction.

## Gate 3. Complete plate and handoff

With --repeats 1 an existing cache entry can be reused and no timing spread is measured. The paired command by default repeats the full-plate slice three times and checks archive, identity, mixed-scale plate risk (`mixed_scale_plate` when a `<250 mm²` part shares a plate with a `≥10×` larger part), and support metadata. For manufacturing only call pipeline.gate3(Path(project), Path(cache)) from the gates directory, or run bambu.py with --repeats 3 --gcode-stats and archive.audit_archive. Use the same SHA-256 for the accepted file and the delivered copy. A GUI parity risk means Studio may discard support overrides. Create a fresh copy via --export-patched, then recheck that copy from Gate 0. Do not replace the control. Show support time, total time, mass and spread. Investigate warnings, including the known T65535 end diagnostic.

The automatic flag checks support metadata only. Open the exact exported file as a project in Studio, verify nozzle, plate, material, local settings, supports and preview totals within rounding and observed repeat variation before claiming GUI parity. If the GUI is unavailable mark it pending. Keep diagnostics out of the delivery folder. Numerical completion alone never approves a print. Record physical observations only when supplied or observed.

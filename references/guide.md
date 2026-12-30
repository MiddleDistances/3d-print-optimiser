# Implementation notes

## Parametric generation
Add the scripts directory to sys.path and import geometry. Use CadQuery Shape objects in mm, aligned in installed coordinates. Supply your project builder, oriented rigid transform, and protection masks. Include positive-volume regions surrounding the full mating faces and holes. Clearance solids represent forbidden material, for example the original air volume and driver sweep. Boolean checks cover only the masks supplied.

    geometry.generate("variants", baseline, build,
        {"wall":printable_gauges,"bands":[0,1,2]},
        {"mount":mount_zone,"interface":seat_zone,"inner skin":inner_skin_zone},
        {"passage":air,"service":tool_sweep}, orient=to_bed)

The builder must return one solid for each combination. to_bed returns a rigidly rotated and translated solid with the lowest point at Z zero. Read geometry.jsonl and use only geometry checked rows. compare(base, part, zones, clearances) is also usable separately. Confirm booleans with section views and measurements. A thin protected inner skin plus the excluded air solid helps catch both enlargement and obstruction. Compare flange thicknesses independently. Use an actual load calculation, mechanical simulation or coupon for strength claims. See simulation.md for the CalculiX and optional OpenFOAM workflow.


## Native slicer policy
Use native Bambu Studio through `scripts/gates/bambu.py` and the four-gate runner in `references/four-gates.md` for all production slicing and comparisons. Do not switch to OrcaSlicer MCP or another slicer engine to benchmark or deliver a Bambu project. Older helpers (`scripts/project.py`, `scripts/sweep.py`, and the legacy CalculiX `scripts/simulate.py` path) remain only for backwards compatibility with single-component or legacy workflows; recheck any finalist through the four-gate runner.
 
## Selection and records
Optional rank.py takes a results directory and rapid, functional or engineering. Put a review.json there keyed by trial ID. Each entry needs approved boolean, sha256 copied from that row, nonempty basis, structure and finish ratings from 0 to 1. Review all constraints and diagnostics before approval for comparison. This is separate from physical release. No guessed ratings. Use a Pareto comparison instead when evidence is missing. Weights for fastest divided by time, lightest divided by mass, structure and finish respectively are 60/25/10/5, 40/20/30/10, 25/15/40/20 percent. Ratings are human judgement.

For known outcomes append one JSON object per line to the project's print-history.jsonl (or use `scripts/history.py append`). Include project hash, printer, nozzle, filament, plate, version, orientation, settings, predicted and actual minutes and grams, fit, failures, noise, temperature, changes, evidence and date. Keep unknowns null. Compare historical errors by machine and material using `scripts/history.py summary` or pass `--history` to `defaults.py`, `bambu.py`, and `fit.py`. Avoid recording credentials or network details.

## Upstream guidance
Original local implementation informed by the public references below (historical design inspiration only; no third-party slicer or plugin is bundled or invoked).
- https://github.com/OrcaSlicer/orcaslicer-mcp-skills
- https://github.com/kayaman/skills/tree/main/3d-printing
- https://github.com/TrillyD13/3d-printing-skill

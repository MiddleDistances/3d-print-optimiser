# 3D Print Optimiser | Press release and FAQ

**Public release** · [Live showcase & HD videos](https://middledistances.github.io/3d-print-optimiser/) · [Try it in Codex](README.md#try-it-in-codex) · [What runs under the hood](#what-runs-under-the-hood) · [Meet the nine search methods](#how-do-the-nine-search-methods-compete)

## The fastest print is easy to pick. Does the bearing still go in?

**3D Print Optimiser lets makers ask Codex to redesign a part, slice the alternatives in Bambu Studio and show why a design won or failed.**

On a small RC car, two new bearing supports looked fine with the bearings in place. Then the design team tried sliding a virtual bearing into its seat. A rib blocked the way.

The team trimmed the ribs, checked the insertion paths again and put the revised parts back through the comparison. That's the job 3D Print Optimiser brings into Codex. Tell it what the part must do, what can move and what you want to save. It can compare changes to the printer settings, the shape of a part or several parts that have to fit together.

In the Mako 611 study, nine search methods chose among 48 rolling chassis designs. A design with forked bearing cradles saved **49.6 g and ~68 minutes** across two plates in Bambu Studio (rounded to whole minutes in the table below). Under the same simulated jam load it bent **84% more** than the original. The team picked a ladder frame that saved **9.15 g and 11.4 minutes** and passed the study's displacement limits.

Those are slicer estimates and model predictions. The owner decides whether to print. The skill never sends a job to the printer.

## What do I actually ask it?

Attach a trusted editable 3MF or an oriented STL for a print comparison. Include editable CAD and the mating parts for a redesign. Start with the job in ordinary language.

```text
$3d-print-optimiser

This bracket cracks beside the lower screw. Keep the bolt pattern and
the space my screwdriver needs. The load and mounting faces are marked
in the drawing. Use my saved Bambu settings. Try a fillet, a rib and a
thicker wall. Show me the quickest option that meets the load limit,
what it costs in grams and where the next weak point might be.
```

| Level | If your question is… | Copy-paste prompt starter | Tool invoked | What to look for in the answer |
|---|---|---|---|---|
| **Simple** | Is my machine ready to run this? | `Check my local Bambu Studio, Python, and solver setup without reading credentials.` | `defaults.py --doctor` | Missing executables/packages and ready capabilities. |
| **Simple** | Which face should sit on the build plate? | `Inspect bracket.stl, check manifoldness, and rank print orientations for lowest overhangs and no layer-line tension along Z. Export the best oriented STL.` | `orient.py` | Manifold check, bed contact, overhang area, Z-tension risk and Z=0 STL. |
| **Simple** | Will this 3MF fail mid-print? | `Slice plate.3mf as-is, audit G-code for roofs, bridges, thermal times, COM stability, fan cooling, thin walls, trapped supports, seams, or narrow contact, and export an offline 3D defects.html viewer.` | `bambu.py --cache .slice-cache --gcode-stats --printability --printability-preview defects.html` | Concrete layer/span/thermal/COM flags with 3D `location_xyz`, offline HTML5 viewer, and [error-code fixes](references/four-gates.md#gate-1-error-code-remediation). |
| **Simple** | Will my bearings, screws or inserts actually fit? | `Check 22.0 mm 608 bores and faceted 16-segment M3 holes for PLA printed allowances on a 0.4 mm nozzle, and generate a 5-step fit coupon STL.` | `fit.py` *(supports `--segments N` Nophead polyholes)* | Nominal vs. printed dimensions, polyhole correction, nominal-trap flags and watertight coupon STL. |
| **Simple** | How thick should thin walls, ribs, or clips be for my nozzle? | `Compute the exact rounded-bead wall multiples for my plate.3mf (1–6 lines, body and layer 1), flag 1–2 line contact islands, and compare Classic vs. Arachne without widening flexures.` | `fit.py wall-gauges` / `bambu.py --printability` | Packed body & layer-1 widths, narrow bed-contact islands, and Classic vs. Arachne delta. |
| **Simple** | Is my plate too aggressive or mixing tiny keys with big parts? | `Audit plate.3mf for high-speed crossing infill, flow/speed reliability limits, and mixed-scale parts, and export a derated reliable or --precision copy.` | `reliable.py` / `bambu.py --check-reliable` | Speed/flow/infill violations, mixed-scale warning, and non-destructive derated `.3mf`. |
| **Simple** | Can I finish before morning without changing CAD? | `Keep the shape fixed. Try wall loops, infill, and allowed speed changes on my saved Bambu preset.` | `bambu.py --set/--object` *(run `defaults.py --stl` first for a bare STL)* | Complete plate time, grams, supports, flow limits and which limits mattered. |
| **Intermediate** | Why did this tab snap? | `Find the weak point beside this screw under load and compare a fillet, gusset, and thicker wall.` | `relieve.py` *(editable CAD + legacy `ccx`/`gmsh`)* | Stress hotspot, repair trade-off, and whether stress shifted elsewhere. |
| **Intermediate** | Can we cut weight or stiffen this panel? | `Compare windows, scallops, and taller ribs against stock through all four gates under this load.` | `lightweight.py` / `pipeline.py` *(editable CAD + project adapter)* | Extra perimeter time, surviving walls, dual-grid FEA deflection and layer-opening stress. |
| **Intermediate** | Will it survive knocks, transit shock, or twist? | `Check a 10 N side knock at the lever tip and 0.5 N·m pure torque across the mounting pads, and render a 3D stress map.` | `knock.py`; `static_twist.py` / `stress_view.py` *(legacy `ccx`+`gmsh`)* | Peak moments, twist displacement, force balance, and interactive Three.js view. |
| **Intermediate** | What does multicolour printing cost here? | `Compare recipes on my multicolour PLA Basic plate while preserving colour assignments.` | `bambu.py` *(existing `.3mf`)* | Per-filament grams, filament changes, and prime-tower time. |
| **Intermediate** | How do I teach it my printer's actual errors? | `Log this completed print (predicted vs. actual time/grams and winning +0.18 mm bearing fit) into print-history.jsonl and summarize my bias.` | `history.py` | Median time/mass error ratios and observed fit overrides for future runs. |
| **Advanced** | Can the bearings and screwdriver physically get in? | `Check this assembly for static clashes, swept 608 insertion paths, M3 hex-driver clearance, and retained bearing shoulders.` | `assembly_checks.py` | Per-sweep clash volumes, blocked ribs/flanges, and retained contact lands. |
| **Advanced** | Can the mounts and joints move too? | `Fix only these named bearing centres. Move both sides of each joint together, verify insertion, and let all 9 search solvers compete.` | `assembly_search.py` / `compete.py --replay` | Installed views, datum errors, solver win rates and common-CPU comparison. |
| **Advanced** | Can this duct be lighter without losing flow? | `Compare pressure drop and outlet balance across our prepared OpenFOAM cases while keeping the ports clear.` | `simulate.py --airflow` *(calls `airflow.py`)* | Matched flow cases, outlet balance, and any missing CFD evidence. |
| **Advanced** | What settings have I used across past projects? | `Inventory all .3mf files in ./prints without slicing them and summarize printers, filaments, and overrides.` | `inventory.py` | Read-only project catalog with hashes and preset summaries. |

## How much can I automate?

**With a saved project**, Codex can start by reading the settings and slicing a control. If the shape must stay fixed, it can compare allowed recipes. For example, a speed increase may save little when the filament is already at its flow limit. Check the sliced time before accepting the change.

**With editable CAD**, Codex can set up a loop that rebuilds a design, checks the fit, slices it, scores it and uses the result to choose the next change. You can cap the number of trials. Failed trials count too.

**With only an STL**, you can still compare print settings. Moving a bearing boss or grading a wall reliably may require rebuilding the relevant geometry first.

## What runs under the hood?

You call **one Codex skill**. Codex selects the relevant tools below. You don't need to install a separate skill for each row. The links open the operating guides or implementation.

| Subsystem | What it does | What it needs |
|---|---|---|
| [Printer defaults & doctor](scripts/gates/defaults.py) | Checks machine/solver readiness (`--doctor`), reads an existing `.3mf` project's settings and overrides (single- or multi-filament P2S PLA Basic), or builds a single-filament control from saved Studio presets and a bare STL. | A trusted project or supported saved presets and an oriented STL. |
| [Mesh & orientation check](scripts/orient.py) | Pure-stdlib STL manifold audit, near-bed standoff boss detector (`standoff_warning` for faces `0.15–1.0 mm` off `Z=0`), and 6-orientation ranker by bed contact, >45° overhangs, height, and Z-tension; exports Z=0 binary STL. | Any binary or ASCII STL and an optional `--load-axis X|Y|Z`. |
| [Tolerance, fit & coupons](scripts/fit.py) | Separates nominal hardware dimensions from printed CAD allowances (bearings, fasteners, heat-set inserts, Nophead `--segments N` polyholes, wall gauges), flags nominal-equals-CAD errors, and generates watertight stepped calibration STLs. | Target hardware size, material, orientation, and optional `print-history.jsonl`. |
| [Empirical print history](scripts/history.py) and [inventory](scripts/inventory.py) | Inventories past 3MF projects without slicing them, logs observed outcomes safely, and summarizes empirical time/mass bias and fit offsets by printer, nozzle and filament. | Local project files and any actual results you've recorded. |
| [Gate 1 printability](scripts/gates/printability.py) | Pure-stdlib G-code diagnostics for roofs, bridges, thermal layer times, COM tip-over stability, bridge/slow-layer fan cooling, thin walls, trapped supports, seams, L1→L2 undercuts, crossing infill, and an offline zero-CDN 3D defect viewer (`--preview`). See [remediation table](references/four-gates.md#gate-1-error-code-remediation). | Sliced Bambu Studio G-code (runs automatically in Gate 1 or via `bambu.py --printability`). |
| [Reliability audit & derating](scripts/gates/reliable.py) | Read-only reliability audit (`audit`) and non-destructive editable `.3mf` derating (`patch [--precision]`) for P2S 0.4 PLA Basic (`14 mm³/s gyroid` reliable vs. `10 mm³/s` precision for tiny keys/pins); also exposed via `bambu.py --check-reliable` / `--check-precision`. | An editable Bambu P2S 0.4 PLA Basic `.3mf` project. |
| [Recipe trials](scripts/recipe.py) and [iteration](references/iteration.md) | Changes allowed settings, slices trials, uses the results to choose another trial and stops at a budget or a lack of improvement. | A compatible project, allowed changes and limits. |
| [CAD and lightweighting](references/lightweight.md) | Tests pockets, windows, scallops, ribs, struts, variable wall thickness and local material removal. Rechecks each accepted cut. | Editable regions, minimum sections, keep-outs and a model-specific way to rebuild the shape. |
| [Assembly checks](scripts/assembly_checks.py) and [assembly search](references/assembly-search.md) | Multi-solid static clearance, swept hardware insertion, screwdriver tool access, retained seating contact lands, and absolute datum validation with coupled joints. | Installed CAD solids (`build123d` or `CadQuery`) and named target coordinates. |
| [Solver competition](references/contest.md) | Gives alternative search methods the same control, choices, scoring rules and budget. Records failed attempts. | A list of candidate designs and either a live evaluator or recorded evidence. |
| [Native slicing](scripts/gates/bambu.py) and [plate audit](scripts/gates/archive.py) | Runs Bambu Studio (single- and multi-filament plates), collects time, per-filament mass, prime-tower seconds and filament changes, checks settings and inspects the plate for mesh or placement problems. | Bambu Studio installed locally and a compatible project. |
| [Four-gate extrusion-path FEA](scripts/gates/beads.py) and [pipeline](scripts/gates/pipeline.py) | Reads deposited linear and planar-arc G-code paths, runs the bundled SciPy/CHOLMOD orthotropic C3D8 solver (no CalculiX or Gmsh needed), and reports `bead_alignment` (% of peak stress carried along continuous beads vs. across/Z-layer). Optional legacy CalculiX path solver: [print-paths.md](references/print-paths.md) / [path_fea.py](scripts/path_fea.py). | Matching slices, material card, mounting restraints and `loads.json`. |
| [Weak-point repair](references/risers.md) | Finds stress concentrations and compares fillets, gussets or webs. Checks whether the repair shifts the problem elsewhere. | Editable geometry and comparable load cases. |
| [Knocks](references/knock.md) and [twist](scripts/static_twist.py) | Compares leverage from handling loads, transport acceleration and applied torque. | Where the part is held, where it can be hit and plausible forces or moments. |
| [Airflow](references/simulation.md) | Runs a configured external case or checks a completed OpenFOAM case for pressure drop, flow balance and completion. | A suitable air volume, ports, boundary conditions and external CFD tools or results. |
| [Stress maps](references/stress-view.md) and [ranking](scripts/rank.py) | Displays stress fields on matching CAD and compares reviewed options. Reports trade-offs and unresolved checks. | Matching geometry, solver fields and a stated preference for time, mass or performance. |

### What does Codex have to build for my project?

A printer preset can tell Studio how to print a wall. It can't tell Codex that the wall locates a bearing. For a new mechanism, Codex prepares a small project-specific program called an **adapter**. It turns a design choice into CAD, places the parts, runs the relevant checks and returns measurements. You supply the design intent and any limits the files don't establish.

For example, if a motor moves, its adapter may need to rebuild the bracket, move the screw holes in the frame, recalculate the belt path and test clearance. The reusable skill handles the search and evidence. The adapter defines which designs are possible. A custom assembly viewer like the Mako viewer also needs the project's geometry and display setup.

## How do the nine search methods compete?

Imagine you can make a window bigger, add a diagonal rib or move a bracket. After the first round, the fastest design bends too far. Which design gets the next expensive slice?

| Method | How it picks the next trial |
|---|---|
| Greedy | Follows the best improving neighbour and restarts if it gets stuck. |
| Beam search | Keeps up to three promising branches alive. A slower first cut can still lead to a better second cut. |
| NSGA-II | Recombines designs that offer different trade-offs between time and grams. |
| CMA-ES | Learns which changes work well together and adjusts where it samples next. |
| CPPN-NEAT | Evolves a small network that suggests a spatial pattern of edits. |
| Reduced SIMP | Uses a simplified stiffness model to suggest where material might be removed. |
| MAP-Elites | Keeps promising examples of different shapes so one family doesn't dominate early. |
| Bayesian optimisation | Uses earlier measurements to estimate which unseen option offers the most improvement. |
| Seeded random | Samples unused options to reveal how much the other strategies beat chance. |

The search works within a defined set of choices. A neural pattern or density proposal maps to an available design. A live run evaluates new choices as it goes. A replay charges each method for the evidence it requests, even when another method has already evaluated that design.

## What has to pass before I trust the recommendation?

The [four gates](references/four-gates.md) separate a promising idea from a complete plate comparison.

1. **Fit.** Check units, mesh integrity, protected features and available assembly geometry. An empty screw hole means little if the material holding the screw has disappeared.
2. **Slice.** Screen the changed part in Studio. Inspect the deposited lines, support cost and, for a supported structural comparison, the initial load response. A thin rib can disappear during slicing.
3. **Challenge.** Recheck structural finalists on a finer grid and with less favourable material assumptions. Flag changes in ranking and discrepancies in represented material volume.
4. **Verify the plate.** Put the parts back together on the build plate. Re-slice, check overlaps, supports and saved settings, and identify the exact project reviewed. Confirm the final Studio preview before printing.

A failed requirement rules a design out. A missing load case stays unresolved. A time-only comparison can still be useful, but it cannot establish strength.

## Does it use my actual Bambu settings?

The skill calls the **installed Bambu Studio executable through its command line**. It does not click through the GUI. An existing editable project's effective settings take priority over the last saved presets. For a new model, the importer reads the saved machine, nozzle flow, process, filament and plate. It checks settings such as temperatures, cooling, movement limits and volumetric flow.

The tested new-model setup is a P2S with a standard 0.4 mm nozzle, Bambu PLA Basic and Textured PEI on macOS. Unsaved GUI edits, the physically installed nozzle, loaded spool and live speed mode need separate confirmation. The support check catches a known metadata issue that can change support settings on reopening. It cannot guarantee every GUI detail.

## Does it need my printer login?

Local slicing requires no printer login. The skill reads project settings or saved presets and works on copies. It does not sync an AMS, change your printer settings or submit a print. Keep the original CAD, machine profiles and run evidence in your project when sharing the reusable skill.

## Why does wall thickness need to match my nozzle diameter?

An FDM slicer deposits discrete rounded beads, not continuous CAD millimetres. On a standard `0.4 mm` P2S profile (`0.42 mm` outer wall, `0.45 mm` inner wall, `0.24 mm` body layer height; `0.50 mm × 0.20 mm` layer 1), `n` packed walls measure `2 × outer + (n − 2) × inner − (n − 1) × h × (1 − π/4)`—so two packed lines are `0.789 mm` (`0.957 mm` on layer 1) and three packed lines are `1.187 mm` (`1.414 mm` on layer 1). A `1.00 mm` CAD wall lands in the dead zone between them, leaving either a hollow sliver or tiny gap-fill squirts, and narrow necks can collapse to 1–2 lines on layer 1 (`adhesion.first_layer_islands`).

Run `fit.py wall-gauges plate.3mf --max-lines 6` before sizing free walls or ribs. **Never widen a snap-fit flexure automatically** to hit the next line multiple: rectangular bending stiffness scales cubically as `t³`, so small thickness jumps can turn a flexible clip into a snapping one. Test a matched single-variable `wall_generator=arachne` slice on the same plate first.

## Where do the FEA material properties come from?

The bundled orthotropic material card ([`references/pla-basic.json`](references/pla-basic.json)) uses published dense-printed PLA data so engineers can audit every constant independently:

- **Primary XY and Z elastic moduli:** `E1 = E2 = 2580 MPa`, `E3 = 2060 MPa` (with sensitivity spreads `lower_moduli`: `2360 / 1890 MPa` and `upper_moduli`: `2800 / 2230 MPa`) from the [Bambu Lab PLA Basic Technical Data Sheet (Wiki)](https://wiki.bambulab.com/en/filament-acc/filament/pla-basic-tds) (ISO 527 XY/Z dense printed coupons: `100% fill`, `220 °C` nozzle, `35 °C` bed, dried/annealed `55 °C × 8 h`, `1.24 g/cm³`; SHA-256-pinned PDF URL recorded in `references/pla-basic.json`).
- **Orthotropic shear and Poisson constants:** `ν12 = 0.32`, `ν13 = 0.31`, `ν23 = 0.255`, `G12 = G13 = 1019 MPa`, `G23 = 917 MPa` from *Numerical and Experimental Characterisation of Polylactic Acid (PLA) Processed by Additive Manufacturing (AM): Bending and Tensile Tests*, *Journal of Composites Science* 8(2), 55 (2024), [Table 4 (`mdpi.com/2504-477X/8/2/55#tbl4`)](https://www.mdpi.com/2504-477X/8/2/55#tbl4).
- **Solver & custom cards:** See [`scripts/gates/beads.py`](scripts/gates/beads.py) for the bundled C3D8 path solver and [`references/print-paths.md`](references/print-paths.md) for authoring project-local material cards for other filaments.

This is a comparative linear-elastic orthotropic proxy, not a weld-strength, creep, fatigue, or heat-deflection qualification.

## Can it tell me how loud a fan will be or when a part will break?

It can compare noise measurements you provide. Airflow calculations alone don't predict sound levels. The skill has no bundled acoustic solver. Static knock and twist calculations can help identify weak spots. They cannot predict drop survival, fatigue life, heat distortion or an exact breaking load without further evidence.

## What happened in the Mako study?

The team fixed eight bearing centres relative to the vehicle origin. It tested 45 combinations of frames, cradles and drives, then added three designs that relocated the mating fasteners together. Hardware, belt lengths and the available geometry still bounded the search. The study covered the rolling chassis with bodywork omitted.

| Design | Plates 2 and 3 combined | Predicted jam displacement | Decision |
|---|---:|---:|---|
| Original | 344.02 g · 8 h 21 min | 4.90 mm | Reference |
| Ladder frame | 334.87 g · 8 h 10 min | 4.54 mm | Preferred for further testing |
| Forked cradles | 294.38 g · 7 h 14 min | 8.99 mm | Exceeded the displacement limit |

Of 48 designs, 23 passed the installed checks and six passed the initial structural screen. The team scored seven changed prints equally on relative time and mass. The table shows separate whole-plate estimates. The assembly simulation used a simplified model of three joined solids with a 2.5 mm grid for the figures above. It omitted joint slip and bracket flexibility. Full extrusion-aware validation and physical testing remain open.

Each method got 30 runs with up to 12 evaluations including the original and the same replay allowance of about 491 CPU seconds per run. Greedy, beam, CMA-ES and reduced SIMP each found the best screened design 30 times. The winner was only one frame change away from stock. A different design space could reward different methods.

The [26-trial deck study](STUDY.md) is a separate experiment. It uses extrusion paths to compare stiffness on one part. Its stiffness gains don't apply to the whole chassis.

## What do I get back?

![Four-build technical showcase featuring Claude Flywheel Racer, Claude Ricochet Mini, Cassette-Punk 6x6 Utility Pod four-gate Bambu P2S plates, and Tactile Brutalist tool-less PLA kit](media/component-showcase.png)

Ask for the original beside the fastest, lightest and preferred passing options. Expect the estimated minutes and grams, the reason each rejected finalist lost, and a list of open questions. When the inputs support it, ask for editable CAD, a candidate 3MF, a rotatable assembly or a stress map. If nothing passes, the useful result is the failure that stopped the search.

[Live showcase & HD videos](https://middledistances.github.io/3d-print-optimiser/) · [Explore the deck trials live](https://middledistances.github.io/3d-print-optimiser/media/explorer.html) *(or offline via `media/explorer.html`)* · [Install the skill](README.md#try-it-in-codex) · [Read the operating instructions](SKILL.md)

# 3D Print Optimiser

Give Codex a part, your printer settings and the job it has to do. Compare changes to the print recipe, the shape or an entire assembly before using a spool.

[What does it do?](PRFAQ.md) · [Explore the subsystems](PRFAQ.md#what-runs-under-the-hood) · [See how nine search methods compete](PRFAQ.md#how-do-the-nine-search-methods-compete)

**What happens if you cut the infill almost in half, put bigger holes in the floor, and spend five more minutes printing?**

![A wipe between the original and revised Mako chassis deck, rendered from actual Bambu Studio extrusion moves](media/hero.gif)

On this RC car deck, simulated bending stiffness went up **44%**. Twist stiffness went up **49%**. The catch? The revised deck used **22.16 g more PLA**. Where that plastic went made all the difference.

[Watch the 23-second demo](media/demo.mp4) · [Explore all 26 trials](media/explorer.html) · [Install the skill](#try-it-in-codex)

## Give Codex the job

Attach your editable print project or oriented STL. Tell Codex what has to fit, how the part is held and what pushes on it.

```text
$3d-print-optimiser

Make this chassis deck stiffer. Keep the mounting holes and belt clearance.
Use my printer settings. I can afford six extra minutes and 25 g of PLA.
Show me what wins, where it might crack, and what you couldn't verify.
```

The skill reads your saved Bambu Studio settings, slices with the installed Studio executable and uses the extrusion paths to model how the printed part carries load. You can inspect the candidate 3MF before anything reaches a printer. The skill never sends a print.

## Look inside layer 10

![The same region at Z 2.72 mm. Stock diagonal grid on the left and revised 8 percent grid with more perimeter paths on the right](media/extrusion.gif)

The stock floor used a 15% diagonal grid. The revised floor used 8%, larger windows, taller reinforcement along the rails, three perimeter walls and four layers on each face. In bending, those outer skins do a lot of work.

The same idea **backfired on the bearing towers**. Their cores transfer shear between walls. There, four walls and a denser 25% grid worked better in simulation. That is why the optimiser tests the part you give it.

## Put both decks under the same load

![Side-by-side simulated blocked-wheel response with fivefold deformation and a shared von Mises stress scale](media/deformation.gif)

| Isolated deck | Original | Revised | Change |
|---|---:|---:|---:|
| Blocked-wheel displacement | 7.494 mm | 5.209 mm | 30.5% less movement |
| Twist test displacement | 1.330 mm | 0.891 mm | 33.0% less movement |
| Estimated print time | 152.27 min | 157.50 min | +5m 14s |
| Estimated filament | 122.72 g | 144.88 g | +22.16 g |
| Layer-opening stress, 99th percentile | 0.810 MPa | 0.935 MPa | **15.4% higher** |

**Stiffer can still mean more risk in one spot.** Check the lap transitions for layer separation. The stiffness figures use the inverse displacement ratio under equal loads. The stress colours show von Mises stress, a separate measure from layer opening. Deformation is magnified 5×. These are comparative simulations and slicer estimates. Physical durability remains unverified.

## Pick your own winner

[![Twenty-six candidates plotted by print time and deflection. Larger dots use more material.](media/race.gif)](media/explorer.html)

Open [the interactive explorer](media/explorer.html) locally in a browser. Move the time and filament limits to change the winner. Try **150 minutes and 120 g** first, then **158 minutes and 145 g**. The first pass uses a coarser grid than the headline comparison.

[Trial data](media/trials.csv) · [Fine-grid results](media/finalists.json) · [Methods and limits](STUDY.md)

## Try it in Codex

Clone into your personal skills folder. If the folder already exists, preserve your changes before updating. The private preview requires repository access.

```sh
mkdir -p ~/.agents/skills
gh repo clone MiddleDistances/3d-print-optimiser ~/.agents/skills/3d-print-optimiser
```

Start a fresh Codex session and call `$3d-print-optimiser`. For an offline preview, open `media/explorer.html` from the clone. GitHub displays the HTML source.

**Validated setup** · Bambu Lab P2S, standard 0.4 mm nozzle, Bambu PLA Basic, Textured PEI and local Bambu Studio. Tested on macOS. An existing project's effective settings take priority. For a bare STL, the importer resolves your saved Studio presets. Verify the loaded spool, nozzle and bed separately.

```sh
G="$HOME/.agents/skills/3d-print-optimiser/scripts/gates"
python3 -B "$G/defaults.py"
# From your project directory with a trusted, oriented STL in millimetres
python3 -B "$G/defaults.py" --stl bracket.stl --out control.3mf
python3 -B "$G/bambu.py" control.3mf --cache .slice-cache --gcode-stats
```

Use Python 3.11+ with NumPy and SciPy for structural comparisons. The CAD and assembly helpers use CadQuery, trimesh or build123d as applicable. Supply realistic loads and restraints before drawing a stiffness conclusion. No printer login is needed for local slicing.

<details>
<summary>See a real run on a smaller part</summary>

![Replay of a local coupon comparison with two wall counts](media/run.gif)

This is a condensed replay of recorded CLI results, separate from the car study. A standalone coupon went from two to four walls under a sample 1 N bending load. The finer model predicted 0.1091 versus 0.0916 mm displacement. The comparison used one slice per plate, so it gives no timing spread. The [command guide](references/four-gates.md) explains how to define loads for your part.

</details>

## Four checks before you commit a spool

| Gate | What the skill checks |
|---|---|
| 0 · Fit | Mesh integrity, protected interfaces and installed clearances when assembly CAD is available |
| 1 · Slice | Isolated part, actual extrusion paths, feature times and coarse structural response |
| 2 · Challenge | Finer grid, lower material moduli, mapped volume and ranking reversals |
| 3 · Verify | Complete plate, supports, overlap, repeated estimates and project identity |

A missing override once made Studio drop **18.18 g of supports** on reopening a project. The automated check catches that metadata failure. Confirm the final GUI preview before printing.

[Four-gate commands](references/four-gates.md) · [What we learned](references/manufacturing-findings.md) · [Setup](references/portable.md) · [Skill instructions](SKILL.md)

Independent project. Bambu Studio runs locally and is not redistributed.

## Let the search methods compete

Give a set of legal window, pocket or infill edits to [the solver comparison CLI](references/contest.md). Try a greedy walk, beam search, NSGA-II, CMA-ES, CPPN-NEAT, a reduced SIMP model, MAP-Elites and Bayesian optimisation against seeded random search. Each sees the same control and pays for every design it queries. Compare how often each finds the best screened design within a fixed number of calls and a common CPU allowance. The live adapter runs your project checks. A replay uses previously collected evidence.

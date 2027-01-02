# 3D Print Optimiser

Give Codex a part, your printer settings and the job it has to do. Compare changes to the print recipe, the shape or an entire assembly before using a spool.

**[Live Interactive Showcase & HD Videos](https://middledistances.github.io/3d-print-optimiser/)** · **[Live 26-Trial Explorer](https://middledistances.github.io/3d-print-optimiser/media/explorer.html)** · [What does it do?](PRFAQ.md) · [Explore the subsystems](PRFAQ.md#what-runs-under-the-hood) · [Nine search methods](PRFAQ.md#how-do-the-nine-search-methods-compete)

**What happens if you cut the infill almost in half, put bigger holes in the floor, and spend five more minutes printing?**

![A wipe between the original and revised Mako chassis deck, rendered from actual Bambu Studio extrusion moves](media/hero.gif)

On this RC car deck, simulated bending stiffness went up **44%**. Twist stiffness went up **49%**. The catch? The revised deck used **22.16 g more PLA**. Where that plastic went made all the difference.

**[Watch the 23-second demo & HD videos](https://middledistances.github.io/3d-print-optimiser/)** · **[Explore all 26 trials live](https://middledistances.github.io/3d-print-optimiser/media/explorer.html)** *(also opens offline via `media/explorer.html` in a local clone)* · [FEA data & papers](#fea-material-data-papers--validation) · [Install the skill](#try-it-in-codex)

## Give Codex the job

Attach your editable print project or oriented STL. Tell Codex what has to fit, how the part is held and what pushes on it.

```text
$3d-print-optimiser

Make this chassis deck stiffer. Keep the mounting holes and belt clearance.
Use my printer settings. I can afford six extra minutes and 25 g of PLA.
Show me what wins, where it might crack, and what you couldn't verify.
```

The skill checks your local environment (`defaults.py --doctor`), reads your saved Bambu Studio settings (single-filament bare STLs, or single- and multi-filament P2S PLA Basic `.3mf` plates), slices with the installed Studio executable, audits the sliced G-code for printability hazards, and models how the deposited extrusion paths carry load. You can inspect the candidate 3MF before anything reaches a printer. The skill never sends a print.

## Ask a team to improve the geometry

![Three independent reviewers assess fit, retention and printability before a skeptic tests the shortlist](assets/geometry-team.svg)

```text
$3d-print-optimiser
Run an independent agent swarm on this model. What small changes to the
shape would improve fit, retention, assembly or reliability? Look for a
part we can eliminate. Preserve the mating interfaces and use my current
printer, nozzle and material. Have a skeptic try to break the best ideas.
Show me where each change goes, what could get worse and how to test it.
Rank the top three or fewer. Review only. Leave the model untouched.
```

The [geometry review guide](references/geometry-review.md) covers reviewer roles, examples and how to check a proposal against the original. If delegation is unavailable, one reviewer can use the same checklist and label it a single review.

## Prompts by task (simple → advanced)

Start wherever your job sits—from a 30-second pre-print sanity check to a multi-part assembly redesign. Every prompt below maps directly to a built-in script in this skill (see the [full prompt playbook and subsystem map](PRFAQ.md#what-do-i-actually-ask-it)).

<details open>
<summary><strong>Level 1 · Everyday printing & quick checks</strong> (no CAD editing needed)</summary>

* **Verify your setup on a new computer** (`scripts/gates/defaults.py --doctor`)
  ```text
  $3d-print-optimiser
  Check my local Bambu Studio, Python, and solver setup. Don't slice anything or read any printer logins.
  ```
* **Find the best build-plate orientation for an STL** (`scripts/orient.py`)
  ```text
  $3d-print-optimiser
  Inspect bracket.stl for mesh issues and rank the best print orientations to minimize overhangs and avoid layer-line tension along the Z axis. Export the winning oriented STL seated at Z=0.
  ```
* **Pre-print G-code safety audit & offline 3D defect viewer** (`scripts/gates/bambu.py --cache .slice-cache --gcode-stats --printability --printability-preview defects.html`)
  ```text
  $3d-print-optimiser
  Slice my plate.3mf as-is with my saved Bambu settings, audit the G-code for roofs, bridges, thermal layer times, COM tip-over stability, bridge/slow-layer fan cooling, thin walls, trapped supports, aligned seams, or narrow contact, and export an offline 3D defects.html viewer.
  ```
* **Make a locked shape print faster or cheaper** (`scripts/gates/bambu.py --set/--object`; run `defaults.py --stl` first for a bare STL; `scripts/recipe.py` is limited to legacy layer/loops/infill sweeps)
  ```text
  $3d-print-optimiser
  Keep this shape fixed. Compare wall loops, infill density, and bridge speed on my Bambu P2S to finish faster without losing wall continuity or adding trapped supports. Show total minutes, grams, and support time.
  ```
* **Check bearing/screw fit & generate a 15-minute calibration coupon** (`scripts/fit.py`)
  ```text
  $3d-print-optimiser
  Check whether my 22.0 mm bore for a 608 bearing and 3.0 mm M3 screw holes have the right PLA printed allowances on a 0.4 mm nozzle, and generate a stepped fit-test coupon STL I can print first.
  ```
* **Size thin walls to your nozzle** (`scripts/fit.py wall-gauges` + Classic vs. Arachne)
  ```text
  $3d-print-optimiser
  Compute the exact rounded-bead wall multiples for my plate.3mf (1 to 6 lines, body and first layer), flag any 1–2 line contact islands, and compare Classic vs. Arachne without widening any snap-fit flexures.
  ```
* **Audit & derate a plate for print reliability** (`scripts/gates/reliable.py`, `scripts/gates/bambu.py --check-reliable`)
  ```text
  $3d-print-optimiser
  Audit my plate.3mf for high-speed crossing infill, flow/speed reliability risks, and mixed-scale parts. Keep the original untouched and export a derated reliable copy (or --precision copy for tiny keys/pins).
  ```

</details>

<details>
<summary><strong>Level 2 · Stronger, lighter & cleaner functional parts</strong></summary>

* **Fix a part that snaps or cracks** (`scripts/relieve.py`, `references/risers.md` — requires editable CAD and optional legacy CalculiX `ccx` + Gmsh)
  ```text
  $3d-print-optimiser
  This mount cracks beside the lower M3 boss under a 15 N pull. Keep the bolt pattern and screwdriver clearance. Compare a fillet, a gusset, and an extra wall, and show where stress moves next.
  ```
* **Stiffen or lightweight a loaded part** (`scripts/lightweight.py`, `scripts/gates/pipeline.py` — requires editable CAD + a project adapter to rebuild geometry variants)
  ```text
  $3d-print-optimiser
  Cut weight on this deck without losing bending or twist stiffness. Compare windows, thinner skins, and rib heights across all four gates, including dual-grid orthotropic FEA and reduced-moduli sensitivity.
  ```
* **Check knocks, transit shock & pure twist** (`scripts/knock.py`; `scripts/static_twist.py` & `scripts/stress_view.py` use optional legacy CalculiX `ccx` + Gmsh C3D10 runs)
  ```text
  $3d-print-optimiser
  Compare how this exposed bracket handles a 10 N side knock at the tip and 0.5 N·m pure torque across the mounting pads, and render an interactive 3D stress map.
  ```
* **Audit multicolour / multi-filament plate costs** (`scripts/gates/bambu.py`)
  ```text
  $3d-print-optimiser
  Compare my two-colour PLA Basic plate with different wall and infill recipes. Preserve every object's colour assignment and break out per-filament grams, filament changes, and prime-tower time.
  ```
* **Log a finished print so future runs calibrate to your printer** (`scripts/history.py`)
  ```text
  $3d-print-optimiser
  Log my completed print to print-history.jsonl: predicted 157 min / 145 g, actual 169 min / 148 g, and the 608 bearing fit best at +0.18 mm. Summarize my P2S PLA Basic bias so far.
  ```

</details>

<details>
<summary><strong>Level 3 · Whole assemblies, competing solvers & fleets</strong></summary>

* **Verify bearing insertion, screwdriver access & seating lands** (`scripts/assembly_checks.py`)
  ```text
  $3d-print-optimiser
  Check this installed STEP assembly for static clashes, swept 608 bearing insertion paths from the outside, M3 hex-driver clearance along each screw axis, and retained bearing shoulders.
  ```
* **Redesign a multi-part assembly around fixed datums** (`scripts/assembly_search.py`)
  ```text
  $3d-print-optimiser
  Hold only these eight bearing centres fixed within 0.05 mm. Free the frame, cradles, and coupled joint fasteners, verify insertion and seating on every variant, and show the passing assemblies in 3D.
  ```
* **Benchmark all nine optimisation solvers head-to-head** (`scripts/compete.py --replay`, `references/contest.md`)
  ```text
  $3d-print-optimiser
  Replay greedy, beam search, NSGA-II, CMA-ES, CPPN-NEAT, reduced SIMP, MAP-Elites, Bayesian optimisation, and seeded random search on this frozen design-space grid with a 12-evaluation budget and 30 seeds (or run a live adapter with --seed).
  ```
* **Compare fan ducts or audit a folder of old 3MFs** (`scripts/simulate.py --airflow` via `scripts/airflow.py`, `scripts/inventory.py`)
  ```text
  $3d-print-optimiser
  Inventory all .3mf projects in ./prints without slicing them, list the printer/filament settings used, and compare our completed OpenFOAM duct cases for pressure drop and outlet flow balance.
  ```

</details>

## Four gates before you commit a spool

![Four-gate architecture diagram from Gate 0 Fit and Assembly through Gate 1 Slice and Printability, Gate 2 Challenge FEA, and Gate 3 Verify Plate, with the print-history.jsonl empirical calibration loop](media/four-gates-diagram.png)

| Gate | What the skill checks |
|---|---|
| 0 · Fit & Assembly | Mesh integrity, nominal-vs-printed fit allowances, printable calibration coupons, protected interfaces, swept insertion paths and tool access |
| 1 · Slice & Printability | Native Bambu Studio CLI slice, actual extrusion paths, roofs, bridges, thermal layer times, COM tip-over stability, fan checks, thin walls, trapped supports, seams, offline 3D defect viewer and coarse structural response |
| 2 · Challenge FEA | Finer orthotropic C3D8 bead grid, lower material moduli, `bead_alignment` (peak stress along beads vs. across/Z-layer), mapped volume error and ranking stability |
| 3 · Verify Plate | Complete plate (including multicolour/purge), support overrides, XY overlap, repeated estimates, empirical history deltas and SHA-256 project identity |

A missing override once made Studio drop **18.18 g of supports** on reopening a project. The automated Gate 3 check catches that metadata failure. Confirm the final GUI preview before printing.

[Four-gate commands](references/four-gates.md) · [Tolerance & fit guide](references/fit.md) · [What we learned](references/manufacturing-findings.md) · [Setup](references/portable.md) · [Skill instructions](SKILL.md)

## Rank build-plate orientations before slicing

![Animated 3D scan of an M3 suspension wishbone STL rotating through all six canonical orientations with live overhang, bed-contact, height, and Z-tension telemetry from scripts/orient.py](media/orient-scan.gif)

Before creating a control 3MF from a bare STL, `scripts/orient.py` checks mesh manifoldness, volume, and solid PLA mass, then ranks all six build-plate orientations (`+Z`, `-Z`, `+X`, `-X`, `+Y`, `-Y`) by bed contact area, >45° overhang area, Z height, and layer-line tension against an optional `--load-axis`. Pass `--export-stl` to save the winning orientation seated cleanly at `Z = 0`.

## Catch print failures before wasting a spool

![Six automated Gate 1 G-code printability checks: unsupported roof spans, unanchored bridges, single-perimeter walls, trapped supports, aligned vertical seams, and narrow first-layer contact islands](media/printability-checks.png)

`scripts/gates/printability.py` runs purely on the Python standard library inside Gate 1 (`bambu.py --gcode-stats --printability`). Pass `--preview defects.html` (or `bambu.py --printability-preview defects.html`) to export a self-contained, zero-CDN HTML5 3D viewer showing role-coloured toolpaths, a layer slider, and clickable `location_xyz` defect pins. Rather than trusting a clean slicer exit code, it inspects the actual extruded moves for (see the [Gate 1 error-code remediation table](references/four-gates.md#gate-1-error-code-remediation)):

* **Unsupported roofs & overhangs** — catches long unbacked ceiling spans (such as lightning infill roofs) separately from intentional bridges.
* **Bridge spans, anchorage & cooling** — verifies both ends of every bridge land on previous-layer support and flags low part-fan cooling on bridges (`bridge_low_fan`) or overcooled slow layers (`slow_layer_overcooling`).
* **Thermal layer times & COM tip-over stability** — flags `<6 s` heat-slump layers (`thermal_layer_too_fast`), `>55 s` high-fan cold-weld layers (`cold_weld_risk`), and tall parts whose 3D extrusion center of mass overhangs the Layer-0 convex hull (`stability_tip_risk`).
* **Single-perimeter walls & CAD loss** — flags layers reduced to a single outer wall, compares sliced extents against CAD bounds, and suggests a controlled Classic vs. Arachne comparison when thin features drop out.
* **Trapped supports** — distinguishes enclosed supports capped top and bottom (impossible to extract) from open-top cavities.
* **Aligned vertical seams, L1→L2 undercuts & narrow bed contact** — detects stacked outer-wall Z-seams, Layer 1→2 elephant-foot undercuts (`first_transition_undercut`), and narrow 1–2 line first-layer contact islands (`adhesion.first_layer_islands`).

## Separate nominal hardware from printed allowances

![Technical cross-section comparing a nominal 22.00 mm 608 bearing against a 22.16 mm printed PLA snug bore with elephant-foot chamfer and horizontal teardrop profile, paired with a five-step watertight fit calibration coupon](media/fit-and-coupons.png)

A 22.00 mm bearing bore passes nominal CAD interference checks and still refuses to assemble off the build plate. `scripts/fit.py` keeps nominal hardware separate from printed CAD allowances across bearings (`608`, `688`, `6700`, `MR105`…), `M2`–`M6` fasteners, heat-set inserts, and generic bores/shafts—accounting for material shrinkage, XY vs. horizontal Z-sag orientation, Nophead polyhole scaling (`--segments N`, `D / cos(π / N)`) for faceted CAD/STL holes, elephant-foot chamfers, and exact rounded-bead wall gauges (`fit.py wall-gauges`).

* **Audit CAD before slicing:** `fit.py check 22.0 bearing 608 --fit snug` flags `fail_nominal_equals_cad` immediately.
* **Print a 15-minute gauge:** `fit.py coupon fit-608.stl --nominal 22.0 --kind bore` generates a watertight, manifold 5-step binary STL + `.coupon.json` manifest with zero CAD dependencies.
* **Close the history loop:** Log measured time, mass, and winning fit offsets into `print-history.jsonl` via `scripts/history.py append`. Passing `--history print-history.jsonl` to `defaults.py`, `bambu.py`, and `fit.py` surfaces empirical printer+filament bias and automatically prefers observed fit offsets over published defaults.

### Size walls to your nozzle (rounded-bead wall gauges)

![Rounded-bead nozzle-multiple wall gauge cross-sections comparing a 1.00 mm dead-zone wall against a packed 3-line 1.187 mm wall, with 1–6 line body and layer-1 widths and the cubic flexure warning](media/wall-gauges.png)

A `1.00 mm` CAD wall on a `0.4 mm` nozzle sits in the awkward dead zone between two packed lines (`0.789 mm` body / `0.957 mm` layer 1) and three packed lines (`1.187 mm` body / `1.414 mm` layer 1), leaving either a hollow centre sliver or tiny gap-fill squirts. Before sizing any free wall, rib, or clip, compute your profile's exact rounded-bead widths (`2 × outer + (n − 2) × inner − (n − 1) × h × (1 − π/4)`):

```sh
python3 -B "$S/fit.py" wall-gauges control.3mf --max-lines 6
```

**Never widen a snap-fit flexure automatically:** rectangular bending stiffness scales cubically as `t³`, so bumping a thin clip to the next line multiple can make it snap instead of bend. When Gate 1 flags narrow contact islands (`adhesion.first_layer_islands`) or `compare_arachne`, run a controlled single-variable Classic vs. Arachne comparison on the same plate before touching CAD thickness.

## Built from real print failures

![Kinetic animation of three FDM micro-physics traps: nozzle-multiple wall dead zones, Layer 1 to Layer 2 elephant-foot horizontal daylight, and a 0.20 mm standoff collar cutting bed contact 52x](media/bead-physics.gif)

Every automated check in this skill came from a real P2S failure. Watch the HD MP4s and click-to-zoom all 8 visual plates on the **[Live Showcase → Real Manufacturing Traps](https://middledistances.github.io/3d-print-optimiser/#failures)** (Traps 01, 03, and 05 also appear full-width above and below: `wall-gauges.png`, `printability-checks.png`, and `assembly-sweeps.png`).

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="media/trap-standoff-daylight.png" alt="0.20 mm standoff collars cutting M3 Racer bed contact 52x and Skip #11 Layer 1 to Layer 2 elephant-foot horizontal daylight" width="100%" /><br />
      <strong>Trap 07 · <code>0.20 mm</code> standoff &amp; L1→L2 daylight</strong><br />
      Two <code>0.20 mm</code> collars cut bed contact 52× (<code>3,714 → 71.5 mm²</code>); elephant-foot shrinkage opened <code>−0.047 mm</code> L1→L2 daylight (fixed to <code>+0.214 mm</code>).<br />
      <em>Guard:</em> <code>orient.py</code> <code>standoff_warning</code> · <code>printability.py</code> <code>first_transition_undercut</code>
    </td>
    <td width="50%" valign="top">
      <img src="media/trap-mixed-plates.png" alt="Mixed-scale plate combining tiny precision keys with large parts under high-speed crossing Grid infill vs. separated reliable and precision plates" width="100%" /><br />
      <strong>Trap 08 · Mixed-scale plates &amp; crossing infill</strong><br />
      Tiny <code>&lt;250 mm²</code> keys beside <code>≥10×</code> larger parts under fast <code>grid</code> (<code>&gt;150 mm/s</code> / <code>&gt;16 mm³/s</code>) risked rough crossings.<br />
      <em>Guard:</em> <code>archive.py</code> <code>mixed_scale_plate</code> · <code>crossing_infill_high_speed</code> · <code>reliable.py</code> (<code>14 mm³/s</code> gyroid / <code>10 mm³/s</code> <code>--precision</code>)
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="media/trap-support-parity.png" alt="Bambu Studio silently dropping 18.18 g of supports on GUI reopen when different_settings_to_system[0] omits support flags" width="100%" /><br />
      <strong>Trap 02 · Silent Studio support drop</strong><br />
      Reopening a patched <code>.3mf</code> dropped <strong>18.18 g</strong> (~42 min) of supports when <code>different_settings_to_system[0]</code> omitted <code>enable_support</code> / <code>support_type</code>.<br />
      <em>Guard:</em> Gate 3 <code>bambu.py</code> override parity check
    </td>
    <td width="50%" valign="top">
      <img src="media/trap-opposite-physics.png" alt="Same geometry trick producing opposite outcomes: 45-degree vault winning on deep cab vs. losing on shallow bed, and low infill stiffening deck vs. weakening shear towers" width="100%" /><br />
      <strong>Trap 04 · Same geometry trick, opposite physics</strong><br />
      A 45° vault won on Cassette-Punk's deep cab (<code>−7m 53s</code>) yet lost on its shallow bed; 8% infill + thick skins stiffened Mako's deck (<code>+44%</code>) yet hurt shear-loaded towers.<br />
      <em>Guard:</em> Gate 2 matched controls &amp; dual-grid orthotropic FEA
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="media/trap-split-flexure.png" alt="Split snap-fit pin failing under side shear vs. separated load path with a through-screw and replaceable printed plain sleeve" width="100%" /><br />
      <strong>Trap 06 · Split flexures under side shear</strong><br />
      Thickening a split snap-fit pin enough to carry side shear breaks compliance (<code>t³</code> stiffness). Isolate shear with a through-screw + replaceable printed plain sleeve.<br />
      <em>Guard:</em> <code>fit.py wall-gauges</code> · never auto-widen flexures
    </td>
    <td width="50%" valign="top">
      <img src="media/traps-reel.gif" alt="Animated 20-second reel cycling through all eight real FDM manufacturing trap explainer plates" width="100%" /><br />
      <strong>All 8 traps in 20 seconds</strong><br />
      Full tour including Traps 01 (<code>0.957</code> vs. <code>1.414 mm</code> L1 dead zones), 03 (Brutalist XL <code>35.4 mm</code> lightning roof), and 05 (blocked 608 insertion &amp; <code>0.30 mm</code> cut-D breach).<br />
      <em>Guard:</em> Gates 0–3 (<code>fit.py</code> · <code>printability.py</code> · <code>assembly_checks.py</code>)
    </td>
  </tr>
</table>

## A seated bearing can still be impossible to install

![CAD cutaway showing a seated 608 bearing whose swept insertion cylinder collides with an intervening structural rib, alongside hex-driver tool access clearance and retained seating contact land checks](media/assembly-sweeps.png)

In the Mako 611 assembly study, two bearing cradles passed static overlap checks while an intervening rib physically blocked the bearing from reaching its seat. Those checks now live in `scripts/assembly_checks.py` (re-exported from `scripts/assembly_search.py`):

* `check_clearances` — multi-solid AABB-rejected static clash and minimum-gap checks.
* `check_insertion_sweeps` — sweeps hardware solids from accessible entry points to seated poses.
* `check_tool_access` — sweeps screwdriver/hex-key shafts and head clearances outward along fastener axes.
* `check_seating_contacts` — confirms bearing shoulders, screw bosses, and mating lands still carry real material.
* `pack_interface_tests` — emits the exact `{clearance, seating, insertion, tool_access}` dictionary required by `assembly_search.compile_study`.

### Real multi-part builds · cutaways, fit tests & four-gate plates

> Separate multi-part vehicle builds from the 26-trial isolated deck study above and below (and the 48-assembly Mako 611 solver study in [PRFAQ.md](PRFAQ.md#what-happened-in-the-mako-study)).

![Animated blueprint scan cutaway of real multi-part builds: Claude Flywheel Racer bevel-gear and flywheel drivetrain, Tactile Brutalist tool-less split-barb snap-fit kit, and 35-solid Mako GT-RS STEP assembly](media/component-cutaway.gif)

![Four-build technical showcase featuring Claude Flywheel Racer, Claude Ricochet Mini, Cassette-Punk 6x6 Utility Pod four-gate Bambu P2S plates, and Tactile Brutalist tool-less PLA kit](media/component-showcase.png)

## Case study · Look inside layer 10

> Returning to the 26-trial isolated deck study from the opening comparison (single deck, +44% simulated bending stiffness, +22.16 g PLA).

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

[![Twenty-six candidates plotted by print time and deflection. Larger dots use more material.](media/race.gif)](https://middledistances.github.io/3d-print-optimiser/media/explorer.html)

Open [the live interactive explorer](https://middledistances.github.io/3d-print-optimiser/media/explorer.html) directly in your browser (or open `media/explorer.html` offline from a local clone). Move the time and filament limits to change the winner. Try **150 minutes and 120 g** first, then **158 minutes and 145 g**. The first pass uses a coarser grid than the headline comparison.

[Trial data](media/trials.csv) · [Fine-grid results](media/finalists.json) · [Methods and limits](STUDY.md)

## FEA material data, papers & validation

Every orthotropic structural comparison is backed by an auditable material card and published test data so engineers can check or replace every assumption:

| Property group | Values (`references/pla-basic.json`) | Primary source |
|---|---|---|
| Nominal elastic moduli (`E1`, `E2`, `E3`) | `2580`, `2580`, `2060 MPa` | [Bambu Lab PLA Basic Technical Data Sheet (Wiki)](https://wiki.bambulab.com/en/filament-acc/filament/pla-basic-tds) — ISO 527 XY/Z dense printed coupons (`100% fill`, `220 °C` nozzle, `35 °C` bed, dried/annealed `55 °C × 8 h`, `1.24 g/cm³`; SHA-256-pinned PDF URL recorded in [`references/pla-basic.json`](references/pla-basic.json)) |
| Moduli sensitivity spreads | `lower_moduli`: `2360 / 1890 MPa` · `upper_moduli`: `2800 / 2230 MPa` | Reported XY/Z spread in the same Bambu PLA Basic TDS |
| Poisson ratios (`ν12`, `ν13`, `ν23`) | `0.32`, `0.31`, `0.255` | *Numerical and Experimental Characterisation of Polylactic Acid (PLA) Processed by Additive Manufacturing (AM): Bending and Tensile Tests*, *Journal of Composites Science* 8(2), 55 (2024), [Table 4 (`mdpi.com/2504-477X/8/2/55#tbl4`)](https://www.mdpi.com/2504-477X/8/2/55#tbl4) |
| Shear moduli (`G12`, `G13`, `G23`) | `1019`, `1019`, `917 MPa` | Same *Journal of Composites Science* 8(2), 55 (2024), [Table 4](https://www.mdpi.com/2504-477X/8/2/55#tbl4) |

* **Inspect or reproduce:** [`references/pla-basic.json`](references/pla-basic.json) · [`scripts/gates/beads.py`](scripts/gates/beads.py) (bundled SciPy/CHOLMOD C3D8 path solver) · [`references/print-paths.md`](references/print-paths.md) (rules for authoring custom material cards) · [`STUDY.md`](STUDY.md) · [`media/trials.csv`](media/trials.csv) · [`media/finalists.json`](media/finalists.json).
* **Model boundary:** This is a comparative linear-elastic orthotropic proxy built from mixed-source dense-coupon data. It does not certify interlayer weld strength, creep, fatigue, impact survival, or heat deflection without physical testing.

## Try it in Codex

Clone into your personal skills folder (or extract the portable `3d-print-optimiser.zip` there). If the folder already exists, preserve your changes before updating. Public repository — clone with git or gh, or download the zip directly.

```sh
mkdir -p ~/.agents/skills
git clone https://github.com/MiddleDistances/3d-print-optimiser.git ~/.agents/skills/3d-print-optimiser
# or with GitHub CLI:
gh repo clone MiddleDistances/3d-print-optimiser ~/.agents/skills/3d-print-optimiser
```

Start a fresh Codex session and call `$3d-print-optimiser`. Browse the [live showcase & HD videos](https://middledistances.github.io/3d-print-optimiser/) online, or open `media/explorer.html` offline from your local clone.

**Validated setup** · Bambu Lab P2S, standard 0.4 mm nozzle, Bambu PLA Basic (single-filament bare STLs; single- and multi-filament/multicolour `.3mf` projects where all slots are PLA Basic), Textured PEI and local Bambu Studio. Tested on macOS. An existing project's effective settings take priority. For a bare STL, the importer resolves your saved Studio presets. Verify the loaded spool, nozzle and bed separately.

```sh
S="$HOME/.agents/skills/3d-print-optimiser/scripts"
G="$S/gates"

# 1. Verify Python, Bambu Studio, and solver capabilities (no credentials logged)
python3 -B "$G/defaults.py" --doctor

# 2. Check printed fit allowances or generate a 15-minute stepped fit coupon
python3 -B "$S/fit.py" design bearing 608 --fit snug --material PLA
python3 -B "$S/fit.py" coupon fit-608.stl --nominal 22.0 --kind bore

# 3. Create a control from a trusted, oriented STL and run Gate 1 slicing + printability
python3 -B "$G/defaults.py" --stl bracket.stl --out control.3mf
python3 -B "$G/bambu.py" control.3mf --cache .slice-cache --gcode-stats --printability
```

**What you need per level** (no printer login is needed for local slicing):

* **Level 1 (orientation, fit & coupons, G-code printability, slicing):** Python 3.11+ standard library and local Bambu Studio.
* **Level 2–3 (four-gate FEA, CAD redesign & assembly search):** NumPy and SciPy for the bundled orthotropic C3D8 solver (optional SuiteSparse `fast.c` for large grids), plus CadQuery, build123d, or trimesh and a project-specific adapter for editable CAD/assembly variants. Supply realistic loads and restraints before drawing a stiffness conclusion.
* **Optional legacy solid FEA & CFD:** External CalculiX `ccx` + Gmsh for `static_twist.py`, `stress_view.py`, `relieve.py`, and `simulate.py`; OpenFOAM for `simulate.py --airflow` (`airflow.py`).

<details>
<summary>See a real run on a smaller part</summary>

![Replay of a local coupon comparison with two wall counts](media/run.gif)

This is a condensed replay of recorded CLI results, separate from the car study. A standalone coupon went from two to four walls under a sample 1 N bending load. The finer model predicted 0.1091 versus 0.0916 mm displacement. The comparison used one slice per plate, so it gives no timing spread. The [command guide](references/four-gates.md) explains how to define loads for your part.

</details>

## Let the search methods compete

![Animated bar race of nine optimisation solvers competing on the 48-assembly Mako 611 study under an identical 12-call and 491 CPU-s budget across 30 seeds](media/solver-compete.gif)

Give a set of legal window, pocket or infill edits to [the solver comparison CLI](references/contest.md). Try a greedy walk, beam search, NSGA-II, CMA-ES, CPPN-NEAT, a reduced SIMP model, MAP-Elites and Bayesian optimisation against seeded random search. Each sees the same control and pays for every design it queries. Compare how often each finds the best screened design within a fixed number of calls and a common CPU allowance. The live adapter runs your project checks. A replay uses previously collected evidence.

Independent project. Bambu Studio runs locally and is not redistributed.

# Competing material removal searches

Use this for bounded spatial design, evolving window or pocket layouts, and solver comparisons. Keep the owner's project, dimensions, solver evidence and presets outside the skill. Use Python 3.11+ with NumPy and SciPy. No remote evaluation or printer upload.

## What can change

Choose a finite set of editable, manufacturable sites in CAD or supported slicer modifiers. Give each site a location in normalised XY coordinates and an increasing removal scale from zero to one. For a paired feature use one site and reflect both edits in the builder. Freeze mounting lands, contacts, keep-outs, tool access, bridge limits, service clearances and minimum sections. Describe which bits change CAD, shell gauge or infill. Removing an entire window can add wall time. Never infer grams from solid volume or infer a discrete shell count from nominal thickness.

List legal design vectors in a plan. ID 0 is always the all-zero control. Allow multiple intermediate levels to search graded removal. A proposal maps to a reviewed vector. Neither a neural pattern nor SIMP can introduce geometry outside this list. For broader exploration, grow or reparameterise the domain in a separate study and re-run the controls.

## Choose a policy

| Method | What chooses the next design |
|---|---|
| greedy | Best improving neighbour in the next forward shell, with restarts |
| beam | Forward expansion retaining up to three alternatives per round |
| nsga2 | Non-dominated sorting on grams and time, crowding, crossover and mutation |
| cmaes | Bounded covariance adaptation with discrete projection |
| neat | A CPPN evolves a spatial pattern and maps it to the closest unseen design |
| simp | A reduced stiffness model proposes material densities using compliance sensitivities |
| map_elites | A diversity archive indexed by geometric descriptors |
| bayes | Gaussian process and expected improvement |
| random | Seeded sampling without replacement for a baseline |

Use greedy and random as controls. For one expensive live run start small. Compare methods under the same plan, budget and seeds. A deterministic method may produce identical paths across seeds. Separate repeatability from breadth of exploration. No search proves an optimum beyond the evaluated set.

## Live mode

A trusted project adapter receives the absolute plan path, integer design ID and a fresh output directory. Run the adapter under the same Python as the CLI. For each query build that exact vector, check protected geometry, use the native slicer with the original profile and run required load cases. Write metrics.json in that directory. The simulator, slicer and machine data belong to the project. Use the [four gates](four-gates.md). Gate 1 search results are provisional. Apply Gates 2 and 3 separately before selecting a manufacturing file.

Example plan for a structural study using a project-specific motion proxy. Replace the example threshold with a justified limit. The empty physics object is for methods other than SIMP.

```json
{
  "points": [[0,0],[1,0],[0,1],[1,1]],
  "sites": [[0.2,0.5],[0.8,0.5]],
  "physics": {},
  "structural": true,
  "airflow": false,
  "checks": ["fit_ok"],
  "match": ["group"],
  "limits": {"struct_motion":{"max_ratio":1.05}}
}
```

For each row supply id, a unique evidence reference, a positive measured cpu_s (include committed subprocess work), matching group, geometry_ok, slice_ok, grams, minutes and all required checks and limits. Include structure_ok for structural runs, airflow_ok and flow limits for flow studies. Use a group covering control revision, orientation, settings, loads, units and solver versions. Verify those inputs and artifact hashes in the adapter. A false check rejects the trial. Record measured rejections with a unique evidence trail. A crashed adapter or missing evidence stops the run. Keep incomplete directories for diagnosis.

```sh
python3 -B "$S/compete.py" plan.json live01 --adapter evaluate.py --methods neat --budget 4 --seed 0
```

## Blind replay

Keep rows in exact ID order with one entry per design. Write a JSON object containing plan_sha256 (hex digest of the exact plan bytes) and rows. Check the provenance of this data independently. Never mix measured costs with estimated costs or warm and cold cache timings. Replay charges the recorded evaluation CPU on every call, including the control. The solvers get design coordinates and their own queried metrics only. This is an API boundary for trusted code.

```sh
python3 -B "$S/compete.py" plan.json replay01 --replay data.json --budget 4 --seeds 30 --methods greedy beam neat random
```

Omit --methods to compare every solver with a valid physics model. Budget must be between 2 and the smaller of 500 and the pool size. For a meaningful search keep it well below the pool size. The CLI uses a fresh directory. report.json records ordered trials, feasibility, failures, cumulative estimated CPU, planner CPU, seed, best IDs, plan and source digests. The primary ranking minimises the average of grams and minutes divided by their respective control values, subject to all checks. Use the full trace to inspect individual trade-offs.

Replay reports regret as 100 times (best feasible score found / best feasible score on the whole grid − 1). Zero means a hit. The second view clips each trace at the last affordable prefix using --cpu-cap seconds or budget × median recorded evaluation CPU by default. It retains the call ceiling. The planning charge uses process CPU and excludes lookup. This models equal allowances, not identical elapsed times. Record acquisition wall time separately. Overlapping scores, costs close to timing jitter, or changes on finer models warrant another study before switching a default.

For a specific brief set the optional plan field objective to lightest or fastest. This changes the scalar score to the mass or time ratio. NSGA-II still evolves the two separate objectives. Re-run all methods against the same objective and identify the primary test before examining outcomes.

## Reduced SIMP model

Provide physics.fixed_indices (zero-based site indices) and physics.loads (one two-component vector per site) for the reduced spring network. Use physically informed locations and a nonzero free load. For example a triangular site set could use {"fixed_indices":[0,1],"loads":[[0,0],[0,0],[0,-1]]}. This is a proposal model only. Specify real service fixtures and loads independently in the adapter. The compliance sensitivities change the proposed density field. Discrete projection can alter the field, so exclude forbidden edits in the input domain itself. Compare candidates using the same path FEA as all other methods.

To put the support and load points outside the editable domain, append them in physics.fixture_sites as normalised XY pairs. The load array and fixed_indices refer to design sites followed by these fixture sites. All fixture sites stay solid in the reduced graph. They add no decisions to the other solvers.

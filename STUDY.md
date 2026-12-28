# How the Mako 611 comparison was made

The question was how to stiffen a belt-driven RC chassis while keeping the mounting pattern and limiting extra print time. This case study concerns the central deck alone. It took multiple iterations. The prompt in the video illustrates how to request a study.

## Trace the numbers

1. [26 geometry and process combinations](media/trials.csv) were screened on a 2.5 mm grid. Lower displacement is better for the same load. The explorer minimises the jam displacement under the chosen limits, then breaks ties by print time. It does not impose strength or production criteria.
2. [Eight finalists](media/finalists.json) were rechecked on a 1.6667 mm grid with nominal and reduced elastic moduli. Compare `original__stock` with `open20_w255__shells4_w3_g8_b60`. The first 16 hexadecimal digits of each G-code digest connect the two tables.
3. Equal load divided by representative maximum displacement gives a comparative stiffness proxy. The bending gain is 7.4943 / 5.2086 − 1 = 43.9%. The twist proxy gives 1.3298 / 0.8912 − 1 = 49.2%, rounded to 49% in the README. With reduced moduli the corresponding displacements were 7.8914 vs 5.4297 mm and 1.4069 vs 0.9340 mm. The ordering held. Absolute displacement remains mesh sensitive.
4. Studio 02.09.02.62 estimated 9,136.49 and 9,450.12 seconds. The 313.63 second difference rounds to 5m 14s. Filament use rose from 122.72 to 144.88 g. Full production plates also contain other parts. Their totals cannot be inferred by adding single-part times.

## What changed

The revised floor has two 30 × 59 mm rounded windows, 20 mm rail reinforcement projecting 2.55 mm inward, four top and four bottom layers, three walls, 8% grid at 0° and 60 mm/s process bridges. The original used two walls, three layers per face, 15% grid at 45° and 50 mm/s bridges. Both used the 0.4 mm standard P2S nozzle, PLA Basic, 0.28 mm nominal layers and a 0.20 mm first layer. These changes were tested together. The gain cannot be attributed to infill reduction alone.

## What the colours mean

The rear lap was restrained at the node plane nearest the mounting surface. The symmetric blocked-wheel case assumes 0.10 N·m per motor and 5 N belt slack tension, with the front resisting the driving torque. The independent twist case applies opposite 10 N vertical forces at ±64 mm on the front lap. The displacement metric is a proxy for that specific loading, not a measured torsional spring rate.

The deck illustrations use the two matching Studio toolpaths. The layer view highlights paths at 2.72 mm. The stress animation uses a fresh solve of the archived project-specific C3D8 model on those slices. It shows element centres, a common 0–7 MPa colour scale with higher values clipped, and 5× displacement scaled linearly with load. It is a static load ramp. Timing of the animation has no physical meaning.

The historical project solver used linear deposition segments and binned in-plane orientations. The portable reader also handles planar I/J arcs. The generic runner requires a part-specific load map. Its outputs may differ from this study. This repository includes comparison data, not the vehicle CAD, printer files or the dedicated vehicle load model.

The [material card](references/pla-basic.json) uses a dense printed coupon proxy with different conditioning and borrowed shear and Poisson data. Volume errors were −0.12% and −0.21% on the fine grids. That checks material mapping only. Layer bonding, joint slip, impact, creep, fatigue, alignment during motion and physical print quality still need checking.

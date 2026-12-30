# Launch thread draft

[Press release and FAQ](PRFAQ.md) · [Subsystem guide](PRFAQ.md#what-runs-under-the-hood) · [Assembly study](PRFAQ.md#what-happened-in-the-mako-study)

Attach the [silent 23-second film](media/demo.mp4) to the first post. The [cover image](media/cover.png) fits GitHub's social preview. Companion technical plates and animations: [four-gate pipeline](media/four-gates-diagram.png), [STL orientation scan](media/orient-scan.gif), [Gate 1 printability](media/printability-checks.png), [fit & calibration coupons](media/fit-and-coupons.png), [nozzle-multiple wall gauges](media/wall-gauges.png), [bead & bed-seating micro-physics](media/bead-physics.mp4), [8-trap visual reel](media/traps-reel.mp4), [silent support parity](media/trap-support-parity.png), [opposite part physics](media/trap-opposite-physics.png), [split flexure vs. shear](media/trap-split-flexure.png), [0.20 mm standoff & L1→L2 daylight](media/trap-standoff-daylight.png), [mixed-scale plates & crossing infill](media/trap-mixed-plates.png), [swept assembly checks](media/assembly-sweeps.png), [real component cutaways](media/component-cutaway.gif), [multi-part build showcase](media/component-showcase.png), and [9-solver race](media/solver-compete.gif). The separate [terminal replay](media/run.gif) shows a smaller test piece.

## 1

I cut the infill on an RC car deck from 15% to 8% and made the holes bigger.

The revised deck was 44% stiffer in simulation.

The catch? It used 22 g MORE plastic.

Here’s what happened when I let Codex read the paths my 3D printer would actually follow. 🧵

## 2

I gave those extra grams a job.

Three walls. Four layers on each face. Taller ribs along the rails.

The deck moved 5.21 mm under the same simulated load that moved the original 7.49 mm. Bambu Studio estimated another 5 minutes and 14 seconds to print it.

[Attach the path reveal](media/extrusion.gif)

## 3

Then I tried the same low-infill trick on the bearing towers.

It backfired.

Those walls need the core to transfer shear. Four walls and 25% infill worked better there. Same printer, same plastic, different job.

[Attach the trade-off plot](media/race.gif)

## 4

The part I’m watching most closely is the joint.

Even as overall movement fell, the deck’s 99th-percentile layer-opening stress went UP 15%.

A stiffer model can still split. Physical testing is next.

[Attach the stress comparison](media/deformation.gif)

## 5

I turned the workflow into a Codex skill.

It reads your saved Bambu Studio settings, compares real slices, checks the structural model twice and audits the final plate.

Try the 26-trial explorer without a printer.

https://github.com/MiddleDistances/3d-print-optimiser

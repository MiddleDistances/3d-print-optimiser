# Independent geometry review

Start with the job the part must do. A simpler original can win. If only a screenshot is available, identify visible risks and request the specific missing view or measurement needed to decide. Never infer a clearance from perspective.

## Give each reviewer the same starting point

Share the original revision, assembly views or sections, critical interfaces, load directions, motion and service sequence, constraints and known failures. Include the actual nozzle, material, orientation, layer height, line widths and measured fit history when available. Label unknowns. Keep private geometry inside the authorised workspace.

When the user requests a swarm and delegation is allowed, give each relevant reviewer the following prompt independently. With no delegation, apply the lenses yourself and explicitly report a single review.

> Inspect the supplied model and its mating parts from your assigned perspective. First identify a specific failure or unnecessary operation. Propose up to two local geometry changes, including deletion where useful. For each, identify the exact face or section, direction of motion or load, critical dimension, likely benefit, new failure mode and cheapest test that could reject it. Mark dimensions as measured, nominal or proposed. Include a view or mark-up if available. Say what you would leave alone. Review only.

1. **Location and fit.** Which surfaces actually locate the part? Which merely clamp it? Look for rocking, duplicate constraints, debris and tolerance buildup. Consider relieved faces, separated contact pads or a round pilot paired with a slot.
2. **Retention and service.** Trace each loose part from insertion through use, power loss and removal. Can a pin escape, a spring eject or a tool become trapped? Consider a captive channel, shoulder, removable stop or visible engagement mark. Explain what retains the retainer itself.
3. **Printing and strength.** Inspect the smallest lands, thin lips, unsupported roofs, trapped supports, seam placement and weak layer directions. Consider flared entries, local bevels, printable roofs and radiused roots. Check whether a recess removes a critical load path.

## Challenge the shortlist

![A bevel clears the offset steel button while preserving the face retaining the magnet](../assets/geometry-lip.svg)

Have a separate skeptic, when permitted, inspect the strongest proposals against the unchanged control. Try simultaneous errors, reversed loads, wear, interrupted assembly and the entire insertion path. Identify the first failure boundary and any new constraint introduced by combining ideas.

For example, a bevel on the approach side of a retaining lip might clear an offset button. Leave the loaded face intact. Sweep the button at increasing offsets in both directions, check retained overlap and inspect the narrowest sliced lip. Report the last clear and first interfering samples. Clearance there alone says nothing about the rest of the dock.

## Return one decision

Rank at most three changes by failure avoided, evidence, added parts and operations. Show the exact location, proposed change, trade-off and next test. Include the best rejected idea and why. Distinguish a proposal, a CAD check, a sliced toolpath and a measured result. If the control wins, explain why.

For review only, stop here. When implementation is requested, preserve the original and isolate each change before combining winners. Use [assembly checks](assembly-search.md), [printed fits](fit.md) and [the four gates](four-gates.md) as applicable. Check the active profile with `fit.py wall-gauges`, then inspect actual extrusion paths across critical layers. A nominal nozzle diameter cannot establish dimensional accuracy. If fit data is missing, specify a small coupon in the intended orientation. Never send a print.

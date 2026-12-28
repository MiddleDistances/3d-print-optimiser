# Manufacturing hypotheses to test

These are accumulated slice and elastic-model findings from a 0.4 mm standard P2S with Bambu PLA Basic. No historical percentages are guaranteed on another job. Use the local control, actual layer schedule, measured dimensions and current constraints. Preserve the original process first. Evaluate a matched change before combining levers.

## Put material on the load path

- On a thin sandwich floor, try moving sparse infill into top and bottom skins. Test four and five layers, three walls and about 8% grid against stock. In a 5 mm floor, the four-skin reinforced open-window combination gave roughly 44% greater inverse jam displacement and 49% greater inverse twist displacement, with added time and weight. The P99 layer-opening stress increased. Check layer separation separately.
- For tall bearing towers, cradles and loaded cantilevers the core transfers shear. Dropping to 8% worsened displacement even with extra walls. Compare four walls and 25% grid against stock and four walls alone. The exact exported 0° and 60 mm/s combination differed from a stock-angle 25% sweep. Always simulate the exported recipe.
- Try taller ribs before thickening every wall. Compare equal-thickness unribbed and matched-rib controls. Localise ribs at rail roots, add fillets and preserve fastener lands, load continuity, tools, moving gaps and belt clearance. Check stress where ribs terminate. Inspect actual perimeter count through narrow widths.
- Large rounded windows or shallow scalloped pockets can remove core and add perimeter paths. Small holes often add wall time for little mass saved. Compare full void, partial skin, cross web and uninterrupted control. Avoid support traps. Check bridge anchorage, sealed surfaces and the first skin over sparse infill.
- The optional pipeline.recipes_for helper provides historical trials for flat_panel and cantilever_3d only at 0.28 mm nominal layers. Recompute skin thickness for the current profile. At 0.20 mm first layer plus 0.28 mm subsequent layers, four bottom layers total 1.04 mm. Setting a 1.12 mm minimum can create an unintended fifth layer. Inspect path counts.

## Optimise operations and interactions

- A nominal flow ceiling in mm/s is volumetric limit divided by bead area. For width w and height h, approximate area as h × (w − h × (1 − π/4)). At 21 mm³/s, 0.45 mm width and 0.28 mm height the estimate is 192.4 mm/s. Confirm on the G-code. The commanded feed is an upper bound on motion. Short moves, acceleration and cooling matter.
- A 20% speed increase saved only about 40 seconds on a long deck. Arachne saved about 41 seconds and 0.8 g. Increasing process bridge speed from 50 to 65 saved about 4m44s. Changing filament bridge speed alone left commands unchanged. Test 60 as an intermediate trial when justified, inspect sag and fit, and keep flow and thermal limits intact.
- Compare grid angle with wall count. In one trial 0° cost 17 minutes with two walls yet saved almost six minutes with three. Inspect travel, solid infill, bridges and support costs. A global speed sweep alone misses these effects.
- Lower layer height and gyroid cost roughly 31 and 19 extra minutes respectively on that deck for small stiffness gains. Automatic trees cost about 27 extra minutes on two cradles. Reconsider when finish, support access, loading or geometry changes. Try self-supporting geometry before another support recipe.
- For overnight work distinguish hands-on time and available machine window. Prefer meaningful stiffness gains within the time budget when appropriate. Count plate overhead once. Screen isolated objects cheaply, then re-evaluate the complete layout. Small time wins inside repeat variation are inconclusive.

## Preserve the recipe

Imported defaults may have supports disabled. Review overhangs first. A historical plate lost 18.18 g of supports and about 42 minutes in Studio because enable_support and support_type were missing from different_settings_to_system[0]. Preserve both flags on patched copies, alongside all intentional preset overrides. Recheck enabled supports, local walls, angles, shell minima and bridge feeds. Studio GUI parity is separate from CLI execution and physical behaviour. Record independent outcomes and hashes in the current project.

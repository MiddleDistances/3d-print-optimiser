# Knocks, overhangs and handling shocks

For an exposed part, check whether a protruding corner, handle, grille, fitted motor or fan can be snagged or hit. Assess the installation in its transport state. A removable accessory may be absent or separately braced in transit. Distinguish a direct strike on one contact patch from base acceleration acting on each attached mass. Protect actual interfaces and screw access. Use measured load histories when available and explicitly label trial magnitudes and durations. No default drop rating or assumed safe load.

## First calculation

Use installed xyz in mm and a declared fixing reference. For a symmetric pattern, start at the centroid of the centres of the engaged mounting areas with equal weight per support. Check plausible pivot edges, fastener pairs and any lift-off separately. Choose reachable contact points on the real assembly, accounting for fillets and obstacles. Use vertices of an installed mesh to shortlist points if necessary. An arbitrary bounding-box corner may not exist.

    "$PY" "$S/knock.py" handling.json moments.json

Plan fields follow this example. Values are illustrative.

    {
      "origin_mm": [0,0,0],
      "contacts_mm": {"rim": [55,140,80], "lip": [58,70,100]},
      "forces_N": {"side": [-10,0,0], "push": [0,0,-10]},
      "bodies": [{"kg": 0.2, "com_mm": [0,120,35]}, {"kg": 0.15, "com_mm": [0,45,40]}],
      "base_acceleration_g": {"up": [0,5,0], "fore": [0,0,5]}
    }

The script ranks candidate contacts by perpendicular lever per force. Check that each force is physically possible at its chosen location. The longest radius gives the maximum lever only for a force perpendicular to it. Check the complete direction range and the direction of greatest compliance. Report M = r × F about the declared reference in N·m. This moment is for the fixing group. Bolt preload, contact stiffness and spacing determine individual fastener demands.

For the rigid steady equivalent, inertial force is minus mass times base acceleration. Include the part and every attached mass. Exclude supports, purge and temporary hardware. Keep gravity separate unless comparing combined loads. For FEA distribute self-inertia through the mesh and apply a payload through its contact pads, preserving both force and moment at the actual offset. Use a finite patch for a local knock. Distinguish payload transfer from local crushing or damage. Avoid singular point loads. Test multiple directions and check equilibrium.

## Short events

A steady-equivalent calculation alone cannot predict shock amplification. Use a separate transient solve or validated linear reduced model. Use time histories with explicit units and duration. Vary pulse duration and damping. Report relative travel, load transfer to the fixtures, time of local stress evaluation and whether a map is a snapshot or a time envelope. Do not infer a contact pulse, drop height, allowable load or shipping qualification from static moments. For opening contacts, large slip, high strain, fracture or package drops use appropriate contact and material models and tests.

For an initially resting linear model with a half-sine input, scripts/knock.py exposes half_sine(t, omega, T, dam). Inputs are sample times in seconds, a vector of positive natural angular frequencies in rad/s, duration in seconds, and an underdamped modal damping ratio. Multiply each column by its signed modal static response to the peak input. Use rate=True for the derivative. Reconstruct the full displacement and stress tensor fields before calculating invariants. This function requires an independent model of mass, stiffness, mode shapes and applied loads. Check force and moment balance, mesh, time-step and mode convergence. The static viewer cannot turn a steady stress map into transient data.

For automatic iteration add relevant handling cases and limits for every candidate and its reference. Never transfer a previous part’s dynamic response or turn a screening result into an automatic material-strength pass. If a hotspot is sensitive to mesh, inspect nearby structural transitions and compare fillets, short gussets or bracing with matched controls before adding mass everywhere.

# Tolerance, fit engineering, and calibration coupons

Keep **nominal hardware geometry** separate from **printed CAD allowances**. A 22.00 mm CAD bore for a 608 bearing passes nominal CAD interference checks and still fails to assemble after FDM printing.

Baseline allowances live in `references/fit-allowances.json` for a 0.4 mm nozzle on Bambu PLA Basic, with adjustments for material (`PLA`, `PETG`, `ABS`, `ASA`, `TPU`), orientation (`vertical` XY circular layers vs `horizontal` Z-sagging bores), and nozzle diameter.

## Commands

Recommend a printed dimension (checking `print-history.jsonl` for observed overrides when supplied; add `--segments N` for polygonalized CAD/STL circles to apply Nophead polyhole correction `D / cos(π / N)`):

```sh
python3 -B "$S/fit.py" design bearing 608 --fit snug --orientation vertical --material PLA --history print-history.jsonl
python3 -B "$S/fit.py" design fastener M3 --fit clearance --segments 16
python3 -B "$S/fit.py" design insert M3
```

Audit an existing CAD dimension before slicing (flags `fail_nominal_equals_cad` when printed allowance was forgotten; pass `--segments N` if your mesh uses coarse faceted holes):

```sh
python3 -B "$S/fit.py" check 22.0 bearing 608 --fit snug
python3 -B "$S/fit.py" check 3.4 fastener M3 --fit clearance --segments 16
```

Generate a 15-minute watertight stepped fit coupon (pure stdlib binary STL + `.coupon.json` step map) when switching filament, nozzle, or critical bearing fit:

```sh
python3 -B "$S/fit.py" coupon fit-608.stl --nominal 22.0 --kind bore
```

## Recording observed fits

After test-fitting a coupon or printed part, append the winning offset to `print-history.jsonl` so future runs use `basis: "observed_history"` instead of defaults:

```sh
python3 -B "$S/history.py" append print-history.jsonl \
  --json '{"printer":"Bambu Lab P2S 0.4 nozzle","nozzle_mm":0.4,"filament":"Bambu PLA Basic @BBL P2S","fit":{"bearing:608:snug":0.18}}'
```

## Practical FDM rules

- Add the recommended elephant-foot chamfer (0.4 mm PLA) on bed-contacting bore rims and mating edges.
- Prefer teardrop (45° roof) or flat-top profiles for horizontal bores when orientation cannot change.
- For faceted STL/OpenSCAD holes, pass `--segments N` to `fit.py design`/`check` so the chordal inward shrink of an `N`-sided polygon is compensated via Nophead's polyhole formula `D_poly = D_printed / cos(π / N)` (reported with `pre_polyhole_mm` and `polyhole_extra_mm`).
- Never rely solely on a plastic press fit to retain a loaded bearing in PLA; include an axial shoulder, flange, or mechanical retainer.

"""Reusable FDM candidate search helpers. All dimensions and limits come from the current project."""

import math

FAMILIES = (
    "gauge",
    "perimeters",
    "infill",
    "layer",
    "orientation",
    "rib",
    "gusset",
    "strut",
    "local",
    "pocket",
    "graded",
    "support_free",
    "topology",
)


def designs(control, variants, excluded):
    """Emit matched controls first. Each edit is an absolute set of parameter overrides."""
    known = set(FAMILIES)
    if (
        set(variants) | set(excluded) != known
        or set(variants) & set(excluded)
        or not all(str(x).strip() for x in excluded.values())
    ):
        raise ValueError("Supply trial sets or reasons for each family")
    yield "control", dict(control)
    for key in FAMILIES:
        if key not in variants:
            continue
        if not variants[key]:
            raise ValueError("Empty " + key)
        for edit in variants[key]:
            if not edit or not edit.keys() <= control.keys():
                raise ValueError("Unknown or missing parameter")
            trial = {**control, **edit}
            if key in ("rib", "gusset", "strut", "local", "pocket", "topology"):
                if "shape" not in edit:
                    raise ValueError("Specify shape and matched control")
                yield "matched", dict(trial, shape=control["shape"])
            yield key, trial


def field_guide(centres, stresses, axis=(0, 2)):
    """Project symmetric Cauchy stress onto a design plane. Principal axes have no arrow sign."""
    import numpy as np

    c = np.asarray(centres, float)
    s = np.asarray(stresses, float)
    if (
        c.ndim != 2
        or c.shape[1] != 3
        or s.shape != (len(c), 6)
        or not len(c)
        or not np.isfinite(c).all()
        or not np.isfinite(s).all()
        or len(set(axis)) != 2
        or not set(axis) <= {0, 1, 2}
    ):
        raise ValueError("Expected xyz and xx yy zz xy xz yz")
    M = s[:, [[0, 3, 4], [3, 1, 5], [4, 5, 2]]]
    v, U = np.linalg.eigh(M[:, axis, :][:, :, axis])
    direction = U[np.arange(len(v)), :, np.argmax(abs(v), axis=1)]
    return c[:, axis], np.linalg.norm(M, axis=(1, 2)), direction


def removal_order(xy, demand, zones, protected):
    """Least stressed legal removal first. Demand contains all relevant load/mesh envelopes at the sampled points."""
    import numpy as np

    xy = np.asarray(xy)
    demand = np.asarray(demand, float)
    protected = np.asarray(protected, bool)
    if (
        demand.shape != (len(xy),)
        or protected.shape != demand.shape
        or not np.isfinite(demand).all()
        or (demand < 0).any()
    ):
        raise ValueError("Bad envelope")
    scores = []
    for key, mask in zones.items():
        mask = np.asarray(mask, bool)
        if mask.shape != demand.shape:
            raise ValueError("Wrong region")
        if mask.any() and not protected[mask].any():
            scores.append((float(demand[mask].max()), key))
    return sorted(scores)


def picks(rows, structural=False):
    """Provisional alternatives among screened candidates. Lower is better for all objectives."""
    axes = ["grams", "minutes"] + (["struct_motion"] if structural else [])
    eligible = [
        r
        for r in rows
        if r["status"] == "screened"
        and all(
            type(r["metrics"].get(k)) in (float, int) and 0 < r["metrics"][k] < math.inf
            for k in axes
        )
    ]
    if not eligible:
        return {}
    best = [min(r["metrics"][a] for r in eligible) for a in axes]

    def score(r):
        ratios = [r["metrics"][k] / v for k, v in zip(axes, best)]
        return max(ratios), sum(ratios), r["id"]

    return dict(
        lightest=min(eligible, key=lambda r: (r["metrics"]["grams"], score(r)))["id"],
        fastest=min(eligible, key=lambda r: (r["metrics"]["minutes"], score(r)))["id"],
        balanced=min(eligible, key=score)["id"],
        objectives=axes,
        review_only=True,
    )


def optimise_topology(control, assess, eligible_zones, remove, budget, minimum_gain=0):
    """Bounded discrete removal. Callbacks return new CAD, fresh evidence and current ordered zone IDs."""
    if not 1 <= budget <= 500 or not 0 <= minimum_gain < 1:
        raise ValueError("Invalid search bounds")

    def screen(part):
        record = assess(part)
        if (
            not isinstance(record, dict)
            or not record.get("evidence")
            or type(record.get("feasible")) is not bool
        ):
            raise ValueError("Missing screen evidence")
        if record["feasible"] and not 0 < record["cost"] < math.inf:
            raise ValueError("Invalid cost")
        return record

    best = control
    prior = screen(best)
    if not prior["feasible"]:
        raise ValueError("Start with a feasible reference")
    ledger = [dict(zone=None, record=prior, accepted=True)]
    rejected = set()
    for _ in range(budget):
        options = [k for k in eligible_zones(best, prior) if k not in rejected]
        if not options:
            break
        k = options[0]
        trial = remove(best, k)
        if trial is best:
            raise ValueError("Return a fresh candidate")
        entry = screen(trial)
        if any(e["record"]["evidence"] == entry["evidence"] for e in ledger):
            raise ValueError("Reused candidate evidence")
        ok = entry["feasible"] and entry["cost"] < prior["cost"] * (1 - minimum_gain)
        ledger.append(dict(zone=k, record=entry, accepted=ok))
        if ok:
            best, prior = trial, entry
            rejected.clear()
        else:
            rejected.add(k)
    return best, ledger


def portable(rows, structural=False):
    """Rank native slicer exports normalised by a reviewed adapter. No vendor assumptions."""
    import csv

    result = []
    ids = set()
    profiles = set()
    for row in csv.DictReader(rows):
        name = row["id"].strip()
        if not name or name in ids or not row["comparison_group"].strip():
            raise ValueError("Missing identity or duplicate ID")
        ids.add(name)
        profiles.add(row["comparison_group"])
        m = {
            k: float(row[k])
            for k in ["minutes", "grams"] + (["struct_motion"] if structural else [])
        }
        if not all(0 < v < math.inf for v in m.values()):
            raise ValueError("Invalid metrics")
        ok = (
            row["checks"] == "pass"
            and bool(row["evidence"].strip())
            and (not structural or row.get("structural_checks") == "pass")
        )
        result.append(dict(id=name, status="screened" if ok else "rejected", metrics=m))
    if len(profiles) != 1:
        raise ValueError(
            "Use one comparable printer, material, quantity and slicer version per file"
        )
    return picks(result, structural)


if __name__ == "__main__":
    import argparse, json

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("csv")
    p.add_argument("--structural", action="store_true")
    a = p.parse_args()
    with open(a.csv, encoding="utf-8-sig", newline="") as f:
        print(json.dumps(portable(f, a.structural), indent=2))

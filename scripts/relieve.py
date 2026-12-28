"""Bounded, site-driven search over authorised changes to an editable part. No printer calls.
Run in a new directory with an explicitly trusted local Python adapter."""

import argparse, importlib.util, json, hashlib, math, sys, csv
from pathlib import Path
from riser_fields import check


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pos(v):
    return type(v) in (int, float) and 0 < v < 1e100


def dump(p, r):
    with p.open("x") as f:
        json.dump(r, f, allow_nan=False, indent=2)


def constraints(m, p):
    issues = []
    for k, rule in p.get("limits", {}).items():
        value = m.get(k)
        if (
            type(value) not in (float, int)
            or not math.isfinite(value)
            or value < rule.get("min", -math.inf)
            or value > rule.get("max", math.inf)
        ):
            issues.append("Outside limit: " + k)
    return issues


def inspect_report(report, plan):
    m = report["metrics"]
    f = report["fields"]
    cad = report["cad"]
    check(
        all(
            m.get(k) is True
            for k in ["geometry_ok", "slice_ok", "toolpaths_ok"]
            + plan["checks"]
            + (["airflow_ok"] if plan["airflow"] else [])
        ),
        "Required check failed or missing",
    )
    check(
        all(pos(m[k]) for k in ["minutes", "grams", "volume_cm3"]),
        "Invalid print estimates",
    )
    check(
        all(m.get(k) not in (None, "") for k in plan["match"]),
        "Missing comparison metadata",
    )
    check(
        m["step_sha"] == f["step_sha"] == cad["step_sha"] and len(m["step_sha"]) == 64,
        "Mismatched STEP evidence",
    )
    check(
        set(f["cases"]) == set(plan["loads"]) and f["sites"] == plan["sites"],
        "Changed load or site list",
    )
    check(
        len(f["layer_normal"]) == 3
        and math.isclose(math.hypot(*f["layer_normal"]), 1.0, abs_tol=1e-6),
        "Invalid build axis",
    )
    check(pos(f["radius_mm"]) and pos(f["volume_mm3"]), "Invalid region size")
    for c in f["cases"].values():
        g = c["grids"]
        check(
            len(g) == 2 and g[0]["size"] > g[1]["size"] > 0 and c["hotspots"],
            "Two grids and comparable hotspots required",
        )
        for grid in g:
            check(set(grid["sites"]) == set(plan["sites"]), "Missing site")
            a = grid["metrics"]
            check(
                abs(grid["volume_mm3"] / (1000 * m["volume_cm3"]) - 1) < 0.005,
                "Mesh and CAD volume mismatch",
            )
            check(
                all(0 <= a[k] <= 0.001 for k in ["force_error", "moment_error"]),
                "Poor equilibrium",
            )
            check(
                all(pos(a[k]) for k in ("vm_p99_MPa", "vm_peak_MPa", "max_mm")),
                "Missing response metrics",
            )
            for loc in [grid["global_tail"], *grid["sites"].values()]:
                check(
                    all(
                        0 <= loc[k] < 1e100
                        for k in ["vm", "opening", "shear", "compression"]
                    ),
                    "Missing layer or stress fields",
                )


def nominate(report, plan):
    """Rank measured, persistent concentrations by local stress relative to the case P99.
    Never generate geometry from an unreviewed coordinate alone."""
    f = report["fields"]
    objective = plan.get("objective", "vm")
    targets = []
    for site in plan["edits"]:
        point = f["sites"][site]
        nearby = [
            r
            for r in report["cad"]["reentrant"]
            if r["distance_mm"][site] <= plan["reach_mm"]
        ]
        for case, c in f["cases"].items():
            for hot in c["hotspots"]:
                d = math.dist(hot["xyz"], point)
                if not hot["repeat"] or hot["at_boundary"] or d > plan["reach_mm"]:
                    continue
                score = min(
                    hot[key][objective] / grid["metrics"]["vm_p99_MPa"]
                    for key, grid in zip(["coarse", "fine"], c["grids"])
                )
                if score < plan["min_concentration"]:
                    continue
                targets.append(
                    dict(
                        objective=objective,
                        site=site,
                        case=case,
                        point=hot["xyz"],
                        score=score,
                        edge_count=len(nearby),
                        distance=d,
                    )
                )
    return sorted(
        targets, key=lambda r: (-r["score"], r["distance"], r["site"], r["case"])
    )


def compare(base, test, target, p):
    m, b = test["metrics"], base["metrics"]
    for k in p["match"]:
        check(m[k] == b[k], "Setting changed: " + k)
    f, t = base["fields"], test["fields"]
    for k in ["layer_normal", "volume_mm3", "radius_mm", "sites"]:
        check(f[k] == t[k], "Comparison region or layer axis changed")
    objective = p.get("objective", "vm")
    ratios = []
    stress = []
    warn = []
    reject = []
    movement = []
    layer = []
    for k, v in p["caps"].items():
        check(
            all(
                type(q[k]) in (float, int) and math.isfinite(q[k]) and q[k] >= 0
                for q in (m, b)
            ),
            "Invalid cap measure",
        )
        if m[k] > b[k] * (1 + v):
            reject.append(k + " above allowed increase")
    reject.extend(constraints(m, p))
    for name, c in f["cases"].items():
        other = t["cases"][name]
        check(
            c["config"] == other["config"] and c["gmsh"] == other["gmsh"],
            "Boundary condition, material or solver mesh mismatch",
        )
        for o, n in zip(c["grids"], other["grids"], strict=True):
            check(o["size"] == n["size"], "Mesh target mismatch")
            mo, mn = o["metrics"], n["metrics"]
            if name == target["case"]:
                a, z = [q["sites"][target["site"]] for q in (o, n)]
                check(a[objective] > 0, "No baseline stress at this site")
                ratios.append(z[objective] / a[objective])
                for field in ("opening", "shear"):
                    if a[field] > 0.05 * a["vm"]:
                        layer.append(z[field] / a[field])
            movement.append(mn["max_mm"] / mo["max_mm"])
            if "effective_twist_deg" in mo:
                movement.append(
                    abs(mn["effective_twist_deg"] / mo["effective_twist_deg"])
                )
            stress.append(mn["vm_p99_MPa"] / mo["vm_p99_MPa"])
            for field in ("vm", "opening", "shear", "compression"):
                before = o["global_tail"][field]
                after = n["global_tail"][field]
                if after > before * (1 + p["global_tolerance"]) + 1e-9:
                    reject.append(name + " increased whole-part " + field)
            for site, old in o["sites"].items():
                for field in ("vm", "opening", "shear"):
                    new = n["sites"][site][field]
                    if (
                        new > old[field] * (1 + p["global_tolerance"]) + 1e-9
                        and new > 0.1 * o["global_tail"]["vm"]
                    ):
                        warn.append(name + " increased " + site + " " + field)
            if mn["vm_peak_MPa"] > mo["vm_peak_MPa"] * (1 + p["peak_review"]):
                warn.append(name + " elevated point peak")
        for grid in (other, c):
            left, right = grid["grids"]
            if (
                abs(
                    left["global_tail"]["vm"] / max(right["global_tail"]["vm"], 1e-15)
                    - 1
                )
                > p["mesh_tolerance"]
            ):
                warn.append(name + " grid-sensitive high stress volume")
            for label in ("vm_p99_MPa", "max_mm"):
                if (
                    abs(left["metrics"][label] / right["metrics"][label] - 1)
                    > p["mesh_tolerance"]
                ):
                    warn.append(name + " grid-sensitive " + label)
        # A local concentration that moved off the original site warrants review.
        for indicator in ("vm", "opening", "shear"):
            old_max = max(h["fine"][indicator] for h in c["hotspots"])
            if any(
                h["repeat"]
                and h["fine"][indicator] > old_max * (1 + p["global_tolerance"]) + 1e-9
                for h in other["hotspots"]
            ):
                warn.append(name + " raised regional maximum " + indicator)
    if max(stress + movement + layer) > 1 + p["global_tolerance"]:
        reject.append("Stress, layer or displacement guard")
    if 1 - max(ratios) < p["min_gain"]:
        reject.append("Insufficient relief across both meshes")
    # Demand a gain exceeding local grid scatter, even when global convergence is good.
    for g in (f, t):
        u, vv = [
            z["sites"][target["site"]][objective]
            for z in g["cases"][target["case"]]["grids"]
        ]
        if vv <= 0 or abs(u / vv - 1) > 1 - max(ratios):
            warn.append("Local change within mesh scatter")
    return dict(
        minutes=m["minutes"],
        grams=m["grams"],
        stress_ratio=max(ratios),
        fine_ratio=ratios[1],
        worst_displacement_ratio=max(movement),
        peak_review=sorted(set(warn)),
        rejections=sorted(set(reject)),
        status="rejected" if reject else "review" if warn else "screened",
    )


def frontier(rows):
    valid = [r for r in rows if r["status"] in ("screened", "reference")]
    keys = ["stress_ratio", "minutes", "grams"]
    return [
        r["id"]
        for r in valid
        if not any(
            all(s[k] <= r[k] for k in keys) and any(s[k] < r[k] for k in keys)
            for s in valid
        )
    ]


def run(plan, adapter, out):
    check(
        plan.get("objective", "vm") in ("vm", "opening", "shear"),
        "Unknown stress objective",
    )
    known = {
        "objective",
        "checks",
        "match",
        "loads",
        "sites",
        "edits",
        "reach_mm",
        "min_concentration",
        "global_tolerance",
        "mesh_tolerance",
        "peak_review",
        "min_gain",
        "caps",
        "limits",
        "budget",
        "airflow",
        "options",
        "service",
        "edge_methods",
    }
    check(
        not set(plan) - known
        and type(plan["budget"]) is int
        and 1 <= plan["budget"] <= 100,
        "Invalid plan",
    )
    check(
        type(plan["airflow"]) is bool
        and pos(plan["reach_mm"])
        and pos(plan["min_concentration"]),
        "Missing flags or search bounds",
    )
    check(
        set(plan["edits"]) <= set(plan["sites"]) and plan["loads"],
        "Specify editable sites and loads",
    )
    check(
        all(
            0 <= plan[k] < 1
            for k in ["min_gain", "mesh_tolerance", "global_tolerance", "peak_review"]
        ),
        "Invalid thresholds",
    )
    check(
        all(
            set(x) <= {"min", "max"}
            and x
            and all(type(v) in (float, int) and math.isfinite(v) for v in x.values())
            and x.get("min", -math.inf) <= x.get("max", math.inf)
            for x in plan.get("limits", {}).values()
        ),
        "Invalid limit",
    )
    check(
        all(
            isinstance(plan.get(k, []), list)
            and all(isinstance(v, str) and v for v in plan.get(k, []))
            for k in ["checks", "match", "loads", "edge_methods", "service"]
        ),
        "Invalid names",
    )
    check(
        plan["match"]
        and plan["edits"]
        and all(isinstance(e, dict) and e for e in plan["edits"].values()),
        "Need comparison metadata and editable regions",
    )
    check(
        all(
            len(p) == 3 and all(math.isfinite(x) for x in p)
            for p in plan["sites"].values()
        ),
        "Invalid CAD coordinates",
    )
    check(
        set(plan["caps"]) >= {"minutes", "grams"}
        and all(
            type(v) in (int, float) and math.isfinite(v) and 0 <= v
            for v in plan["caps"].values()
        ),
        "Set time and material caps",
    )
    check(
        all(
            isinstance(v, list) and v and all(pos(s) for s in v)
            for e in plan["edits"].values()
            for v in e.values()
        ),
        "Use reviewed positive sizes",
    )
    check(len(set(plan["loads"])) == len(plan["loads"]), "Duplicate loads")
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "plan.json", plan)
    origin = digest(adapter)
    sys.path.insert(0, str(adapter.parent))
    spec = importlib.util.spec_from_file_location("trusted_relief", adapter)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    manifest = {
        "adapter": adapter.name,
        "sha256": origin,
        "engine_sha256": digest(Path(__file__)),
    }
    dump(out / "source.json", manifest)
    rows = []

    def evaluate(edit):
        d = out / f"v{len(rows):03}"
        d.mkdir()
        dump(d / "request.json", edit)
        check(origin == digest(adapter), "Adapter changed")
        r = module.evaluate(
            edit.copy(),
            d,
            dict(plan.get("options", {}), airflow=plan["airflow"], sites=plan["sites"]),
        )
        check(
            origin == digest(adapter)
            and digest(d / "part.step") == r["metrics"]["step_sha"],
            "Adapter or model changed",
        )
        inspect_report(r, plan)
        dump(d / "evidence.json", r)
        return r

    def log(row):
        rows.append(row)
        with (out / "ledger.jsonl").open("a") as f:
            print(json.dumps(row, allow_nan=False), file=f)
        print(
            row["id"],
            row["edit"],
            row["status"],
            row.get("stress_ratio"),
            row.get("reason", ""),
            flush=True,
        )

    base = evaluate({})
    m = base["metrics"]
    check(not constraints(m, plan), "Control outside hard limits. Review design brief.")
    baseline = dict(
        id="v000",
        edit={},
        status="reference",
        minutes=m["minutes"],
        grams=m["grams"],
        stress_ratio=1.0,
    )
    log(baseline)
    targets = nominate(base, plan)
    dump(out / "hotspots.json", targets)
    if targets:
        focus = targets[0]
        options = plan["edits"][focus["site"]]
        # One trial per family, then revisit the most effective admissible family.
        queues = {
            k: list(dict.fromkeys(a))
            for k, a in options.items()
            if focus["edge_count"] or k not in plan.get("edge_methods", ["fillet"])
        }
        while len(rows) < plan["budget"] and any(queues.values()):

            def priority(k):
                tried = [r for r in rows[1:] if r["edit"]["kind"] == k]
                if not tried:
                    return (0, 0)
                good = [r for r in tried if r["status"] == "screened"]
                return (
                    1 if good else 2,
                    min((r.get("stress_ratio", math.inf) for r in good or tried)),
                )

            k = min([k for k in queues if queues[k]], key=priority)
            request = dict(
                id=f"v{len(rows):03}",
                edit=dict(site=focus["site"], kind=k, size=queues[k].pop(0)),
            )
            try:
                report = evaluate(request["edit"])
                check(
                    report["metrics"]["step_sha"] != m["step_sha"], "No geometry change"
                )
                result = compare(base, report, focus, plan)
                if plan.get("service") and (
                    result["status"] != "rejected"
                    or plan.get("options", {}).get("verify_rejected") is True
                ):
                    # A trusted adapter can run expensive impact, thermal or other tests on finalists.
                    d = out / request["id"]
                    service = module.verify(base, report, d, plan["service"])
                    check(
                        origin == digest(adapter)
                        and digest(d / "part.step") == report["metrics"]["step_sha"]
                        and digest(out / "v000/part.step") == m["step_sha"],
                        "Control or trial changed",
                    )
                    dump(d / "service.json", service)
                    check(
                        service["step_sha"] == report["metrics"]["step_sha"]
                        and service["control_sha"] == m["step_sha"]
                        and set(service["cases"]) == set(plan["service"]),
                        "Missing or foreign service cases",
                    )
                    for label, r in service["cases"].items():
                        check(
                            r["status"] in ("passed", "review", "rejected")
                            and r.get("evidence"),
                            "Unverified service response",
                        )
                        if r["status"] == "rejected":
                            result["rejections"].append(label + " service regression")
                        if r["status"] == "review":
                            result["peak_review"].append(label + " service review")
                    result["status"] = (
                        "rejected"
                        if result["rejections"]
                        else "review"
                        if result["peak_review"]
                        else "screened"
                    )
                if result["status"] != "rejected" and (
                    m.get("print_review") or report["metrics"].get("print_review")
                ):
                    result["status"] = "review"
                    result["peak_review"].append(
                        "Review path stresses and material applicability"
                    )
                log(dict(request, **result))
            except Exception as e:
                log(
                    dict(
                        request,
                        status="error",
                        reason=type(e).__name__ + " " + str(e)[:500],
                    )
                )
    ok = not any(r["status"] == "error" for r in rows)
    front = frontier(rows)
    result = dict(
        complete=ok,
        attempts=len(rows),
        target=targets[0] if targets else None,
        frontier=front,
        status="No persistent editable hotspot"
        if not targets
        else "Comparative screening only. Inspect local peaks, unresolved service risks and the physical print.",
    )
    dump(out / "summary.json", result)
    with (out / "comparison.csv").open("x", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for r in rows for k in r))
        )
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(result))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--adapter", type=Path, required=True)
    p.add_argument("--airflow", action="store_true")
    a = p.parse_args()
    plan = json.loads(a.plan.read_text())
    if plan["airflow"] != a.airflow:
        p.error("Plan and --airflow must agree")
    run(plan, a.adapter.resolve(strict=True), a.out.resolve())

"""Bounded, feasibility-first search over reviewed design variables. No printer API."""

import argparse, concurrent.futures, csv, hashlib, importlib.util, itertools, json, math, os
from pathlib import Path
import subprocess, sys

HERE = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save(p, obj):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")
    tmp.replace(p)


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def validate(p, flow):
    known = {
        "axes",
        "baseline",
        "seeds",
        "budget",
        "patience",
        "batch",
        "timeout_s",
        "limits",
        "checks",
        "options",
        "structural",
        "airflow",
        "purpose",
        "minimum_gain",
        "match",
    }
    required = known - {"seeds", "purpose", "match", "minimum_gain", "options"}
    if not isinstance(p, dict):
        raise ValueError("Expected a plan object")
    if required - set(p):
        raise ValueError("Missing plan keys " + ", ".join(sorted(required - set(p))))
    if set(p) - known:
        raise ValueError("Unknown keys " + str(set(p) - known))
    if (
        any(type(p[k]) != bool for k in ["airflow", "structural"])
        or flow != p["airflow"]
    ):
        raise ValueError("Explicit plan flags required. --airflow must match plan")
    for k in ["match", "checks"]:
        if not isinstance(p.get(k, []), list) or not all(
            isinstance(n, str) and n for n in p.get(k, [])
        ):
            raise ValueError("Expected field names for " + k)
    if not isinstance(p.get("options", {}), dict):
        raise ValueError("options must be an object")
    a = p["axes"]
    if (
        not isinstance(a, dict)
        or not a
        or any(not k or not isinstance(v, list) for k, v in a.items())
        or math.prod(map(len, a.values())) > 50000
    ):
        raise ValueError("Use a bounded, nonempty grid of at most 50000 combinations")
    for k, v in a.items():
        if (
            not isinstance(v, list)
            or not v
            or not all(number(x) or (isinstance(x, str) and x) for x in v)
            or len(set(v)) != len(v)
        ):
            raise ValueError("Invalid values for " + k)
    if not isinstance(p.get("seeds", []), list) or type(p["budget"]) != int:
        raise ValueError("Expected a seed list and integer budget")
    if len(p.get("seeds", [])) > p["budget"] - 1:
        raise ValueError("Initial samples exceed budget")
    for x in [p["baseline"]] + p.get("seeds", []):
        if (
            not isinstance(x, dict)
            or set(x) != set(a)
            or not all(type(x[k]) != bool and x[k] in v for k, v in a.items())
        ):
            raise ValueError("Invalid seed or baseline")
    for k, top in [
        ("budget", 500),
        ("batch", 8),
        ("patience", 500),
        ("timeout_s", 86400),
    ]:
        if type(p[k]) != int or not 1 <= p[k] <= top:
            raise ValueError("Invalid " + k)
    if not isinstance(p["checks"], list) or any(
        not isinstance(k, str) for k in p["checks"]
    ):
        raise ValueError("List required for checks")
    if not isinstance(p["limits"], dict):
        raise ValueError("Limits must be an object")
    for k, r in p["limits"].items():
        if (
            not isinstance(r, dict)
            or not r
            or set(r) - {"min", "max", "max_ratio", "min_ratio"}
            or not all(number(n) for n in r.values())
        ):
            raise ValueError("Invalid range for " + k)
    if any(k.startswith("flow_") for k in p["limits"]) and not flow:
        raise ValueError("Flow metrics require airflow")
    if any(k.startswith("struct_") for k in p["limits"]) and not p["structural"]:
        raise ValueError("Structural metrics require structural checks")
    if p["structural"] and not any(k.startswith("struct_") for k in p["limits"]):
        raise ValueError("Specify structural limits")
    if flow and not any(k.startswith("flow_") for k in p["limits"]):
        raise ValueError("Specify flow limits")
    if not number(p.get("minimum_gain", 0)) or not 0 <= p.get("minimum_gain", 0) < 1:
        raise ValueError("Invalid minimum gain")


def gates(p, m, base):
    reasons = []
    checks = ["geometry_ok", "slice_ok"] + p["checks"]
    if p["structural"]:
        checks.append("structure_ok")
    if p["airflow"]:
        checks.append("airflow_ok")
    for k in checks:
        if m.get(k) is not True:
            reasons.append("missing or false " + k)
    for key in p.get("match", []):
        if key not in m or m[key] in (None, "") or m[key] != base.get(key):
            reasons.append("not comparable: " + key)
    for k in ("minutes", "grams"):
        if not number(m.get(k)) or m[k] <= 0:
            reasons.append("invalid " + k)
    for k, rule in p["limits"].items():
        if not number(m.get(k)):
            reasons.append("missing " + k)
            continue
        for op, bar in rule.items():
            if op.endswith("_ratio"):
                if not number(base.get(k)) or base[k] <= 0:
                    reasons.append("invalid reference " + k)
                    continue
                bar *= base[k]
            if (op.startswith("max") and m[k] > bar) or (
                op.startswith("min") and m[k] < bar
            ):
                reasons.append(f"{k} {m[k]:.7g} outside {op} bound {bar:.7g}")
    return reasons


def frontier(rows):
    ok = [r for r in rows if r["status"] == "screened"]
    return [
        r
        for r in ok
        if not any(
            all(s["metrics"][k] <= r["metrics"][k] for k in ["minutes", "grams"])
            and any(s["metrics"][k] < r["metrics"][k] for k in ["minutes", "grams"])
            for s in ok
        )
    ]


def pick(p, rows, n):
    """Poll near feasible trade-offs and bisect failed directions. Reserve diversity slots."""
    axes = p["axes"]
    names = list(axes)

    def coord(x):
        return tuple(v.index(x[k]) for k, v in axes.items())

    def dist(x, y):
        return sum(
            ((i - j) / max(1, len(v) - 1)) ** 2 for i, j, v in zip(x, y, axes.values())
        )

    seen = {coord(r["params"]) for r in rows}
    pool = set(itertools.product(*(range(len(v)) for v in axes.values()))) - seen
    chosen = []

    def add(x, why):
        if x in pool and len(chosen) < n:
            pool.remove(x)
            seen.add(x)
            chosen.append(
                (dict(zip(names, [v[i] for v, i in zip(axes.values(), x)])), why)
            )

    for seed in p.get("seeds", []):
        add(coord(seed), "specified initial sample")
    good = frontier(rows)
    base = rows[0]["metrics"]

    def ratio(r):
        return sum(r["metrics"][k] / base[k] for k in ("minutes", "grams"))

    good.sort(key=ratio)
    bad = sorted(
        [
            r
            for r in rows
            if r["status"] == "rejected"
            and all(
                number(r["metrics"].get(k)) and r["metrics"][k] > 0
                for k in ("minutes", "grams")
            )
        ],
        key=ratio,
    )
    for b in bad:
        if ratio(b) >= ratio(good[0]) or len(chosen) >= max(1, n // 2):
            break
        x = coord(b["params"])
        a = min(good, key=lambda r: dist(x, coord(r["params"])))
        y = coord(a["params"])
        mid = tuple((i + j + (j > i)) // 2 for i, j in zip(x, y))
        add(mid, "between " + b["id"] + " and " + a["id"])
    for a in good:
        if not pool or len(chosen) >= max(1, n - 1):
            break
        center = coord(a["params"])
        near = [x for x in pool if sum(abs(i - j) for i, j in zip(x, center)) == 1]
        if near:
            add(
                max(near, key=lambda x: (sum(dist(x, s) for s in seen), x)),
                "one step from " + a["id"],
            )
    while pool and len(chosen) < n:
        add(
            max(pool, key=lambda x: (min(dist(x, s) for s in seen), x)),
            "explore unsampled region",
        )
    return chosen


def worker(adapter, folder):
    # The operator explicitly selects the trusted code. Plans contain data only.
    sys.path.insert(0, str(adapter.parent))
    spec = importlib.util.spec_from_file_location("design_evaluator", adapter)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    r = json.loads((folder / "request.json").read_text())
    data = mod.evaluate(r["params"], folder, r["options"])
    if not isinstance(data, dict):
        raise ValueError("Expected metrics object")
    save(folder / "metrics.json", data)


def run(plan, adapter, out, flow):
    p = json.loads(plan.read_text())
    validate(p, flow)
    out.mkdir(parents=True, exist_ok=False)
    save(out / "plan.json", p)
    origin = sha(adapter)
    if not __debug__:
        raise ValueError("Run with assertions enabled")
    save(
        out / "source.json",
        dict(
            adapter=adapter.name,
            sha256=origin,
            engine_sha256=sha(Path(__file__)),
            plan_sha256=sha(plan),
        ),
    )
    rows = []
    round_id = 0
    stalled = 0
    stop = "budget"

    def trial(item):
        num, (params, why) = item
        d = out / f"v{num:03}"
        d.mkdir()
        options = dict(
            p.get("options", {}),
            scripts=str(HERE),
            baseline=num == 0,
            structural=p["structural"],
            airflow=flow,
        )
        save(d / "request.json", dict(params=params, options=options))
        r = dict(
            id=d.name,
            round=round_id,
            params=params,
            why=why,
            metrics={},
            status="error",
            reasons=[],
        )
        try:
            if sha(adapter) != origin:
                raise ValueError("Adapter changed during the search")
            with (d / "evaluation.log").open("x") as log:
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "_worker",
                        str(adapter),
                        str(d),
                    ],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    cwd=d,
                )
                try:
                    code = proc.wait(timeout=p["timeout_s"])
                except subprocess.TimeoutExpired:
                    if os.name == "posix":
                        os.killpg(proc.pid, 9)
                    else:
                        proc.kill()
                    proc.wait()
                    raise
            if code:
                raise RuntimeError(f"Adapter exit {code}, see {d.name}/evaluation.log")
            if sha(adapter) != origin:
                raise ValueError("Adapter changed during evaluation")
            m = json.loads((d / "metrics.json").read_text())
            if not isinstance(m, dict):
                raise ValueError("Expected an object")
            json.dumps(m, allow_nan=False)
            r["metrics"] = m
            r["reasons"] = gates(p, m, rows[0]["metrics"] if rows else m)
            r["status"] = "rejected" if r["reasons"] else "screened"
            r["evidence_sha256"] = sha(d / "metrics.json")
        except Exception as e:
            r["reasons"] = [str(e)]
        save(d / "decision.json", r)
        print(
            r["id"],
            params,
            r["status"],
            r["metrics"].get("minutes"),
            r["metrics"].get("grams"),
            r["reasons"][:2],
            flush=True,
        )
        return r

    while len(rows) < p["budget"]:
        old = frontier(rows)
        candidates = (
            pick(p, rows, min(p["batch"], p["budget"] - len(rows)))
            if rows
            else [(p["baseline"], "reference")]
        )
        if not candidates:
            stop = "grid exhausted"
            break
        with concurrent.futures.ThreadPoolExecutor(len(candidates)) as pool:
            batch = list(pool.map(trial, enumerate(candidates, len(rows))))
        rows.extend(batch)
        with (out / "ledger.jsonl").open("a") as f:
            for r in batch:
                print(json.dumps(r, allow_nan=False), file=f)
        if rows[0]["status"] != "screened":
            stop = "invalid baseline"
            break
        front = frontier(rows)
        stalled = (
            0
            if any(
                r in batch
                for r in front
                if not any(
                    all(
                        r["metrics"][k] == s["metrics"][k] for k in ("grams", "minutes")
                    )
                    for s in old
                )
            )
            else stalled + 1
        )
        if all(r["status"] == "error" for r in batch):
            stop = "evaluation failure"
            break
        if stalled >= p["patience"]:
            stop = "no frontier change"
            break
        round_id += 1
    front = frontier(rows)
    base = rows[0]["metrics"]

    def win(r):
        if p["structural"] and (
            base.get("print_review") or r["metrics"].get("print_review")
        ):
            return False
        return all(r["metrics"][k] <= base[k] for k in ["minutes", "grams"]) and any(
            r["metrics"][k] < base[k] * (1 - p.get("minimum_gain", 0))
            for k in ["minutes", "grams"]
        )

    complete = (
        not any(r["status"] == "error" for r in rows)
        and rows[0]["status"] == "screened"
    )
    from lightweight import picks
    summary = dict(
        provisional_choices=picks(rows,p["structural"]) if complete else {},
        stop=stop,
        complete=complete,
        attempted=len(rows),
        screened=sum(r["status"] == "screened" for r in rows),
        frontier=[r["id"] for r in front],
        better_than_baseline=[r["id"] for r in front if complete and win(r)],
        strength_verified=False,
        print_review=bool(base.get("print_review")),
        physical_validation="not performed",
    )
    save(out / "summary.json", summary)
    keys = sorted(
        {
            k
            for r in rows
            for k, v in r["metrics"].items()
            if not isinstance(v, (dict, list))
        }
    )
    with (out / "comparison.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "round", "status", "why", *p["axes"], *keys, "reasons"])
        for r in rows:
            w.writerow(
                [
                    r["id"],
                    r["round"],
                    r["status"],
                    r["why"],
                    *[r["params"][k] for k in p["axes"]],
                    *[r["metrics"].get(k) for k in keys],
                    " | ".join(r["reasons"]),
                ]
            )
    print(json.dumps(summary), flush=True)
    if stop in ("invalid baseline", "evaluation failure") or any(
        r["status"] == "error" for r in rows
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    if sys.argv[1:2] == ["_worker"]:
        worker(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("plan", type=Path)
        parser.add_argument("out", type=Path)
        parser.add_argument(
            "--adapter",
            type=Path,
            required=True,
            help="Explicit trusted Python evaluator, never from an unreviewed project",
        )
        parser.add_argument("--airflow", action="store_true")
        a = parser.parse_args()
        run(
            a.plan.resolve(), a.adapter.resolve(strict=True), a.out.resolve(), a.airflow
        )

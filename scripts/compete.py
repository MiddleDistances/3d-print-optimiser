"""Run a trusted live project evaluator or replay a complete frozen study."""

import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys

from contest.engine import check, classify, run, best, number
from contest.local import greedy, beam, random_search
from contest.evolve import neat, nsga2
from contest.challengers import cmaes, map_elites, bayes
from contest.density import simp

SOLVERS = dict(
    greedy=greedy,
    beam=beam,
    nsga2=nsga2,
    cmaes=cmaes,
    neat=neat,
    simp=simp,
    map_elites=map_elites,
    bayes=bayes,
    random=random_search,
)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, allow_nan=False, indent=2) + "\n")


def validate_row(row, i):
    if (
        not isinstance(row, dict)
        or row.get("id") != i
        or type(row["id"]) is not int
        or not isinstance(row.get("evidence"), str)
        or not row["evidence"].strip()
        or not number(row.get("cpu_s"))
        or row["cpu_s"] <= 0
    ):
        raise ValueError(f"Expected indexed evidence and positive CPU cost for row {i}")
    json.dumps(row, allow_nan=False)
    return row


def replay(plan, rows, methods, budget, seeds, cap=None):
    check(plan, budget)
    if len(rows) != len(plan["points"]):
        raise ValueError("Incomplete grid")
    for i, r in enumerate(rows):
        validate_row(r, i)
    if len(set(r["evidence"] for r in rows)) != len(rows):
        raise ValueError("Duplicate evidence")
    if cap is None:
        cap = budget * statistics.median(r["cpu_s"] for r in rows)
    if not number(cap) or cap <= rows[0]["cpu_s"]:
        raise ValueError("CPU allowance must cover the control and planner")
    runs = []
    for seed in seeds:
        for method in methods:
            trial = run(plan, rows.__getitem__, SOLVERS[method], seed, budget)
            spent = 0.0
            prefix = []
            for e in trial["trace"]:
                spent += rows[e["id"]]["cpu_s"]
                e["charged_s"] = spent + e["planner_cpu_s"]
                if e["charged_s"] <= cap:
                    prefix.append(e)
            if not prefix:
                raise ValueError("Unaffordable baseline")
            trial.update(
                method=method, cpu_calls=len(prefix), cpu_best=best(prefix)["id"]
            )
            runs.append(trial)
    # Oracle scores are only computed after all solver traces are frozen.
    scores = [dict(id=i, **classify(plan, row, rows[0])) for i, row in enumerate(rows)]
    target = best(scores)
    summary = {}
    for name in methods:
        group = [r for r in runs if r["method"] == name]

        def stats(field):
            regret = [
                100 * (scores[r[field]]["score"] / target["score"] - 1) for r in group
            ]
            return dict(
                hits=sum(x == 0 for x in regret),
                mean_regret_pct=statistics.mean(regret),
                median_regret_pct=statistics.median(regret),
                worst_regret_pct=max(regret),
            )

        summary[name] = dict(
            fixed=stats("best"),
            cpu=stats("cpu_best"),
            mean_cpu_calls=statistics.mean(r["cpu_calls"] for r in group),
            mean_planner_s=statistics.mean(
                r["trace"][-1]["planner_cpu_s"] for r in group
            ),
        )
    return dict(
        budget=budget,
        cpu_cap_s=cap,
        oracle=target["id"],
        scores=scores,
        summary=summary,
        runs=runs,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", type=Path)
    p.add_argument("out", type=Path)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--adapter", type=Path)
    p.add_argument("--budget", required=True, type=int)
    p.add_argument("--methods", nargs="+", choices=SOLVERS)
    p.add_argument("--seeds", type=int, default=1)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--cpu-cap", type=float)
    p.add_argument("--timeout", type=int, default=600)
    a = p.parse_args()
    plan = json.loads(a.plan.read_text())
    check(plan, a.budget)
    methods = a.methods or list(SOLVERS)
    if (
        len(set(methods)) != len(methods)
        or not 1 <= a.seeds <= 1000
        or a.seed < 0
        or a.timeout < 1
    ):
        p.error("Check seed range, timeout and duplicate methods")
    if a.adapter and (len(methods) != 1 or a.seeds != 1 or a.cpu_cap is not None):
        p.error("Live mode needs one method, one seed and a call budget")
    a.out.mkdir(parents=True, exist_ok=False)
    fingerprint = digest(a.plan)
    source = digest(a.replay or a.adapter)
    if a.replay:
        data = json.loads(a.replay.read_text())
        if data["plan_sha256"] != fingerprint:
            raise ValueError("Plan mismatch")
        result = replay(
            plan,
            data["rows"],
            methods,
            a.budget,
            range(a.seed, a.seed + a.seeds),
            a.cpu_cap,
        )
    else:
        seen = set()

        def lookup(i):
            folder = (a.out / str(i)).resolve()
            folder.mkdir()
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(a.adapter.resolve()),
                    str(a.plan.resolve()),
                    str(i),
                    str(folder),
                ],
                check=True,
                timeout=a.timeout,
            )
            row = validate_row(json.loads((folder / "metrics.json").read_text()), i)
            if row["evidence"] in seen:
                raise ValueError("Duplicate evidence")
            seen.add(row["evidence"])
            return row

        result = run(plan, lookup, SOLVERS[methods[0]], a.seed, a.budget)
        result.update(method=methods[0], budget=a.budget)
    if digest(a.plan) != fingerprint or digest(a.replay or a.adapter) != source:
        raise ValueError("Input changed during run")
    result.update(plan_sha256=fingerprint, source_sha256=source)
    save(a.out / "report.json", result)
    print(json.dumps(result.get("summary", result.get("best")), indent=2))


if __name__ == "__main__":
    main()

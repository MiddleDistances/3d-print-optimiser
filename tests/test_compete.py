"""Offline checks of budget, outcome visibility, live dispatch and constraints."""

from pathlib import Path
import hashlib
import itertools
import json
import subprocess
import sys
import tempfile
import unittest

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(S))
import compete  # noqa: E402
from contest.engine import Context, run  # noqa: E402


def example():
    pts = list(map(list, itertools.product([0, 1], repeat=5)))
    plan = dict(
        points=pts,
        sites=[[0, 0], [0.25, 0], [0.5, 0.5], [0.75, 0.5], [1, 1]],
        physics=dict(
            fixture_sites=[[0.2, 0.05], [0.8, 0.05], [0.9, 0.95]],
            fixed_indices=[5, 6],
            loads=[[0, 0]] * 7 + [[0, -1]],
        ),
        structural=True,
        airflow=False,
        limits={"struct_motion": {"max_ratio": 1.1}},
        checks=["fit_ok"],
        match=["group"],
    )
    data = [
        dict(
            id=i,
            minutes=20 - sum(x),
            grams=12 - sum(x),
            group="one",
            geometry_ok=True,
            fit_ok=True,
            slice_ok=True,
            structure_ok=True,
            struct_motion=2 if sum(x) > 3 else 1,
            cpu_s=1,
            evidence=f"row{i}",
        )
        for i, x in enumerate(pts)
    ]
    return plan, data


class Budget(unittest.TestCase):
    def test_blind(self):
        p, d = example()
        seen = []

        def lookup(i):
            seen.append(i)
            return d[i]

        ctx = Context(p, lookup, 11, 2)
        self.assertEqual(seen, [0])
        for invalid in (0, -1, 32, True, 2.1):
            with self.assertRaises(ValueError):
                ctx.evaluate(invalid)
        self.assertFalse(ctx.evaluate(31)["feasible"])
        with self.assertRaises(ValueError):
            ctx.evaluate(4)
        self.assertEqual(seen, [0, 31])

    def test_replay(self):
        p, d = example()
        methods = list(compete.SOLVERS)
        result = compete.replay(p, d, methods, 12, [0, 1], 6.5)
        self.assertEqual(len(result["runs"]), len(methods) * 2)
        for r in result["runs"]:
            ids = [t["id"] for t in r["trace"]]
            self.assertEqual(len(set(ids)), 12)
            self.assertEqual(ids[0], 0)
            self.assertLessEqual(r["cpu_calls"], 6)
            self.assertIn(r["cpu_best"], ids[: r["cpu_calls"]])
            self.assertLessEqual(sum(p["points"][r["best"]]), 3)
            replay = run(p, d.__getitem__, compete.SOLVERS[r["method"]], r["seed"], 12)
            self.assertEqual(ids, [t["id"] for t in replay["trace"]])

    def test_fail_closed(self):
        for edit in (
            dict(fit_ok=False),
            dict(group="other"),
            dict(struct_motion=None),
            dict(grams=0),
            dict(structure_ok=False),
        ):
            p, d = example()
            d[1].update(edit)
            self.assertFalse(Context(p, d.__getitem__, 0, 2).evaluate(1)["feasible"])
        for edit in (dict(cpu_s=0), dict(evidence="row0"), dict(id=3)):
            p, d = example()
            d[1].update(edit)
            with self.assertRaises(ValueError):
                compete.replay(p, d, ["greedy"], 5, [0])
        p, d = example()
        d[0]["slice_ok"] = False
        with self.assertRaises(ValueError):
            compete.replay(p, d, ["beam"], 5, [0])

    def test_minimum_and_full_budget(self):
        plan, data = example()
        for budget in [2, 32]:
            result = compete.replay(plan, data, list(compete.SOLVERS), budget, [0])
            for r in result["runs"]:
                self.assertEqual(len(r["trace"]), budget)
                if budget == 32:
                    self.assertEqual(r["best"], result["oracle"])

    def test_objectives(self):
        plan, data = example()
        data[1].update(minutes=30, grams=6)
        for name, expected in [("lightest", 0.5), ("balanced", 1.0), ("fastest", 1.5)]:
            plan["objective"] = name
            self.assertEqual(
                Context(plan, data.__getitem__, 0, 2).evaluate(1)["score"], expected
            )

    def test_cli(self):
        p, d = example()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            plan = base / "plan.json"
            plan.write_text(json.dumps(p))
            data = base / "data.json"
            data.write_text(
                json.dumps(
                    dict(
                        plan_sha256=hashlib.sha256(plan.read_bytes()).hexdigest(),
                        rows=d,
                    )
                )
            )
            adapter = base / "adapter.py"
            adapter.write_text("""import json,sys,pathlib
_,plan,i,out=sys.argv
row=json.loads(pathlib.Path(plan).with_name('data.json').read_text())['rows'][int(i)]
(pathlib.Path(out)/'metrics.json').write_text(json.dumps(row))
""")
            traces = []
            for flag, file in (("--adapter", adapter), ("--replay", data)):
                out = base / flag
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        str(S / "compete.py"),
                        str(plan),
                        str(out),
                        flag,
                        str(file),
                        "--methods",
                        "beam",
                        "--budget",
                        "6",
                    ],
                    capture_output=True,
                    check=True,
                )
                result = json.loads((out / "report.json").read_text())
                traces.append(
                    [r["id"] for r in result.get("runs", [result])[0]["trace"]]
                )
            self.assertEqual(*traces)


if __name__ == "__main__":
    unittest.main()

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from assembly_search import catalogue, datum_check, compile_study
from compete import replay


class AssemblyTest(unittest.TestCase):
    def test_dimensions(self):
        rows = catalogue(dict(rail=["flat", "arch"], motor=["base", "up", "down"]))
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0]["vector"], [0] * 3)
        self.assertEqual(rows[-1]["vector"], [1, 0, 1])
        with self.assertRaises(ValueError):
            catalogue(dict(rail=["flat", "flat"]))

    def test_coupled(self):
        base = dict(frame=["deck", "ladder"], end=["cap", "arch"])
        opt = dict(frame="spar", end="yoke")
        rows = catalogue(base, [opt])
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[-1]["choice"], dict(frame=2, end=2))
        self.assertEqual(rows[-1]["vector"], [0, 0, 1])
        self.assertEqual(rows[0]["vector"], [0, 0, 0])
        for invalid in [
            [opt, opt],
            [dict(frame="spar")],
            [dict(frame="deck", end="cap")],
        ]:
            with self.assertRaises(ValueError):
                catalogue(base, invalid)

    def test_absolute(self):
        points = {"L": [-1, 0, 0], "R": [1, 0, 0]}
        self.assertTrue(datum_check(points, points, 0)[0])
        for other in [
            {},
            {"L": [1, 0, 0]},
            dict(L=[0, 0, 0], R=[2, 0, 0]),
            dict(L=[1, 0, 0], R=[-1, 0, 0]),
            dict(points, L=[float("nan"), 0, 0]),
        ]:
            self.assertFalse(datum_check(points, other, 0.01)[0])

    def test_replay(self):
        plan = dict(
            sites=[[0.1, 0.5], [0.4, 0.5], [0.7, 0.5]],
            checks=[],
            match=["recipe"],
            limits={},
            structural=False,
            airflow=False,
            physics={},
        )

        def measure(c):
            i = c["id"]
            return (
                {"A": [int(i == 1), 0, 0]},
                dict(clearance=True, seating=i != 2),
                dict(
                    cpu_s=1,
                    geometry_ok=True,
                    slice_ok=True,
                    grams=10 - i,
                    minutes=10,
                    recipe="standard",
                ),
                dict(cad=str(i) * 64),
            )

        with tempfile.TemporaryDirectory() as path:
            rows = compile_study(
                path, dict(web=list("abcd")), {"A": [0, 0, 0]}, 0, plan, measure
            )
            result = replay(
                json.loads((Path(path) / "plan.json").read_text()),
                rows,
                ["random"],
                4,
                [1],
            )
            self.assertEqual(result["oracle"], 3)
            self.assertEqual(
                [s["feasible"] for s in result["scores"]], [True, False, False, True]
            )

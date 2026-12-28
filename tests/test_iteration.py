"""Offline control tests with synthetic evidence. No slicing, simulation or printer."""

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import iterate
import inventory
import functional
import recipe

ADAPTER = """
def evaluate(x, out, options):
    i=x['wall']
    if i==options.get('error'):raise RuntimeError("test failure")
    result=dict(geometry_ok=True, slice_ok=True, fit_ok=True, grams=4+i,
        minutes=7+i, filament='A', struct_stress=3 if i==1 else 2,
        structure_ok=True, airflow_ok=True, flow_loss=8)
    if i==options.get('missing'):result.pop('structure_ok')
    if i==options.get('change'):result['filament']='B'
    if i==options.get('block'):result['flow_loss']=9
    return result
"""


class Search(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.adapter = self.path / "mock.py"
        self.adapter.write_text(ADAPTER)
        self.plan = dict(
            axes=dict(wall=[1, 2, 3]),
            baseline=dict(wall=3),
            seeds=[dict(wall=1)],
            budget=3,
            patience=3,
            batch=1,
            timeout_s=8,
            match=["filament"],
            checks=["fit_ok"],
            structural=True,
            airflow=True,
            limits=dict(struct_stress={"max_ratio": 1}, flow_loss={"max": 8}),
            minimum_gain=0.01,
        )

    def search(self, expected=0, **options):
        self.plan["options"] = options
        plan = self.path / "plan.json"
        plan.write_text(json.dumps(self.plan))
        out = self.path / "results"
        code = 0
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                iterate.run(plan, self.adapter, out, True)
            except SystemExit as e:
                code = e.code
        self.assertEqual(code, expected)
        summary = json.loads((out / "summary.json").read_text())
        rows = [json.loads(x) for x in (out / "ledger.jsonl").read_text().splitlines()]
        return summary, rows

    def test_failed_cheapest_refined(self):
        s, r = self.search()
        self.assertEqual(r[1]["status"], "rejected")
        self.assertEqual(r[2]["why"], "between v001 and v000")
        self.assertEqual(s["better_than_baseline"], ["v002"])
        self.assertEqual(s["frontier"], ["v002"])
        self.assertEqual(len({x["params"]["wall"] for x in r}), 3)
        with self.assertRaises(FileExistsError):
            self.search()

    def test_reference_must_pass(self):
        s, r = self.search(1, missing=3)
        self.assertFalse(s["complete"])
        self.assertEqual(s["attempted"], 1)
        self.assertEqual(s["frontier"], [])

    def test_incomplete_has_no_winner(self):
        self.plan["batch"] = 2
        s, r = self.search(1, error=1)
        self.assertFalse(s["complete"])
        self.assertEqual(s["better_than_baseline"], [])
        self.assertEqual(r[2]["status"], "screened")

    def test_lost_flow_or_changed_filament(self):
        s, r = self.search(block=2, change=1)
        self.assertEqual(s["frontier"], ["v000"])
        self.assertIn("flow_loss", str(r[2]["reasons"]))
        self.assertIn("not comparable", str(r[1]["reasons"]))

    def test_material_hint(self):
        self.assertIn("TPU", inventory.material_conflict("wedge-TPU-12.3mf"))
        self.assertIsNone(inventory.material_conflict("Output-PLA.3mf"))

    def test_wrong_flags_bounds_and_omissions(self):
        with self.assertRaises(ValueError):
            iterate.validate(self.plan, False)
        for patch in [
            dict(axes={"wall": [3, 3]}),
            dict(batch=0),
            dict(limits={}),
            dict(unknown=1),
            dict(budget=False),
            dict(minimum_gain=1),
        ]:
            with self.assertRaises(ValueError):
                iterate.validate(self.plan | patch, True)
        del self.plan["budget"]
        with self.assertRaisesRegex(ValueError, "budget"):
            iterate.validate(self.plan, True)

    def test_numeric_and_boolean_checks(self):
        record = dict(
            minutes=9,
            grams=4,
            structure_ok=True,
            airflow_ok=True,
            slice_ok=True,
            geometry_ok=True,
            fit_ok=True,
            struct_stress=1,
            flow_loss=8,
            filament="A",
        )
        for patch in [
            dict(grams=float("inf")),
            dict(fit_ok=1),
            dict(flow_loss=None),
            dict(airflow_ok=False),
            dict(struct_stress=True),
        ]:
            self.assertTrue(iterate.gates(self.plan, record | patch, record))

    def test_recipe_refuses_unsupported_physics(self):
        for key in ["structural", "airflow"]:
            options = dict(
                template="none", scripts="none", airflow=False, baseline=True
            )
            options[key] = True
            with self.assertRaisesRegex(ValueError, "refuses"):
                recipe.evaluate(dict(infill=1, layer=0.2, loops=2), self.path, options)

    def test_evidence_matches_solid(self):
        step = self.path / "dummy.step"
        step.write_bytes(b"test")
        cfg = {"pads": dict(loads_N={"push": [0, 1, 0]})}
        vals = dict(
            reaction_error=0, mean_loaded_mm=1, max_mm=2, vm_p99_MPa=1, vm_peak_MPa=2
        )
        loads = {
            f"pads-{h}": dict(
                config=cfg["pads"],
                size=h,
                gmsh="test",
                step_sha256=hashlib.sha256(step.read_bytes()).hexdigest(),
                volume_mm3=1000,
                results={"push": vals},
            )
            for h in [2, 1]
        }

        def check():
            return functional.structural_metrics(step, 1, cfg, [2, 1], loads)

        self.assertTrue(check()["structure_ok"])
        vals["reaction_error"] = 0.1
        self.assertFalse(check()["structure_ok"])
        step.write_bytes(b"another part")
        with self.assertRaises(ValueError):
            check()

    def test_threshold_filters_small_gain(self):
        self.plan["minimum_gain"] = 0.2
        s, r = self.search()
        self.assertEqual(s["better_than_baseline"], [])


if __name__ == "__main__":
    unittest.main()

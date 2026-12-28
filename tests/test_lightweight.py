from pathlib import Path
import io, sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import lightweight as lw

try:
    import geometry as geo
except ImportError:
    geo = None


class Lightweight(unittest.TestCase):
    def test_portable(self):
        table = "id,comparison_group,grams,minutes,checks,evidence,struct_motion,structural_checks\na,test,9,20,pass,a,3,pass\nb,test,20,9,pass,b,3,pass\nc,test,12,12,pass,c,2,pass\nd,test,1,1,pass,d,1,fail\n"
        a = lw.portable(io.StringIO(table), True)
        self.assertEqual((a["lightest"], a["fastest"], a["balanced"]), ("a", "b", "c"))
        with self.assertRaises(ValueError):
            lw.portable(io.StringIO(table.replace("a,test", "a,different")))
        with self.assertRaises(ValueError):
            lw.portable(io.StringIO(table.replace("9,20", "nan,20")))

    def test_topology(self):
        b, log = lw.optimise_topology(
            (),
            lambda p: dict(cost=10 - len(p), feasible="pin" not in p, evidence=str(p)),
            lambda p, e: [k for k in ("pin", "web") if k not in p],
            lambda p, k: p + (k,),
            4,
        )
        self.assertEqual(b, ("web",))
        self.assertFalse(log[1]["accepted"])

    def test_directions(self):
        xy, m, d = lw.field_guide(
            [[0, 0, 0], [2, 0, 2]], [[1, 0, 0, 0, 0, 0], [0, 0, -2, 0, 0, 0]]
        )
        self.assertEqual(abs(d[1, 1]), 1)
        self.assertEqual(
            lw.removal_order(xy, m, dict(a=[1, 0], b=[0, 1]), [False, True]), [(1, "a")]
        )

    def test_controls(self):
        trial = list(
            lw.designs(
                dict(shape="flat", gauge=2),
                dict(strut=[dict(shape="truss", gauge=1)]),
                {k: "locked" for k in lw.FAMILIES if k != "strut"},
            )
        )
        self.assertEqual(trial[1], ("matched", dict(shape="flat", gauge=1)))
        with self.assertRaises(ValueError):
            list(lw.designs({}, {}, {}))

    @unittest.skipIf(geo is None, "Optional CadQuery")
    def test_cad(self):
        base = geo.cq.Solid.makeBox(10, 10, 2)
        rib = geo.member((1, 1, 1), (9, 9, 1), 1, 3, (0, 0, 1))
        web = geo.gusset((0, 5, 1), (5, 5, 1), (0, 5, 4), 1)
        self.assertAlmostEqual(web.Volume(), 7.5)
        part = geo.modify(base, [rib, web])
        self.assertGreater(part.Volume(), base.Volume())
        with self.assertRaises(ValueError):
            geo.modify(base, [rib.translate((100, 0, 0))])

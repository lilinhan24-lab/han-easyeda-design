"""Regression coverage for both the candidate and editor formats."""
import io
import json
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from route_style import analyze, compare, main


def pad(x,y,layer=1):
    return ["J.1","N",x,y,12,12,layer,"RECT"]


def run(pts, extra=(), holes=(), pads=None, **kw):
    return analyze(dict(R=[["N",1,4,pts],*extra],V=holes),
                   [pad(0,0),pad(100,4)] if pads is None else pads,**kw)


class RouteStyle(unittest.TestCase):
    zig=[(0,0),(48,0),(52,4),(100,4)]

    def test_segmentation_is_irrelevant(self):
        a=run(self.zig)
        b=run([(20,0),(48,0),(49,1)], [
            ["N",1,4,[(20,0),(0,0)]],
            ["N",1,4,[(100,4),(52,4),(49,1)]]])
        self.assertEqual(a["total"],b["total"])
        self.assertEqual(a["total"]["turns"],2)
        self.assertEqual(a["total"]["short_zigzags"],1)
        self.assertEqual(a["total"]["short_links"],1)
        self.assertEqual(run(self.zig,short_mil=5)["total"]["short_links"],0)

    def test_protected_breaks(self):
        tee=["N",1,4,[(50,2),(50,32)]]
        wide=["N",1,6,[(50,2),(52,4),(100,4)]]
        for r in (run(self.zig,[tee]),run(self.zig,pads=[pad(50,2)]),
                  run(self.zig,holes=[["N",50,2,12,5]]),
                  run(self.zig[:2]+[(50,2)],[wide])):
            self.assertEqual(r["total"]["short_links"],0)
        self.assertEqual(run(self.zig,pads=[pad(50,2,2)])["total"]["short_links"],1)

    def test_via_pairs(self):
        v=[["N",30,0,14,6],["N",70,0,14,6]]
        a=["N",2,4,[(0,0),(30,0)]]
        b=["N",2,4,[(70,0),(100,0)]]
        middle=[(30,0),(70,0)]
        self.assertEqual(run(middle,[a,b],v)["total"]["short_hops"],1)
        self.assertEqual(run(middle,[a,b],v,hop_mil=35)["total"]["short_hops"],0)
        self.assertEqual(run(middle,[a],v)["total"]["short_hops"],0)
        side=["N",1,4,[(30,0),(30,40)]]
        self.assertEqual(run(middle,[a,b,side],v)["total"]["short_hops"],0)
        both=run(middle,[a,b,["N",2,4,middle]],v)["total"]
        self.assertEqual(both["parallel_via_pairs"],1)
        self.assertEqual(both["short_hops"],0)

    def test_detour_and_angle(self):
        a=run([(0,0),(0,50),(100,50),(100,4)])
        b=run(self.zig)
        self.assertEqual(a["total"]["sharp_turns"],2)
        self.assertEqual(a["total"]["detours"],1)
        self.assertEqual(compare(a,b)["nets"]["N"]["detours"],-1)
        self.assertEqual(run(self.zig+[(90,14),(0,14),(0,0)],pads=[pad(100,100)])["total"]["closed_chains"],1)

    def test_editor(self):
        d=dict(lines=[["N",1,*a,*b,4,str(i)]for i,(a,b)in enumerate(zip(self.zig,self.zig[1:]))],
               vs=[],pins={"p":["1","N",0,0,1,90,["RECT",12,12],None,"p"],
                           "q":["1","N",100,4,12,0,["ELLIPSE",.305,12],None,"q"]})
        self.assertEqual(analyze(d)["total"],run(self.zig)["total"])
        self.assertEqual(analyze(d)["conservative_through_masks"],1)

    def test_invalid_inputs(self):
        for kw in (dict(short_mil=-1),dict(hop_mil=float("nan")),
                   dict(detour_ratio=1),dict(pads=[]),dict(holes=[["N",30,2,10,11]])):
            with self.assertRaises(ValueError):
                run(self.zig,**kw)
        with self.assertRaises(ValueError):
            run([(0,0),(0,0)])
        with self.assertRaises(ValueError):
            run([(0,0),(True,1)])
        with self.assertRaises(ValueError):
            analyze({"R":[],"V":[]})

    def test_cli(self):
        with tempfile.TemporaryDirectory() as root:
            p,q = Path(root)/"candidate.json",Path(root)/"pads.json"
            p.write_text(json.dumps({"R":[["N",1,4,self.zig]],"V":[]}),encoding="utf8")
            q.write_text(json.dumps([pad(0,0)]),encoding="utf8")
            out=io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main([str(p),str(p),"--pads",str(q)]),0)
            self.assertEqual(json.loads(out.getvalue())["delta"]["total"]["turns"],0)
            p.write_text('{"R":[],"R":[],"V":[]}',encoding="utf8")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(p),"--pads",str(q)]),2)


if __name__=="__main__":
    unittest.main()


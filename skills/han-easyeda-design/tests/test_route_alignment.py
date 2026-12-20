"""Orientation and parallelism metrics for two-layer candidates and receipts."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from route_alignment import analyze, compare, visual_key


def wire(n,*pts,l=1,w=10):
    return [n,l,w,list(pts)]


def info(*rows,**kwargs):
    return analyze(dict(R=list(rows),V=[]),**kwargs)


class Alignment(unittest.TestCase):
    def test_merged_diagonals_and_duplicates(self):
        r=info(wire('A',(0,0),(40,40),(80,80)),
               wire('A',(100,100),(50,50),w=20),
               wire('A',(0,0),(100,100)),
               wire('B',(100,0),(0,100)),
               wire('A',(105,105),(115,115)))
        self.assertEqual(r['total']['long_diag_count'],2)
        self.assertAlmostEqual(r['total']['long_diag_mm'],200*2**.5*.0254,6)
        self.assertAlmostEqual(r['total']['diag_mm'],210*2**.5*.0254,6)
        self.assertEqual(r['long_diagonals'][0]['end_mil'],[100,100])
        self.assertEqual(r['long_diagonals'][1]['end_mil'],[100,0])
        self.assertIsNone(r['total']['parallel_axis_pct'])

    def test_union_per_lane_not_per_pair(self):
        r=info(wire('A',(200,0),(0,0)),
               wire('B',(0,20),(200,20)),
               wire('C',(0,40),(200,40)))
        self.assertEqual(r['total']['parallel_mm'],15.24)
        self.assertEqual(r['total']['parallel_axis_pct'],100)

    def test_partial_overlap_of_three_vertical_lanes(self):
        r=info(wire('A',(0,0),(0,200)),
               wire('B',(-40,150),(-40,0)),
               wire('C',(40,200),(40,50)),
               groups={'near':['B','C'],'pair':['A','B']})
        self.assertEqual(r['total']['parallel_mm'],12.7)
        self.assertEqual(r['groups']['near']['parallel_mm'],0)
        self.assertEqual(r['groups']['pair']['parallel_mm'],7.62)
        self.assertEqual(r['total']['vertical_mm'],12.7)

    def test_excludes_cross_layer_same_net_and_coincident(self):
        r=info(wire('A',(0,0),(200,0)),
               wire('A',(0,20),(200,20)),
               wire('B',(0,25),(200,25),l=2))
        self.assertEqual(r['total']['parallel_mm'],0)
        self.assertEqual(r['layers']['2']['axis_pct'],100)
        self.assertEqual(info(wire('C',(0,0),(200,0)),
                              wire('B',(0,0),(200,0)))['total']['parallel_mm'],0)

    def test_short_overlap_after_join(self):
        tracks=[wire('A',(0,0),(50,0),(100,0),(120,0)),
                wire('B',(20,35),(130,35))]
        self.assertEqual(info(*tracks)['total']['parallel_mm'],5.08)
        self.assertEqual(info(*tracks,pitch_mil=34)['total']['parallel_mm'],0)
        self.assertEqual(info(*tracks,overlap_mil=101)['total']['parallel_mm'],0)

    def test_receipt_versus_polyline_including_oblique(self):
        r=info(wire('A',(0,0),(100,0),(130,40),l=2))
        self.assertEqual(r,analyze({'lines':[['A',2,130,40,100,0,10,'x'],
                                               ['A',2,0,0,100,0,10,'y']], 'vs':[]}))
        self.assertEqual(r['total']['other_mm'],1.27)
        self.assertEqual(r['total']['axis_pct'],66.6667)

    def test_separate_runs_and_parallel_gaps(self):
        r=info(wire('N',(0,0),(100,0)),wire('N',(200,0),(300,0)),
               wire('Y',(0,20),(300,20)))
        self.assertEqual(r['total']['parallel_mm'],10.16)
        self.assertEqual(r['total']['parallel_axis_pct'],80)

    def test_setback_after_merging_and_even_median(self):
        m=info(wire('A',(0,0),(5,5),(20,20)),
               wire('B',(30,0),(0,30)),wire('C',(0,0),(15,30)))
        self.assertEqual(m["total"]["median_setback_mil"],25)
        self.assertEqual(m["total"]["setback_mad_mil"],5)
        self.assertEqual(m["total"]["long_diag_count"],0)

    def test_compare_group_receipt_percent_points(self):
        old={"R":[wire("A",(0,0),(200,0)),wire("B",(0,20),(200,220))]}
        new={"lines":[["A",1,200,0,0,0,10,"a"],["B",1,0,20,200,20,10,"b"]]}
        r=compare(old,new,{"pair":["A","B"]},long_mil=240)
        d=r["delta"]["total"]
        self.assertEqual(d,r["delta"]["groups"]["pair"])
        self.assertEqual(d,r["delta"]["layers"]["1"])
        self.assertEqual(d["long_diag_count"],-1)
        self.assertEqual(d["axis_pp"],58.5786)
        self.assertEqual(d["parallel_axis_pp"],100)
        self.assertEqual(d["parallel_mm"],10.16)
        self.assertIsNone(d["median_setback_mil"])
        self.assertEqual(r["before"]["total"]["median_setback_mil"],200)
        self.assertEqual(r["after"],analyze(new,{"pair":["A","B"]},long_mil=240))

    def test_layer_or_denominator_missing(self):
        old={"R":[wire("A",(0,0),(20,20))]}
        new={"R":[wire("A",(0,0),(30,0),l=2)]}
        delta=compare(old,new)["delta"]
        self.assertIsNone(delta["total"]["parallel_axis_pp"])
        self.assertEqual(delta["layers"],{"1":None,"2":None})

    def test_compare_rejects_net_loss_even_outside_group(self):
        a,b,c=[wire(n,(0,y),(200,y)) for y,n in enumerate("ABC")]
        with self.assertRaisesRegex(ValueError,"routed nets changed"):
            compare({"R":[a,b,c]},{"R":[a,b]},{"pair":["A","B"]})

    def test_visual_order_ignores_costs_and_checks_kinks(self):
        score=visual_key(["A","B"])
        metrics=dict(sharp_turns=0,short_zigzags=0,short_links=0,vias=0,detours=0,length_mm=20,turns=3)
        a=wire("A",(0,0),(200,0))
        far=wire("B",(0,80),(200,80))
        near=wire("B",(0,20),(200,20))
        other=wire("C",(0,30),(200,30))
        baseline=score({"R":[a,far]},metrics)
        self.assertEqual(baseline,score({"R":[a,far,other]},metrics))
        self.assertLess(score({"R":[a,near]},metrics),baseline)
        more=dict(metrics,vias=5,detours=6,length_mm=200,turns=30)
        self.assertEqual(score({"R":[a,near]},more),score({"R":[a,near]},metrics))
        self.assertLess(score({"R":[a,near]},more),baseline)
        self.assertGreater(score({"R":[a,near]},dict(metrics,short_zigzags=1)),baseline)
        with self.assertRaises(ValueError):
            score({"R":[a,other]},metrics)
        with self.assertRaises(ValueError):
            visual_key(["A","A"])

    def test_bad_inputs(self):
        for extra in (dict(long_mil=0),dict(pitch_mil=float("inf")),dict(overlap_mil=-1),
                      dict(groups={"led":["A","A"]}),dict(groups={"led":["A","B"]})):
            with self.assertRaises(ValueError):
                info(wire('A',(0,0),(90,90)),**extra)
        for row in (wire('A',(0,0),(0,0)),wire('A',(0,0),(1,1),l=3),
                    wire('A',(0,0),(1,1),w=-2),wire('A',(0,0),(True,1))):
            with self.assertRaises(ValueError):
                info(row)


if __name__=="__main__":
    unittest.main()

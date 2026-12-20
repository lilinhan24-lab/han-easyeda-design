"""Small deterministic placement comparisons, no client or live data needed."""
import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from placement_trials import search, shifts, neighborhood, main, space_review, prefer_spacing


def simple():
    seed={"P":[20,40,0],"C":[80,40,0]}
    return dict(seed=seed,local={k:[[k+".1","SIG",3,0,1,1]] for k in seed},
                bodies={k:[-5,-5,5,5] for k in seed},
                outline=[[0,0],[100,0],[100,100],[0,100]],groups=[])


class SpaceReview(unittest.TestCase):
    def review(self, **options):
        cfg=simple()
        return space_review(cfg["seed"],cfg["bodies"],cfg["outline"],**options)

    def test_symmetric_and_largest_pocket(self):
        report=self.review()
        self.assertAlmostEqual(report["imbalance_pp"],0)
        self.assertAlmostEqual(report["sides"]["right"]["occupied_fraction"],.02)
        self.assertEqual(report["largest_empty"],
                         {"area_mil2":5500,"bounds_mil":[0,45,100,100],"exact":True})

    def test_blocked_space_subtracted_once(self):
        report=self.review(keepouts=[[0,0,25,100],[10,0,25,100]])
        self.assertEqual(report["excluded_mil2"],2500)
        self.assertEqual(report["sides"]["left"]["occupied_mil2"],0)
        self.assertAlmostEqual(report["imbalance_pp"],2)
        blocked=self.review(keepouts=[[0,0,50,100]])
        self.assertIsNone(blocked["imbalance_pp"])
        self.assertEqual(blocked["sides"]["left"]["largest_empty"]["area_mil2"],0)

    def test_cluster_box_does_not_fill_open_middle(self):
        report=self.review(clusters={"all":["C","P"]},axis="y",edge=5)
        cluster=report["clusters"]["all"]
        self.assertEqual(cluster["bounds_mil"],[15,35,85,45])
        self.assertEqual(cluster["center_mil"],[50,40])
        self.assertEqual(cluster["box_edge_offsets_mil"]["bottom"],35)
        self.assertEqual(cluster["covered_usable_mil2"],200)
        self.assertEqual(report["sides"]["bottom"]["occupied_mil2"],200)
        self.assertEqual(report["usable_mil2"],8100)

    def test_pad_overhang_rotates_with_package(self):
        cfg=simple()
        cfg["local"]["P"][0][2]=15
        cfg["seed"]["P"][2]=90
        report=space_review(cfg["seed"],cfg["bodies"],cfg["outline"],
                            local=cfg["local"],clusters={"port":["P"]})
        self.assertEqual(report["clusters"]["port"]["bounds_mil"],[15,35,25,55.5])

    def test_nonrectangular_board_never_counts_cutout(self):
        cfg=simple()
        outline=[[0,0],[100,0],[100,60],[50,60],[50,100],[5,100],[0,95]]
        report=space_review(cfg["seed"],cfg["bodies"],outline)
        self.assertEqual(report["usable_mil2"],7987.5)
        self.assertFalse(report["largest_empty"]["exact"])
        self.assertLessEqual(report["largest_empty"]["area_mil2"],3500)

    def test_optional_visual_tie_break(self):
        cfg=simple()
        cfg["seed"].update(P=[10,10,0],C=[30,10,0])
        cfg["groups"]=[[{},{"P":[40,45,0],"C":[60,45,0]}]]
        cfg["pairs"]=[("P.1","C.1",1)]
        rows=search(**cfg)
        before=deepcopy(rows)
        args=(rows,cfg["bodies"],cfg["outline"])
        self.assertEqual(prefer_spacing(*args),1)
        self.assertEqual(rows,before)
        rows[1]["score"]+=0.5
        self.assertEqual(prefer_spacing(*args),0)
        self.assertEqual(prefer_spacing(*args,max_extra_score=1),1)
        rows[1]["pairs"][0]["mil"]+=1
        self.assertEqual(prefer_spacing(*args,max_extra_score=1),0)

    def test_unusable_half_cannot_break_tie(self):
        cfg=simple()
        rows=search(**cfg)
        args=(rows,cfg["bodies"],cfg["outline"])
        self.assertEqual(prefer_spacing(*args,keepouts=[[0,0,50,100]]),0)
        with self.assertRaises(ValueError):
            prefer_spacing(*args,max_extra_score=-1)

    def test_invalid_space_requests(self):
        for o in (dict(edge=60),dict(axis="z"),dict(keepouts=[[1,1,0,0]]),
                  dict(clusters={"unknown":["X"]}),dict(local={})):
            with self.subTest(o),self.assertRaises(ValueError):
                self.review(**o)


class Trials(unittest.TestCase):
    def test_avoid_boxing_in_last_group(self):
        cfg=simple()
        cfg["groups"]=[[{"P":[80,40,0]},{}],[{"C":[80,40,0]}]]
        cfg.update(beam=1,congestion_weight=0)
        rows=search(**cfg)
        self.assertEqual(rows[0]["choice"],[1,0])

    def test_score_and_angle(self):
        cfg=simple()
        cfg.update(pairs=[["P.1","C.1",2]],weights={"SIG":3},congestion_weight=0)
        row,=search(**cfg)
        self.assertEqual(row["hpwl_mil"],60)
        self.assertEqual(row["score"],300)
        cfg["groups"]=[[{},{"C":[80,40,180]}]]
        before=deepcopy(cfg)
        top=search(**cfg)[0]
        self.assertEqual(top["choice"],[1])
        self.assertEqual(top["pairs"][0]["mil"],54)
        self.assertEqual(cfg,before)

    def test_auto_search_keeps_best_feasible(self):
        cfg=simple()
        cfg["groups"]=[dict(refs=["C"],step=25,turns=[0,180],rings=2)]
        diagnostics={}
        top=search(**cfg,diagnostics=diagnostics)[0]
        self.assertEqual(top["poses"]["C"],(30,40,180))
        self.assertEqual(diagnostics["evaluations"],50)
        self.assertTrue(diagnostics["rejected"])
        self.assertEqual(top,search(**cfg)[0])

    def test_keepout_and_courtyard(self):
        cfg=simple()
        cfg["groups"]=[shifts(cfg["seed"],["C"],[(0,0),(-60,0),(-20,0)])]
        cfg["keepouts"]=[[59,39,61,41]]
        only,=search(**cfg)
        self.assertEqual(only["choice"],[0])
        self.assertEqual(search(**cfg,gap=50),[])
        cfg["keepouts"]=[]
        self.assertEqual(search(**cfg,gap=50)[0]["choice"],[0])

    def test_rigid_neighborhood_rotates_offsets(self):
        seed=simple()["seed"]
        patches=neighborhood(seed,["P","C"],10,turns=[0,90])
        self.assertIn(dict(P=[20,40,90],C=[20,100,90]),patches)
        self.assertEqual(patches[0],{})
        with self.assertRaisesRegex(ValueError,"orientation"):
            neighborhood(seed,["P"],10,turns=[90])
        with self.assertRaises(ValueError):
            neighborhood(seed,["P"],10,turns=[0,45])

    def test_partial_collision_can_be_repaired(self):
        cfg=simple()
        cfg["groups"]=[[{"P":[80,40,0]}],[{"C":[20,40,0]}]]
        self.assertEqual(search(**cfg)[0]["choice"],[0,0])
        cfg["groups"].pop()
        self.assertFalse(search(**cfg))

    def test_pad_extending_past_body(self):
        cfg=simple()
        cfg["local"]["C"][0][2]=-54
        self.assertTrue(search(**cfg))
        cfg["local"]["C"][0][2]=-55
        self.assertFalse(search(**cfg))

    def test_overhang_exempts_only_body(self):
        cfg=simple()
        cfg["seed"]["C"]=[96,40,0]
        self.assertFalse(search(**cfg))
        self.assertTrue(search(**cfg,overhang=["C"]))
        cfg["seed"]["C"][0]=97
        self.assertFalse(search(**cfg,overhang=["C"]))

    def test_repeated_physical_numbers_must_not_be_pair_target(self):
        cfg=simple()
        cfg["local"]["P"].append(["P.1","SIG",-3,0,1,1])
        self.assertEqual(search(**cfg)[0]["hpwl_mil"],66)
        with self.assertRaisesRegex(ValueError,"ambiguous"):
            search(**cfg,pairs=[("P.1","C.1",1)])

    def test_shared_rail_can_have_explicit_pull(self):
        cfg=simple()
        with self.assertRaises(ValueError):
            search(**cfg,ignore_nets=["SIG"])
        row,=search(**cfg,ignore_nets=["SIG"],pairs=[("C.1","P.1",1)])
        self.assertEqual(row["nets"],0)
        self.assertEqual(row["score"],60)

    def test_congestion_penalizes_concentration(self):
        cfg=simple()
        for ref in ("A","B"):
            cfg["bodies"][ref]=[-5,-5,5,5]
            cfg["local"][ref]=[[ref+".1","S2",3,0,1,1]]
        cfg["seed"].update(A=[20,20,0],B=[80,20,0])
        cfg["groups"]=[[{},{"A":[20,70,0],"B":[80,70,0]}]]
        a,b=search(**cfg,tile=50)
        self.assertEqual(a["hpwl_mil"],b["hpwl_mil"])
        self.assertEqual(a["choice"],[1])
        self.assertLess(a["peak_demand"],b["peak_demand"])

    def test_invalid_config_rejected(self):
        for patch_ in [dict(beam=0),dict(limit=False),dict(gap=-1),dict(tile=float("nan")),
                       dict(weights={"missed":1}),dict(pairs=[("C.1","P.1",0)]),
                       dict(groups=[[{"P":[40,50,0]}]],fixed=["P"]),
                       dict(groups=[[{"P":[40,50,0]}],[{"P":[50,50,0]}]])]:
            with self.subTest(patch_),self.assertRaises(ValueError):
                search(**(simple()|patch_))

    def test_cli_duplicate_keys_no_result_and_success(self):
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/"input.json"
            for text,status in [('{"bad":1,"bad":2}',2),
                                (json.dumps(simple()|dict(gap=51)),1),
                                (json.dumps(simple()),0)]:
                file.write_text(text,encoding="utf8")
                sink=io.StringIO()
                with patch.object(sys,"argv",["trial",str(file)]), contextlib.redirect_stdout(sink):
                    self.assertEqual(main(),status)
                self.assertIsInstance(json.loads(sink.getvalue()),dict)


if __name__=="__main__":
    unittest.main()

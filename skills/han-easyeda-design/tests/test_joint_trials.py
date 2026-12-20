"""Paired placement/route trial tests; offline and deterministic."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from joint_trials import improve,project


def wire(*pts,w=4):
    return ["N",1,w,list(pts)]


class PinReadback(unittest.TestCase):
    def test_relative_pose_and_real_differences(self):
        from joint_trials import local_pin_specs
        before=dict(pose={"Q1":[12,10,0,"aa"]},
                    pins={"aa1":["1","GND",12,14,1,180,["RECT",20,10],None,"aa1"]})
        after=dict(pose={"Q1":[40,30,-90.00000000000001,"aa"]},
                   pins={"aa1":["1","GND",44,30.,1,89.99999999999999,["RECT",20.,10],None,"aa1"]})
        self.assertEqual(local_pin_specs(before),local_pin_specs(after))
        for field,value in enumerate(["2","VDD",44.001,30.1,2,89.98,["RECT",20,11],["ROUND",10]]):
            altered=deepcopy(after)
            altered["pins"]["aa1"][field]=value
            self.assertNotEqual(local_pin_specs(before),local_pin_specs(altered))

    def test_ambiguous_ids_and_duplicate_pad_numbers(self):
        from joint_trials import local_pin_specs
        pin=["1","GND",1,1,1,0,["RECT",20,10],None]
        f=dict(pose={"USB1":[0,0,0,"ab"]},pins={"ab1":pin,"ab2":pin})
        self.assertEqual(len(local_pin_specs(f)),2)
        f["pose"]["U1"]=[20,20,0,"a"]
        with self.assertRaises(ValueError):
            local_pin_specs(f)


class JointTrials(unittest.TestCase):
    def setUp(self):
        self.seed=dict(pose={"J":[20,50,0],"U":[90,50,0],"H":[20,90,0]},
                       pads=[["J.1","N",20,50,10,10,1,"RECT"],
                             ["U.1","N",90,60,8,12,1,"RECT"],
                             ["H.1","GND",20,90,14,14,12,"ELLIPSE"]],
                       R=[wire((20,50),(50,50),(60,60),(90,60))],V=[])
        self.cfg=dict(outline=[[0,0],[120,0],[120,120],[0,120]],locked=["J","H"],gap=4,
                      bodies={"J":[-6,-6,6,6],"H":[-8,-8,8,8],"U":[-8,-8,8,16]},
                      critical=["N"])
        self.good=dict(patch={"U":[80,50,90]},R=[wire((20,50),(70,50))],V=[])

    def test_board_ranking_allows_longer_aligned_run_after_screen(self):
        from route_alignment import analyze
        straight=dict(patch={"U":[100,40,0]},R=[wire((20,50),(100,50))],V=[])
        self.assertIsNone(improve(self.seed,[straight],**self.cfg)["selected_index"])
        def by_shape(state,metrics):
            score=(-analyze(state)["total"]["axis_pct"],metrics["length_mm"])
            state["R"].clear()
            metrics.clear()
            return score
        for independent in (False,True):
            r=improve(self.seed,[straight,self.good,straight],board_key=by_shape,
                      independent=independent,**self.cfg)
            self.assertEqual(r["selected_index"],1)
            self.assertEqual(r["best"]["R"],self.good["R"])
            self.assertEqual(r["after"]["turns"],0)
            self.assertEqual(r["history"][0]["accepted"],not independent)

    def test_visual_key_and_joint_placement_with_equal_lengths(self):
        from route_alignment import visual_key
        seed,cfg=deepcopy(self.seed),deepcopy(self.cfg)
        for ref,x in (("P",20),("Q",90)):
            seed["pose"][ref]=[x,12,0]
            seed["pads"].append([ref+".1","K",x,12,8,8,1,"RECT"])
            cfg["bodies"][ref]=[-5,-5,5,5]
        seed["R"].append(["K",1,4,[(20,12),(90,12)]])
        trial=dict(patch={"P":[20,30,0],"Q":[90,30,0]},
                   R=[seed["R"][0],["K",1,4,[(20,30),(90,30)]]],V=[])
        self.assertIsNone(improve(seed,[trial],**cfg)["selected_index"])
        r=improve(seed,[trial],board_key=visual_key(["N","K"],pitch_mil=24,overlap_mil=25),
                  independent=True,**cfg)
        self.assertEqual(r["selected_index"],0,r["history"])
        self.assertEqual(r["delta"]["length_mm"],0)

    def test_board_ranking_cannot_override_clearance_or_return_checks(self):
        calls=[]
        def count(state,metrics):
            calls.append(metrics["length_mm"])
            return metrics["length_mm"]
        bad=dict(self.good,R=[wire((20,50),(70,50),w=2)])
        r=improve(self.seed,[bad,self.good],validator=lambda a,b:False,
                  board_key=count,**self.cfg)
        self.assertIsNone(r["selected_index"])
        self.assertEqual(len(calls),1)
        self.assertIn("narrow",r["history"][0]["reason"])
        self.assertIn("validator",r["history"][1]["reason"])
        with self.assertRaisesRegex(ValueError,"either key or board_key"):
            improve(self.seed,[],board_key=count,key=lambda m:0,**self.cfg)

    def test_editor_order_and_repeated_pad_numbers(self):
        q=project(self.seed["pads"],self.seed["pose"],self.good["patch"])[1]
        out=improve(self.seed,[dict(self.good,pads=q[::-1])],**self.cfg)
        self.assertTrue(out["history"][0]["accepted"])
        from joint_trials import _verified
        holes=[["J.0","GND",x,10,12,12,12,"OVAL"] for x in (10,30)]
        _verified(holes[::-1], holes, .01)
        with self.assertRaises(ValueError):_verified([holes[0]]*2,holes,.01)
        with self.assertRaises(ValueError):_verified(holes,holes,30)
        with self.assertRaises(ValueError):_verified([q[0],q[0],q[2]],q,.01)

    def test_rigid_group_neighborhood(self):
        from joint_trials import neighborhood
        candidates=list(neighborhood(self.seed["pose"],["U","J"],[(0,0),(0,0),(3,-1)],[0,90]))
        self.assertEqual(len(candidates),3)
        self.assertEqual(candidates[-1]["patch"],{"U":[93,49,90],"J":[93,-21,90]})
        trial=list(neighborhood(self.seed["pose"],["U"],[(0,0),(0,5)],
                                anchors={"U":[80,50,90]}))
        self.assertEqual(trial[0]["patch"],self.good["patch"])
        with self.assertRaises(ValueError):list(neighborhood(self.seed["pose"],["U"],[(0,0)],[42]))

    def test_move_rotate(self):
        seed=deepcopy(self.seed)
        a=improve(self.seed,[self.good],**self.cfg)
        self.assertEqual(self.seed,seed)
        self.assertTrue(a["history"][0]["accepted"],a)
        self.assertLess(a["delta"]["length_mm"],0)
        self.assertEqual(a["best"]["pads"][1][2:6],[70,50,12,8])
        self.assertEqual(a["after"]["turns"],0)

    def test_iteration_rollback(self):
        called=[]
        def route(work,nets,trial):
            called.append((nets,work["R"][0][3][-1]))
            if trial.get("fail"):
                work["R"].clear()
                raise RuntimeError("deliberate")
            return dict(R=[wire((20,50),tuple(work["pads"][1][2:4]))],V=[])
        trials=[self.good,dict(patch={"U":[65,50,90]},fail=True),
                dict(patch={"U":[60,50,90]}),dict(patch={"U":[70,50,90]})]
        d=improve(self.seed,trials,route=route,**self.cfg)
        self.assertEqual([r["accepted"] for r in d["history"]],[True,False,True,False])
        self.assertEqual(called[2],(["N"],(70,50)))
        self.assertEqual(d["best"]["pose"]["U"],[60,50,90])

    def test_reject_fixed_and_collision(self):
        for patch in ({"J":[30,50,0]},{"H":[20,85,0]},{"U":[90,113,0]},
                      {"U":[21,50,0]},{"U":[60,25,30]}):
            called=[]
            r=improve(self.seed,[dict(patch=patch)],route=lambda *a:called.append(a),**self.cfg)
            self.assertFalse(called)
            self.assertFalse(r["history"][0]["accepted"])
        with self.assertRaises(ValueError):
            improve(self.seed,[],**dict(self.cfg,locked=["absent"]))

    def test_pin_integrity_and_order(self):
        p,rows,nets=project(self.seed["pads"],self.seed["pose"],self.good["patch"])
        self.assertEqual(nets,["N"])
        for j,x in ((0,"U.2"),(1,"GND"),(2,69),(4,13),(6,12),(7,"OVAL")):
            changed=deepcopy(rows);changed[1][j]=x
            r=improve(self.seed,[dict(self.good,pads=changed)],**self.cfg)
            self.assertFalse(r["history"][0]["accepted"],j)
        self.assertTrue(improve(self.seed,[dict(self.good,pads=rows)],**self.cfg)["history"][0]["accepted"])

    def test_failures(self):
        bad=[dict(self.good,R=[wire((20,50),(51,50))]),
             dict(self.good,R=[wire((20,50),(70,50),(-10,50))]),
             dict(self.good,R=[wire((20,50),(70,50),w=3)]),
             dict(self.good,V=[["GND",100,85,12,5]]),
             dict(self.good,issues=["failed"]),
             dict(self.good,outline=[[0,0],[25,25],[40,0]])]
        r=improve(self.seed,bad,**self.cfg)
        self.assertFalse(any(h["accepted"] for h in r["history"]))
        self.assertEqual(r["before"],r["after"])
        self.assertIn("opens",r["history"][0]["reason"])
        self.assertIn("unapproved",r["history"][3]["reason"])

    def test_return_projection(self):
        # Different net on the opposite layer was clear of old route but under the new one.
        self.seed["pads"].append(["K.1","M",62.5,50,6,6,2,"RECT"])
        self.seed["pose"]["K"]=[62.5,50,0]; self.cfg["bodies"]["K"]=[-1,-1,1,1]
        d=improve(self.seed,[self.good],**self.cfg)
        self.assertIn("return worsened",d["history"][0]["reason"])

    def test_validator_and_deepcopy(self):
        def check(previous,new):
            new["pads"].clear()
            return False
        r=improve(self.seed,[self.good],validator=check,**self.cfg)
        self.assertIn("validator",r["history"][0]["reason"])
        self.assertEqual(r["best"]["pose"],self.seed["pose"])
        r=improve(self.seed,[self.good],validator=lambda a,b:True,**self.cfg)
        self.assertTrue(r["history"][0]["accepted"])

    def test_independent_uses_seed_and_accepts_only_winner(self):
        # Changing the order never feeds routes/vias from one attempt into the next.
        seed=deepcopy(self.seed)
        seed["V"]=[["GND",99,20,12,5]]
        trials=[dict(patch={"U":[x,50,90]},extra_nets=["GND"])
                for x in (80,60,70,60)]
        calls=[]
        def route(work,nets,trial):
            calls.append((deepcopy(work["R"]),deepcopy(work["V"])))
            work["V"].clear()
            work["R"]=[wire((20,50),tuple(work["pads"][1][2:4]))]
            return work
        d=improve(seed,trials,route=route,independent=True,**self.cfg)
        self.assertEqual(calls,[(seed["R"],seed["V"])]*4)
        self.assertEqual([h["accepted"] for h in d["history"]],[False,True,False,False])
        self.assertEqual([h["selected"] for h in d["history"]],[False,True,False,False])
        self.assertEqual(d["selected_index"],1)
        self.assertEqual(d["best"]["pose"]["U"],[60,50,90])
        self.assertEqual(d["history"][0]["reason"],"eligible but not selected")
        # Custom ranking applies even when the shortest wiring is not first.
        alt=improve(seed,trials,route=route,independent=True,
                    key=lambda m:(m["turns"],-m["length_mm"]),**self.cfg)
        self.assertEqual(alt["selected_index"],0)

    def test_overlapping_vias_rejected(self):
        for independent in [True,False]:
            for x in (50,60):
                bad=dict(self.good,V=[["GND",50,90,12,5],["GND",x,90,12,5]],extra_nets=["GND"])
                d=improve(self.seed,[bad],independent=independent,**self.cfg)
                self.assertIn("overlapping same-net vias",d["history"][0]["reason"])
                self.assertIsNone(d["selected_index"])
                self.assertEqual(d["best"]["pose"],self.seed["pose"])

    def test_duplicate_reverse_and_partitioned_segments(self):
        for independent in [True,False]:
            for extra in ([wire((70,50),(20,50))],
                          [wire((20,50),(42,50),(70,50))],
                          [wire((49,50),(34,50))]):
                bad=dict(self.good,R=self.good["R"]+extra)
                r=improve(self.seed,[bad],independent=independent,**self.cfg)
                self.assertIn("duplicate same-net track",r["history"][0]["reason"])
                self.assertFalse(r["history"][0]["accepted"])
        # Abutting same-width segments meet without duplicating any interval.
        ok=dict(self.good,R=[wire((20,50),(33,50)),wire((70,50),(33,50))])
        self.assertTrue(improve(self.seed,[ok],**self.cfg)["history"][0]["accepted"])

    def test_diagonal_duplicate_baseline(self):
        seed=deepcopy(self.seed)
        seed["R"].append(wire((56,56),(51,51)))
        with self.assertRaisesRegex(ValueError,"duplicate same-net track"):
            improve(seed,[],**self.cfg)

    def test_round_screw_in_clipped_corner(self):
        self.cfg["outline"]=[[0,0],[120,0],[120,120],[38,120],[0,82]]
        with self.assertRaisesRegex(ValueError,"body beyond outline"):
            improve(self.seed,[],**self.cfg)
        r=improve(self.seed,[self.good],circular_bodies={"H":8},**self.cfg)
        self.assertTrue(r["history"][0]["accepted"])
        with self.assertRaisesRegex(ValueError,"body beyond outline"):
            improve(self.seed,[],circular_bodies={"H":9},**self.cfg)

    def test_circle_gap_keepout_and_radius(self):
        for circles in ({"H":0},{"H":float('nan')},{"Unknown":8}):
            with self.assertRaises(ValueError):
                improve(self.seed,[],circular_bodies=circles,**self.cfg)
        self.cfg["circular_bodies"]={"H":8}
        good=[[(27,97),(30,97),(30,100),(27,100)]]
        d=improve(self.seed,[],body_keepouts=good,**self.cfg)
        self.assertEqual(d["before"],d["after"])
        with self.assertRaisesRegex(ValueError,"body keepout"):
            improve(self.seed,[],body_keepouts=[[(25,95),(30,95),(30,100),(25,100)]],**self.cfg)
        self.seed["pose"]["K"]=[30,90,0]; self.cfg["bodies"]["K"]=[-1,-1,1,1]
        self.seed["pads"].append(["K.1","GND",30,90,2,2,1,"RECT"])
        improve(self.seed,[],body_gap=1,**self.cfg)
        with self.assertRaisesRegex(ValueError,"body conflict"):
            improve(self.seed,[],body_gap=1.01,**self.cfg)
        self.cfg["circular_bodies"]["K"]=1
        with self.assertRaisesRegex(ValueError,"body conflict"):
            improve(self.seed,[],body_gap=1.01,**self.cfg)

if __name__=="__main__":
    unittest.main()


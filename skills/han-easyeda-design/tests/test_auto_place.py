"""Offline, synthetic placement checks. No library login or board mutations."""
from copy import deepcopy
from math import dist
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from auto_place import check_edge_ports, from_geometry, place, project, verify_layout


def simple():
    plan = dict(parts=[dict(ref=r, footprint="test") for r in ("A", "B")],
                rules=dict(groups={"SIG":{"required":["A.1", "B.1"]},
                                   "RET":{"required":["A.2", "B.2"]}}),
                pcb=dict(outline=[[0,0], [400,0], [400,300], [0,300]]))
    cfg = dict(footprints={"test":{"size":[80,40], "pads":{"1":[-28,0,20,24], "2":[28,0,20,24]}}},
               grid=10, edge=10, gap=20, fixed={"A":[100,150,180]},
               net_weights={"RET":0}, limits={"B":[220,130,360,180]})
    return plan, cfg


class Placement(unittest.TestCase):
    def test_visible_top_marking_changes_placement(self):
        plan,cfg = simple()
        cfg["rotations"] = {"B":[0]}
        first = place(plan,cfg)["B"]
        x,y = first[:2]
        plan["pcb"]["labels"] = [dict(text="PIN1", x=x,y=y,reserve_mil=[40,30])]
        other = place(plan,cfg)["B"]
        self.assertGreaterEqual(abs(other[0]-x),80)
        cfg["fixed"]["B"] = first
        with self.assertRaisesRegex(ValueError, "keepout"):
            place(plan,cfg)

    def test_reserved_silk_is_checked_on_readback(self):
        plan,cfg,layout = self.actual()
        plan["pcb"]["designators"] = {"A":dict(x=100,y=60,reserve_mil=[40,20])}
        result=verify_layout(plan,cfg,layout)
        self.assertEqual(result["top_silk_reservations_mil"]["designator A"],[80,50,120,70])
        plan["pcb"]["designators"]["A"]["y"] = 150
        with self.assertRaisesRegex(ValueError, "keepout"):
            verify_layout(plan,cfg,layout)

    def test_bad_silk_envelope(self):
        plan,cfg = simple()
        for bounds in ([0,20],[30,True],[100],[200,40]):
            plan["pcb"]["labels"]=[dict(text="IN",x=50,y=40,reserve_mil=bounds)]
            with self.assertRaises(ValueError):
                place(plan,cfg)
        plan["pcb"]["labels"]=[dict(text="IN",x=x,y=40,reserve_mil=[40,20]) for x in (80,110)]
        with self.assertRaisesRegex(ValueError,"collision"):
            place(plan,cfg)

    def test_manual_plan_readback_checks_top_and_through_pad_centres(self):
        from design_plan import check_copper
        plan,cfg,layout = self.actual()
        p = layout["pads"][0]
        plan["pcb"]["labels"]=[dict(text="X",x=p["x"],y=p["y"],reserve_mil=[10,10])]
        for layer in (1,12):
            p["layer"]=layer
            with self.assertRaisesRegex(ValueError,"inside reserved silk"):
                check_copper(plan["pcb"],layout)
        p["layer"]=2
        check_copper(plan["pcb"],layout)

    def test_library_local_pad_angle_and_hole(self):
        plan = dict(parts=[dict(ref="K1", code="C1"), dict(ref="J1",code="C2")])
        pad = dict(padNumber="2", x=40,y=0, width=60,height=40,rotation=90,
                   layerIds=[1],bbox=dict(minX=20,minY=-30,maxX=60,maxY=30))
        shape = dict(fullBBox=dict(minX=-70,minY=-50,maxX=70,maxY=50),pads=[pad])
        hole = dict(pad, plated=True, holeDiameter=25, layerIds=[1,2,15,16])
        raw = {"C1":{"f":shape},"C2":dict(shape,pads=[hole])}
        cfg = from_geometry(plan,raw)
        self.assertEqual(cfg["footprints"]["K1"]["pads"]["2"], [40,0,40,60])
        self.assertEqual(cfg["pad_layers"], {"K1":1,"J1":12})
        hole["plated"] = False
        with self.assertRaisesRegex(ValueError, "unsupported hole"):
            from_geometry(plan,raw)
        shape["pads"].append(pad)
        with self.assertRaisesRegex(ValueError, "ambiguous pad"):
            from_geometry(plan,raw)

    def test_metric_window_on_board_inset_preserves_exact_candidate(self):
        plan, cfg = simple()
        x = 8 / 0.0254
        cfg["rotations"] = {"B":[0]}
        plan["pcb"]["outline"][1][0] = plan["pcb"]["outline"][2][0] = x + 50
        for lo in (x, x-0.00000009):
            cfg["limits"]["B"] = [lo,150,x,150]
            pose = place(plan, cfg)["B"]
            self.assertTrue(lo <= pose[0] <= x)
            self.assertEqual(pose[1:], [150,0])
        cfg["limits"]["B"] = [x+1e-7,150,x+1e-7,150]
        with self.assertRaisesRegex(ValueError, "stopped at B"):
            place(plan, cfg)

    def test_fractional_snap_does_not_cross_limit(self):
        plan, cfg = simple()
        # Same y as the fixed part, with a strict 120 mil center distance.
        y = 4 / 0.0254
        cfg["fixed"]["A"][1] = y
        cfg["near"] = [["A", "B", 4, 120]]
        cfg["limits"]["B"] = [220,y-1,230,y]
        self.assertEqual(place(plan, cfg)["B"][:2], [220,y])

    def test_zone_weight_is_soft_and_preserves_hard_constraints(self):
        plan, cfg = simple()
        cfg["zones"] = {"B":[340,150,400,180]}
        self.assertEqual(place(plan, dict(cfg, zone_weight=0))["B"], [220,150,0])
        self.assertEqual(place(plan, cfg), place(plan, dict(cfg, zone_weight=20)))
        self.assertEqual(place(plan, dict(cfg, zone_weight=30))["B"], [340,150,0])
        cfg["near"] = [["A", "B", 1, 130]]
        self.assertEqual(place(plan, dict(cfg, zone_weight=100))["B"], [230,150,0])
        for weight in (-1, True, float("nan"), float("inf")):
            with self.subTest(weight=weight), self.assertRaisesRegex(ValueError, "zone_weight"):
                place(plan, dict(cfg, zone_weight=weight))

    def test_net_attraction_and_determinism(self):
        plan, cfg = simple()
        before = deepcopy((plan, cfg))
        a = place(plan, cfg)
        self.assertEqual(a, place(plan, cfg))
        self.assertEqual(a, place(plan, {"placement":cfg, "routing":{"grid":32}}))
        self.assertEqual((plan, cfg), before)
        self.assertEqual(a["A"], [100,150,180])
        self.assertEqual(a["B"], [220,150,0])
        plan["rules"]["groups"] = {"SIG":{"required":["A.1","B.2"]}, "RET":{"required":["A.2","B.1"]}}
        self.assertEqual(place(plan, cfg)["B"], [220,150,180])

    def test_priority_over_net_and_hard_cap(self):
        plan, cfg = simple()
        cfg["near"] = [["A.1", "B.2", 10, 65]]
        poses = place(plan, cfg)
        self.assertEqual(poses["B"], [220,150,180])
        pads = {p["ref"]+"."+p["number"]:(p["x"], p["y"]) for p in project(plan,cfg,poses)["pads"]}
        self.assertLessEqual(dist(pads["A.1"], pads["B.2"]), 65)
        cfg["near"][0][-1] = 63
        with self.assertRaisesRegex(ValueError, "stopped at B"):
            place(plan, cfg)

    def test_off_grid_clearance_and_near_bound_leave_one_mil_window(self):
        plan, cfg = simple()
        cfg["fixed"]["A"][0] = 102.5
        cfg.update(limits={"B":[180,150,238,150]}, rotations={"B":[0]},
                   near=[["A.1","B.1",5,45]])
        # A's right edge, assembly gap and B's left extent require x>=202.5.
        # The hard upper bound on pad separation requires x<=203.5.
        original = deepcopy(cfg)
        self.assertEqual(place(plan,cfg)["B"], [202.5,150,0])
        self.assertEqual(cfg, original)
        with self.assertRaisesRegex(ValueError, "stopped at B"):
            place(plan,dict(cfg,snap=False))
        cfg["near"][0][-1] = 43.999
        with self.assertRaisesRegex(ValueError, "stopped at B"):
            place(plan,cfg)

    def test_off_grid_rotated_part_between_keepouts(self):
        plan, cfg = simple()
        cfg.update(limits={"B":[220,100,220,210]}, rotations={"B":[90]},
                   keepouts=[[200,15,245,92.5],[200,212.5,245,260]])
        # At 90 degrees the 80 mil body is vertical. The only legal y
        # touches both keepout setbacks and lies between 10 mil grid ticks.
        self.assertEqual(place(plan,cfg)["B"],[220,152.5,90])
        cfg["limits"]["B"][3] = 152.49
        with self.assertRaisesRegex(ValueError, "stopped at B"):
            place(plan,cfg)

    def test_critical_escape_avoids_unrelated_body(self):
        plan, cfg = simple()
        plan["parts"].append(dict(ref="D", footprint="marker"))
        cfg["footprints"]["marker"] = {"size":[40,40], "pads":{}}
        cfg["fixed"]["B"] = [300,150,0]
        base = place(plan,cfg)
        self.assertEqual(base["D"][:2], [200,150])
        cfg.update(corridor_costs={"SIG":100}, corridor_margin=9)
        free = place(plan,cfg)
        self.assertGreater(abs(free["D"][1]-150),29)
        # A hard limit wins over this soft cost.
        cfg["limits"]["D"] = [200,150,200,150]
        self.assertEqual(place(plan,cfg)["D"][:2],[200,150])

    def test_relative_offsets_and_pad_dimensions(self):
        plan, cfg = simple()
        cfg["fixed"]["A"] = [110,125,90]
        cfg["footprints"]["A"] = {"bbox":[-32,-20,40,40], "pads":{"1":[-22,8,12,14], "2":[25,8,12,14]}}
        poses = place(plan, cfg)
        doc = project(plan, cfg, poses)
        self.assertTrue(doc["predicted"])
        self.assertEqual(doc["pads"][0], dict(ref="A", number="1", net="SIG", x=102,y=103,width=14,height=12))
        self.assertEqual(poses["B"], [220,130,0])

    def test_keepout_clearance_and_collision(self):
        plan, cfg = simple()
        cfg["keepouts"] = [[180,110,230,190]]
        self.assertGreaterEqual(place(plan,cfg)["B"][0], 270)
        cfg["fixed"]["B"] = [230,150,0]
        with self.assertRaisesRegex(ValueError, "fixed B conflicts"):
            place(plan,cfg)
        cfg["fixed"] = {"A":[43,100,0]}
        with self.assertRaisesRegex(ValueError, "board edge"):
            place(plan,cfg)

    def test_edge_port_local_frame_not_pin_order(self):
        # Two-way screw terminal: the row of pins alone admits two opposite
        # directions. The nominal face offset is from the mechanical model.
        mm = 1/0.0254
        outline = [[0,0],[65*mm,0],[65*mm,50*mm],[0,50*mm]]
        ports = {"X":{"opening":[0,-3.6*mm],"outward":[0,-1],
                      "edge":"right","max_inset":1*mm}}
        pose = {"X":[60.45*mm,10*mm,-90]}
        with self.assertRaisesRegex(ValueError, "X.*right"):
            check_edge_ports(outline,pose,ports)
        pose["X"][2] = 90
        result = check_edge_ports(outline,pose,ports)
        self.assertAlmostEqual(result["X"]["inset_mil"]/mm,0.95,places=6)
        pose["X"][0] -= 0.1*mm
        with self.assertRaisesRegex(ValueError, "X.*inset"):
            check_edge_ports(outline,pose,ports)

    def test_edge_ports_constrain_search_and_fixed_parts(self):
        plan, cfg = simple()
        port = {"opening":[0,-20],"outward":[0,-1],"edge":"right","max_inset":12}
        cfg.pop("limits")
        cfg.update(edge_ports={"B":port},grid=100)
        # No regular grid point fits the narrow band. Rotation 90 presents
        # the local bottom face to the right edge.
        pose = place(plan,cfg)
        self.assertEqual(pose["B"][2],90)
        self.assertTrue(368 <= pose["B"][0] <= 370)
        cfg["fixed"]["B"] = [370,100,-90]
        with self.assertRaisesRegex(ValueError,"B.*right"):
            place(plan,cfg)
        cfg["fixed"]["B"] = [360,100,90]
        with self.assertRaisesRegex(ValueError,"B.*inset"):
            place(plan,cfg)
        with self.assertRaisesRegex(ValueError,"B.*inset"):
            project(plan,cfg,cfg["fixed"])
        cfg["fixed"].pop("B")
        cfg["rotations"] = {"B":[0,180]}
        with self.assertRaisesRegex(ValueError,"B.*right"):
            place(plan,cfg)

    def test_edge_ports_reject_incomplete_evidence(self):
        plan, cfg = simple()
        port = {"opening":[20,0],"outward":[1,0],"edge":"left","max_inset":90}
        for change in ({"edge":"east"},{"outward":[0,0]},{"outward":[1,1]},
                       {"opening":[100,0]},{"max_inset":-2},{"gap":2}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                place(plan,dict(cfg,edge_ports={"A":dict(port,**change)}))
        for missing in port:
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                place(plan,dict(cfg,edge_ports={"A":{k:v for k,v in port.items() if k!=missing}}))
        for ports in ({},{"X":port},None):
            with self.assertRaises(ValueError):
                check_edge_ports(plan["pcb"]["outline"],cfg["fixed"],ports)
        # A bounding box edge cannot certify a cutout on a notched board.
        plan["pcb"]["outline"].insert(1,[200,30])
        with self.assertRaisesRegex(ValueError,"rectangular"):
            place(plan,dict(cfg,edge_ports={"A":port}))

    def test_edge_ports_apply_to_real_readback(self):
        plan,cfg,layout = self.actual()
        self.assertNotIn("edge_ports",verify_layout(plan,cfg,layout))
        cfg["edge_ports"] = {"B":{"opening":[40,0],"outward":[1,0],
                                  "edge":"right","max_inset":140}}
        report = verify_layout(plan,{"placement":cfg},layout)
        self.assertEqual(report["edge_ports"]["B"]["inset_mil"],140)
        layout["placements"]["B"][0] -= 0.02
        with self.assertRaisesRegex(ValueError,"B.*inset"):
            verify_layout(plan,cfg,layout)

    def test_edge_port_axes_and_nonzero_board_origin(self):
        outline = [[-150,100],[150,100],[150,500],[-150,500]]
        for edge, x, y, a in (("left",-120,250,180),("bottom",70,130,-90),
                              ("right",120,360,0),("top",40,470,90)):
            port = {"J":{"opening":[20,8],"outward":[1,0],"edge":edge,"max_inset":10}}
            result = check_edge_ports(outline,{"J":[x,y,a]},port)
            self.assertEqual(result["J"]["inset_mil"],10)
            with self.assertRaisesRegex(ValueError,"inset"):
                check_edge_ports(outline,{"J":[0,300,a]},port)

    def test_body_expands_to_cover_actual_pads(self):
        plan, cfg = simple()
        cfg["footprints"]["test"]["size"] = [20,10]
        cfg["fixed"]["A"] = [35,120,0]
        with self.assertRaisesRegex(ValueError, "fixed A conflicts"):
            place(plan,cfg)

    def test_concave_edge_crosses_body_without_catching_corners(self):
        plan, cfg = simple()
        plan["pcb"]["outline"] = [[0,0],[400,0],[400,300],[115,300],[115,155],[105,155],[105,300],[0,300]]
        with self.assertRaisesRegex(ValueError, "fixed A"):
            place(plan, cfg)
        cfg["fixed"]["A"] = [100,120,0]
        self.assertEqual(place(plan,cfg)["A"], [100,120,0])

    def test_backtracking_recovers_constrained_space(self):
        plan, cfg = simple()
        cfg.update(fixed={}, order=["A","B"], zones={"A":[200,100,200,100]},
                   limits={"B":[200,100,200,100]}, rotations={"A":[0], "B":[0]})
        # Both would prefer the same place. B has exactly one legal anchor.
        cfg["near"] = []
        cfg["net_weights"]["SIG"] = 0
        cfg["grid"] = 100
        poses = place(plan,cfg)
        self.assertEqual(poses["B"], [200,100,0])
        self.assertNotEqual(poses["A"][:2], poses["B"][:2])
        cfg["budget"] = 2
        with self.assertRaisesRegex(ValueError, "after 2 trials"):
            place(plan,cfg)

    def test_invalid_inputs_fail_closed(self):
        plan, cfg = simple()
        for update in ({"near":[["A.7","B.1",20]]}, {"grid":0}, {"edge":float("nan")},
                       {"fixed":{"Unknown":[2,3,0]}}, {"order":["B","B"]},
                       {"rotations":{"B":[45]}}, {"net_weights":{"SGI":1}}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                place(plan, {**cfg, **update})
        cfg["footprints"]["test"]["pads"].pop("2")
        with self.assertRaisesRegex(ValueError, "missing numbered pad"):
            place(plan,cfg)

    def actual(self):
        plan, cfg = simple()
        plan["pcb"]["layers"] = 2
        cfg["near"] = [["B.1", "A.1", 1, 64]]
        cfg["pad_layers"] = {"A":1, "B":1}
        poses = place(plan, cfg)
        plan["pcb"]["placements"] = poses
        layout = deepcopy(project(plan,cfg,poses))
        layout.pop("predicted")
        layout["layers"] = 2
        for i,p in enumerate(layout["pads"]):
            p.update(id=f"pad-{i}",layer=1)
        return plan, cfg, layout

    def test_measurement_report_with_rounding(self):
        plan, cfg, layout = self.actual()
        layout["pads"][0]["x"] += 0.039
        result = verify_layout(plan,cfg,layout)
        self.assertEqual(result["max_axis_error_mil"], 0.039)
        self.assertEqual(result, verify_layout(plan, {"placement":cfg}, layout))
        self.assertEqual(result["near"][0]["center_distance_mil"], 63.961)
        layout["pads"][0]["x"] -= 0.045
        with self.assertRaisesRegex(ValueError, "measured near distance"):
            verify_layout(plan,cfg,layout)

    def test_near_rechecked_on_real_pad_centers_without_mixing_frames(self):
        plan, cfg, layout = self.actual()
        # Both planned and actual pad separation are exactly 64 mil. Combining
        # the measured anchor and nominal pad offset would fabricate 64.039.
        layout["placements"]["B"][0] += 0.039
        report = verify_layout(plan,{"placement":cfg},layout)
        self.assertEqual(report["near"][0]["center_distance_mil"],64)
        # A real excess must still fail even inside the readback tolerance.
        layout["pads"][2]["x"] += 0.001
        with self.assertRaisesRegex(ValueError, "measured near distance"):
            verify_layout(plan,cfg,layout)

    def test_corrected_readback_does_not_hide_bad_planned_distance(self):
        plan, cfg, layout = self.actual()
        plan["pcb"]["placements"]["B"][0] += 0.039
        with self.assertRaisesRegex(ValueError, "near distance"):
            verify_layout(plan,cfg,layout)

    def test_measurement_rejects_stale_or_synthetic_data(self):
        plan, cfg, layout = self.actual()
        with self.assertRaisesRegex(ValueError, "predicted"):
            verify_layout(plan,cfg,project(plan,cfg,layout["placements"]))
        for fields in [{"x":123.0},{"number":"2"},{"net":"BAD"},{"layer":12},{"id":"pad-1"}]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                changed = deepcopy(layout)
                changed["pads"][0].update(fields)
                verify_layout(plan,cfg,changed)
        layout["placements"]["A"][2] = 90
        with self.assertRaisesRegex(ValueError, "placement changed"):
            verify_layout(plan,cfg,layout)

    def test_recheck_actual_pad_envelope_at_hard_keepout(self):
        plan, cfg, layout = self.actual()
        cfg["footprints"]["test"]["size"] = [76,40]
        cfg["keepouts"] = [[158,135,162,165]]
        self.assertEqual(verify_layout(plan,cfg,layout)["status"], "match")
        # Readback rounding is within tolerance, but A.1's right edge is now
        # 19.961 mil from the keepout. The assembly gap must stay at 20 mil.
        layout["pads"][0]["x"] += 0.039
        with self.assertRaisesRegex(ValueError, "fixed A conflicts"):
            verify_layout(plan,cfg,layout)

    def test_readback_cannot_override_pad_envelope(self):
        plan, cfg, layout = self.actual()
        for fields in ({"width":1}, {"h":20}, {"w":120,"h":24}):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "dimensions.*A.1"):
                changed = deepcopy(layout)
                changed["pads"][0].update(fields)
                verify_layout(plan,cfg,changed)

    def test_layer_ids_and_per_pin_mapping(self):
        plan, cfg, layout = self.actual()
        cfg["pad_layers"] = {"A.1":1, "A.2":1, "B":1}
        layout["layerIds"] = [2,1]
        self.assertEqual(verify_layout(plan,cfg,layout)["status"], "match")
        for ids in ([1,2,15,16], [1,1], [1,15], [True,2]):
            with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, "layer IDs"):
                verify_layout(plan,cfg,dict(layout,layerIds=ids))
        plan["pcb"]["layers"] = layout["layers"] = 4
        layout["layerIds"] = [1,15,16,2]
        self.assertEqual(verify_layout(plan,cfg,layout)["status"], "match")
        for hints in ({"A.9":1}, {"A.1":True}):
            with self.subTest(hints=hints), self.assertRaisesRegex(ValueError, "pad_layers"):
                verify_layout(plan,dict(cfg,pad_layers=hints),layout)
        layout["pads"][0]["layer"] = 12
        with self.assertRaisesRegex(ValueError, "layer changed for A.1"):
            verify_layout(plan,cfg,layout)

    def test_unknown_fixed_ref_in_changed_config(self):
        plan, cfg, layout = self.actual()
        cfg["fixed"]["J5"] = [180,120,90]
        with self.assertRaisesRegex(ValueError, "unknown part in fixed"):
            verify_layout(plan,cfg,layout)

    def test_pads_not_matching_grid_and_snap_optout(self):
        plan, cfg = simple()
        cfg["fixed"]["A"][1] = 152.5
        self.assertEqual(place(plan, cfg)["B"][1], 152.5)
        cfg["snap"] = False
        self.assertEqual(place(plan, cfg)["B"][1], 150)


if __name__ == "__main__":
    unittest.main(verbosity=2)

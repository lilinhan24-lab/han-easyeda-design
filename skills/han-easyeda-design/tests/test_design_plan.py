"""Offline preflight tests on the supplied drawing plan and in-memory variants."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from design_plan import validate


class DesignPlan(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads((ROOT / "assets/rc-demo.json").read_text(encoding="utf-8-sig"))

    def reject(self, path, replacement):
        data = deepcopy(self.plan)
        obj = data
        for name in path[:-1]:
            obj = obj[name]
        obj[path[-1]] = replacement
        with self.subTest(path=path, value=replacement), self.assertRaises(ValueError):
            validate(data)

    def test_demo_is_read_only(self):
        baseline = deepcopy(self.plan)
        validate(self.plan)
        self.assertEqual(self.plan, baseline)

    def test_inner_layers_and_indirect_connections(self):
        pcb = self.plan["pcb"]
        pcb["layers"] = 4
        pcb["pours"][0]["layer"] = 15
        pcb["pours"].append(dict(pcb["pours"][0], layer=16))
        pcb["routes"] = [dict(net="GND", layer=15, width=9, points=[[550, 190], [560, 190]])]
        validate(self.plan)
        self.reject(("pcb", "layers"), 2)
        self.reject(("pcb", "pours", 0, "layer"), 17)
        pcb["routes"] = []
        validate(self.plan)

    def test_parts_and_view(self):
        for field, value in (("ref", "R1"), ("code", "R1"), ("code", "C0"), ("mpn", ""),
                             ("footprint", "wrong"), ("x", float("inf")), ("rotation", True),
                             ("mirror", 1), ("subPart", float("nan"))):
            self.reject(("parts", 0, field), value)
        self.reject(("view",), [500, 200, 1, 2])
        self.reject(("view",), [1, 2, 3])
        self.reject(("view",), [1, 2, 3, 4])
        self.reject(("pcb", "placements"), {"J1": [125, 250, 0]})

    def test_wires_and_explicit_junctions(self):
        self.reject(("wires", 0, "points", 0), "J9.1")
        self.reject(("wires", 0, "points", 0), "J1.2")
        self.reject(("wires", 0, "points", 0), [395, 500])
        self.reject(("wires", 2, "points", 1), [619, 500])
        self.reject(("wires", 2, "branch"), False)
        self.reject(("wires", 3, "branch"), True)
        self.reject(("wires", 3, "points", 2), [620, 500])
        self.reject(("rules", "no_connect"), ["C1.1"])
        self.reject(("rules", "no_connect"), ["X9.1"])
        self.plan["rules"]["no_connect"] = ["J2.3"]
        validate(self.plan)
        self.reject(("wires", 1, "points", 2), "J2.3")

    def test_explicit_remote_label_is_not_a_branch(self):
        self.plan["wires"][2] = {"net":"VOUT","points":["C1.2",[725,450]],"label":True}
        validate(self.plan)
        self.reject(("wires",2,"label"),False)
        self.reject(("wires",2,"branch"),True)
        self.reject(("wires",2,"points"),["C1.2",[620,500]])
        self.reject(("wires",0,"label"),True)

    def test_subpart_must_be_a_name(self):
        self.reject(("parts", 0, "subPart"), 1)
        self.reject(("parts", 0, "subPart"), " ")

    def test_top_designator_set_and_bounds(self):
        self.reject(("pcb","designators"), {"J1":{"x":12,"y":120,"size":30,"stroke":5}})
        self.plan["pcb"]["designators"] = {p["ref"]:{"x":20+80*i,"y":80,"size":30,"stroke":5}
                                          for i,p in enumerate(self.plan["parts"])}
        validate(self.plan)
        self.reject(("pcb","designators","R1","x"),-1)
        self.reject(("pcb","designators","J1","stroke"),0)

    def test_same_center_silk_is_rejected(self):
        labels = self.plan["pcb"]["labels"]
        self.reject(("pcb","labels",1),dict(labels[0],text="different text"))
        refs = {p["ref"]:dict(x=25+100*i,y=70,size=30,stroke=5)
                for i,p in enumerate(self.plan["parts"])}
        refs["R1"].update(x=labels[0]["x"],y=labels[0]["y"])
        self.reject(("pcb","designators"),refs)

    def test_protected_route_preflight(self):
        self.plan["pcb"]["reference_check"] = dict(protect_return=["VIN"],ground="GND")
        validate(self.plan)
        self.reject(("pcb","reference_check","protect_return"),["UNKNOWN"])
        self.reject(("pcb","reference_check","protect_return"),[])
        self.reject(("pcb","reference_check","ground"),"VOUT")
        self.reject(("pcb","routes",0,"layer"),2)
        self.reject(("pcb","vias",0),dict(x=100,y=100,net="VIN",hole=12,diameter=25))

    def test_two_layer_requires_both_pours_on_board(self):
        pours=self.plan["pcb"]["pours"]
        self.reject(("pcb","pours"),pours[:1])
        self.reject(("pcb","pours"),pours[1:])
        self.reject(("pcb","pours",1,"polygon"),[[901,10],[955,10],[955,22]])

    def test_board_geometry(self):
        self.reject(("pcb", "layers"), 3)
        self.reject(("pcb", "outline"), [[0, 0], [900, 470], [0, 470], [900, 0]])
        self.reject(("pcb", "placements", "C1"), [1000, 200, 90])
        self.reject(("pcb", "placements", "C1"), [550, 200])
        self.reject(("pcb", "placements", "C1"), [550, float("nan"), 90])
        self.reject(("pcb", "pours", 0, "polygon"), [[30, 20], [30, 50], [30, 70]])
        self.reject(("pcb", "pours", 0, "layer"), 15)
        self.reject(("pcb", "labels", 0, "stroke"), 0)

    def test_bad_endpoints_and_vias(self):
        self.reject(("pcb", "routes", 0, "net"), "GND")
        self.reject(("pcb", "routes", 0, "points", 0), "R1.2")
        self.reject(("pcb", "routes", 0, "points", 0), "J1.99")
        self.reject(("pcb", "routes", 1, "points", 1), [550, 190])
        self.reject(("pcb", "routes", 2, "points", 1), [550, True])
        self.reject(("pcb", "routes", 0, "layer"), 15)
        self.reject(("pcb", "routes", 0, "width"), 0)
        self.reject(("pcb", "vias", 0, "hole"), 26)
        self.reject(("pcb", "vias", 0, "net"), "VIN")
        self.reject(("pcb", "vias", 0, "hole"), -1)
        self.reject(("pcb", "vias", 0, "x"), -1)

    def test_full_trace_width_and_layers(self):
        pcb = self.plan["pcb"]
        a = dict(net="VIN", layer=1, width=12, points=[[100,100],[300,100]])
        b = dict(net="VOUT", layer=1, width=8, points=[[200,60],[200,150]])
        pcb["routes"] = [a, b]
        with self.assertRaisesRegex(ValueError, "VIN.*VOUT"):
            validate(self.plan)
        b["layer"] = 2
        validate(self.plan)  # distinct copper layers
        b.update(layer=1, points=[[100,110],[300,110]])
        with self.assertRaisesRegex(ValueError, "contact"):
            validate(self.plan)  # touching, despite no shared centreline points
        b["points"] = [[100,111],[300,111]]
        validate(self.plan)  # no fabricated process clearance
        b.update(net="VIN", points=[[110,100],[310,100]])
        validate(self.plan)

    def test_outline_uses_entire_path_and_drill_land(self):
        pcb = self.plan["pcb"]
        trace = dict(net="VIN", layer=1, width=8, points=[[3,120],[300,120]])
        pcb["routes"] = [trace]
        with self.assertRaisesRegex(ValueError,"outline"):
            validate(self.plan)
        trace["points"][0][0] = 4
        validate(self.plan)
        self.reject(("pcb","vias",0,"y"),42)
        # A notch between two inside vertices.
        pcb["outline"] = [[0,30],[175,30],[175,180],[230,180],[230,30],[900,30],[900,470],[0,470]]
        with self.assertRaisesRegex(ValueError,"outline"):
            validate(self.plan)

    def test_through_via_on_every_copper_layer(self):
        pcb = self.plan["pcb"]
        pcb["layers"] = 4
        for layer in (1,2,15,16):
            pcb["routes"] = [dict(net="VIN", layer=layer, width=8, points=[[500,174],[600,174]])]
            with self.subTest(layer=layer), self.assertRaisesRegex(ValueError,"contact"):
                validate(self.plan)
        pcb["routes"] = []
        pcb["vias"].append(dict(pcb["vias"][0], x=575, net="VOUT"))
        with self.assertRaisesRegex(ValueError,"contact"):
            validate(self.plan)


if __name__ == "__main__":
    unittest.main(verbosity=2)

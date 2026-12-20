"""Bind an electrical calculation to the selected parts and required endpoints."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from sizing_plan import check


def led():
    plan = json.loads((ROOT/"assets/stm32-intent.json").read_text("utf-8-sig"))
    plan["sizing"] = [dict(
        source="Illustrative assumptions for the Rev A indicator",
        pin_nets={"R2.1":"3V3", "R2.2":"LED_A"},
        spec=dict(kind="led_series", ref="R2", supply_v=[3.3,3.3],
                  forward_v=[1.8,2.4], current_ma=[0.8,1.6],
                  candidates_ohm=[680,1000,1500], tol_pct=1, max_power_mw=50))]
    return plan


def divider():
    return {"rules":{"parts":{"R1":{"Value":"5K"}, "R2":{"Value":"10kΩ"}},
                     "groups":{"IN":{"required":["J1.1","R1.1"]},
                               "TAP":{"required":["R1.2","R2.1","J2.1"]},
                               "GND":{"required":["J2.2","R2.2"]}}},
            "sizing":[dict(
                source="Model with 10 kΩ load",
                pin_nets={"R1.1":"IN","R1.2":"TAP","R2.1":"TAP","R2.2":"GND"},
                spec=dict(kind="loaded_divider", supply_v=[5,5], output_v=[2.4,2.6],
                          load_ohm=[10000,10000], max_input_ma=1,
                          top=dict(ref="R1",candidates_ohm=[5000,10000],tol_pct=0,max_power_mw=10),
                          bottom=dict(ref="R2",candidates_ohm=[10000],tol_pct=0,max_power_mw=20)))]}


class PlanSizing(unittest.TestCase):
    def test_absent_sizing_needs_nothing(self):
        with patch.dict(sys.modules,{"component_sizing":None}):
            self.assertEqual(check({}),[])
            self.assertEqual(check({"sizing":[]}),[])

    def test_nominal_and_worst_case_margins(self):
        p=led()
        before=deepcopy(p)
        row,=check(p)
        self.assertEqual(before,p)
        self.assertEqual(row["values_ohm"],{"R2":1000})
        self.assertAlmostEqual(row["current_margin_ma"][0],900/1010-.8)
        self.assertAlmostEqual(row["current_margin_ma"][1],1.6-1500/990)
        self.assertAlmostEqual(row["power_margin_mw"]["R2"],50-2250/990)
        self.assertNotIn("candidates",row)
        json.dumps(row,allow_nan=False)

    def test_other_feasible_values_do_not_clear_the_selected_one(self):
        for value, error in (("680R","above maximum"),("1k5","below minimum"),("910Ω","not a candidate")):
            p=led()
            p["rules"]["parts"]["R2"]["Value"]=value
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,error):
                check(p)

    def test_no_solution_and_no_unchecked_power(self):
        p=led()
        p["sizing"][0]["spec"]["max_power_mw"]=1
        with self.assertRaisesRegex(ValueError,"R2.*power"):
            check(p)

    def test_value_syntax_and_single_choice(self):
        for value in ("1K","1.0 kΩ","1k0",["1000Ω"],"1000R","1000 ohm"):
            p=led()
            p["rules"]["parts"]["R2"]["Value"]=value
            with self.subTest(value=value):
                self.assertEqual(check(p)[0]["values_ohm"]["R2"],1000)
        for value in (None,["1k","680R"],"1m","1k ±1%","1k/1.5k","1uF","1e3","102","1000RΩ",True,0):
            p=led()
            p["rules"]["parts"]["R2"]["Value"]=value
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,"R2.*Value"):
                check(p)

    def test_explicit_pin_networks_required(self):
        for mapping in ({"R2.1":"3V3"},{"R2.1":"LED_A","R2.2":"3V3"},
                        {"R2.1":"3V3","R2.2":"LED_A","D1.1":"LED_A"}):
            p=led()
            p["sizing"][0]["pin_nets"]=mapping
            with self.subTest(mapping=mapping),self.assertRaisesRegex(ValueError,"pin_nets"):
                check(p)
        p=led()
        group=p["rules"]["groups"]["3V3"]
        group["required"].remove("R2.1")
        group["allow"]=["R2.1"]
        with self.assertRaisesRegex(ValueError,"R2"):
            check(p)

    def test_divider_requires_matching_pair_and_reports_headroom(self):
        p=divider()
        row,=check(p)
        self.assertEqual(row["output_v"],[2.5,2.5])
        self.assertAlmostEqual(row["output_margin_v"][0],.1)
        self.assertEqual(row["input_margin_ma"],.5)
        self.assertEqual(row["power_margin_mw"],{"R1":8.75,"R2":19.375})
        p["rules"]["parts"]["R1"]["Value"]="10k"
        with self.assertRaisesRegex(ValueError,"output_v"):
            check(p)

    def test_reject_shorted_or_disjoint_resistors(self):
        for target in ("IN","GND","OTHER"):
            p=divider()
            p["rules"]["groups"]["TAP"]["required"].remove("R2.1")
            p["rules"]["groups"].setdefault(target,{"required":["J3.1"]})["required"].append("R2.1")
            p["sizing"][0]["pin_nets"]["R2.1"]=target
            if target=="IN":  # parallel upper and lower arms
                p["rules"]["groups"]["GND"]["required"].remove("R2.2")
                p["rules"]["groups"]["TAP"]["required"].append("R2.2")
                p["sizing"][0]["pin_nets"]["R2.2"]="TAP"
            with self.subTest(target=target),self.assertRaises(ValueError):
                check(p)

    def test_invalid_requests_are_not_silently_ignored(self):
        for plan in (None,[],{"sizing":None},{"sizing":{}},{"sizing":"led_series"}):
            with self.subTest(plan=plan),self.assertRaises(ValueError):
                check(plan)
        for item in (None, [], "", {}, dict(led()["sizing"][0],source=" "),
                     dict(led()["sizing"][0],extra=True),dict(led()["sizing"][0],spec={})):
            p=led()
            p["sizing"].append(item)
            with self.subTest(item=item),self.assertRaisesRegex(ValueError,r"sizing\[1\]"):
                check(p)


if __name__=="__main__":
    unittest.main()

"""Exercise the documented schematics, including impossible component choices."""
from itertools import product
import json
import math
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from size_active import evaluate
from sizing_plan import check


def example(kind, **changes):
    doc = (ROOT/"references"/"size-active.md").read_text(encoding="utf-8-sig")
    rows = [json.loads(s) for s in re.findall(r"```json\s*(.*?)\s*```",doc,re.S)]
    return {**next(row for row in rows if row["kind"] == kind), **changes}


def opamp(**changes):
    return evaluate(example("opamp_noninv", **changes))["candidates"][0]


def gate(**changes):
    args = dict(gate_ohm=[10],pulldown_ohm=[10000])
    return evaluate(example("mosfet_gate", **{**args, **changes}))["candidates"][0]


class Noninverting(unittest.TestCase):
    def test_same_dc_gain_different_stability_screen(self):
        rows = evaluate(example("opamp_noninv"))["candidates"]
        self.assertEqual([r["values_ohm"] for r in rows if r["pass"]],[{"R1":9090,"R2":1010}])
        self.assertAlmostEqual(rows[0]["gain_vv"][1],rows[-1]["gain_vv"][1])
        self.assertAlmostEqual(rows[0]["noise_gain_zero_min_hz"]/rows[-1]["noise_gain_zero_min_hz"],100)
        self.assertEqual(rows[-1]["reasons"],["input capacitance zero may affect stability"])

    def test_ti_cookbook_nominal_sine(self):
        r = opamp(tol_pct=0,input_error_mv=0,gbw_hz=[3e6,3e6])
        self.assertEqual(r["output_v"],[-10,10])
        self.assertAlmostEqual(r["required_slew_v_us"],2*math.pi*0.2)
        self.assertEqual(r["estimated_bw_hz"],[300000,300000])
        self.assertAlmostEqual(r["peak_output_ma"],1+1000/1010)
        self.assertAlmostEqual(r["power_peak_mw"]["R1"],81000/9090)

    def test_negative_signal_and_asymmetric_rails(self):
        r = opamp(vin_v=[-1,-0.5],common_mode_v=[-1,1], output_swing_v=[-10,12])
        self.assertLess(r["output_v"][0],-10)
        self.assertGreater(r["output_v"][1],-5)
        self.assertLess(r["output_v"][1],0)
        self.assertIn("input outside common_mode_v",r["reasons"])
        self.assertIn("output outside output_swing_v",r["reasons"])

    def test_independent_limits(self):
        for key,v,reason in (("gain_vv",[10,10],"gain_vv"),("min_stable_gain_vv",10,"noise gain"),
                             ("max_output_ma",1.5,"feedback"),("max_power_mw",8,"power"),
                             ("slew_v_us",1,"slew"),("min_bw_hz",250000,"bandwidth")):
            with self.subTest(key=key):
                r=opamp(**{key:v})
                self.assertFalse(r["pass"])
                self.assertIn(reason,' '.join(r["reasons"]))


class GateDriver(unittest.TestCase):
    def test_document_example_and_energy(self):
        rows = evaluate(example("mosfet_gate"))["candidates"]
        self.assertEqual([r["values_ohm"] for r in rows if r["pass"]],[{"R3":10,"R4":10000}])
        selected=rows[4]
        self.assertAlmostEqual(selected["charge_power_mw"],36)
        self.assertAlmostEqual(selected["gate_supply_budget_mw"],36+144000/9900)
        self.assertAlmostEqual(selected["gate_hiz_max_v"],0.101)
        self.assertIn("driver demand exceeds max_source_a",rows[1]["reasons"])
        self.assertIn("exceeds max_miller_off_ns",rows[7]["reasons"])
        self.assertIn("high-Z leakage exceeds max_off_v",rows[5]["reasons"])
        self.assertIn("pulldown exceeds max_pulldown_mw",rows[3]["reasons"])

    def test_kcl_at_external_gate_all_corners(self):
        # Solve nodal equations directly, independent of the implementation's
        # Thevenin equivalent and choice of worst-case parameter directions.
        r = gate()
        on, off = [], []
        for v, a, b, i, m, g, p in product([11,12],[1,2],[.5,1],[.5,1],[4,5],[9.9,10.1],[9900,10100]):
            node_on = (v/(a+g)+m/i)/(1/(a+g)+1/p+1/i)
            node_off = (m/i)/(1/(b+g)+1/p+1/i)
            on.append(8*i/(node_on-m))
            off.append(8*i/(m-node_off))
        self.assertAlmostEqual(r["miller_on_ns"],max(on))
        self.assertAlmostEqual(r["miller_off_ns"],max(off))

    def test_plateau_not_reached(self):
        r=gate(drive_v=[4.5,12])
        self.assertFalse(r["pass"])
        self.assertIsNone(r["miller_on_ns"])
        self.assertIn("DC gate voltage below min_on_v",r["reasons"])
        json.dumps(r,allow_nan=False)

    def test_prohibited_charge_time_and_voltage(self):
        r=gate(switching_hz=30e6,max_vgs_v=11)
        self.assertIn("Miller intervals consume switching period",r["reasons"])
        self.assertIn("drive exceeds max_vgs_v",r["reasons"])
        self.assertIn("gate supply exceeds max_gate_supply_mw",r["reasons"])

    def test_zero_internal_resistance(self):
        r=gate(internal_gate_ohm=[0,0],driver_source_ohm=[0,0],driver_sink_ohm=[0,0])
        self.assertAlmostEqual(r["peak_source_a"],12/9.9)
        self.assertAlmostEqual(r["peak_sink_bound_a"],12/9.9)


class Invalid(unittest.TestCase):
    def test_malformed_limits(self):
        for bad in (dict(tol_pct=100),dict(hiz_leak_ua=-1),dict(qgd_nc=31),dict(miller_v=[6,5]),
                    dict(gate_ohm=[1,1]),dict(gate_ref='R4'),dict(internal_gate_ohm=[0,True]),
                    dict(qg_nc=float('inf')),dict(max_off_v=5),dict(switching_hz=0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                gate(**bad)
        for bad in (dict(vin_v=[1,1]),dict(ground_ohm=[]),dict(min_bw_hz=5000),
                    dict(gbw_hz=[True,3e6]),dict(cin_pf=0),dict(c_in=1),dict(ground_ref='R.1')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                opamp(**bad)


class PlannedTopology(unittest.TestCase):
    def plan(self, kind, parts, ports, groups):
        pins = {ep:net for net,members in groups.items() for ep in members if ep.split('.')[0] in parts}
        return dict(sizing=[dict(source='assumptions',spec=example(kind),ports=ports,pin_nets=pins)],
                    rules=dict(parts={ref:dict(Value=v) for ref,v in parts.items()},
                               groups={net:dict(required=members) for net,members in groups.items()}))

    def test_schematic_catches_positive_feedback(self):
        ports = {"input":"U1.3","inverting":"U1.2","output":"U1.1","return":"J1.1"}
        p = self.plan('opamp_noninv',{'R1':'9K09','R2':'1K01'},ports,
                      dict(OUT=['U1.1','R1.1'],NEG=['U1.2','R1.2','R2.1'],
                           IN=['J1.2','U1.3'],GND=['J1.1','R2.2']))
        self.assertTrue(check(p)[0]['pass'])
        ports['input'],ports['inverting']=ports['inverting'],ports['input']
        with self.assertRaises(ValueError):
            check(p)

    def test_schematic_catches_pulldown_on_driver_side(self):
        p = self.plan('mosfet_gate',{'R3':'10R','R4':'10k'},
                      dict(drive='U1.5',gate='Q1.1',source='Q1.3'),
                      dict(DRV=['U1.5','R3.1'],GATE=['Q1.1','R3.2','R4.1'],GND=['Q1.3','R4.2']))
        self.assertTrue(check(p)[0]['pass'])
        p['rules']['groups']['GATE']['required'].remove('R4.1')
        p['rules']['groups']['DRV']['required'].append('R4.1')
        p['sizing'][0]['pin_nets']['R4.1']='DRV'
        with self.assertRaises(ValueError):
            check(p)


if __name__=="__main__":
    unittest.main()

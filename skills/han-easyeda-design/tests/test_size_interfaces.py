"""Run the two published examples, edge cases and mismatched test conditions."""
from copy import deepcopy
import json
from math import log
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from component_sizing import evaluate

SPECS = {}
for block in re.findall(r'`{3}json\s*(.*?)\s*`{3}',
                        (ROOT/'references/size-interfaces.md').read_text('utf-8-sig'),re.S):
    spec = json.loads(block)
    SPECS[spec['kind']] = spec


def line(**kwargs):
    s = dict(SPECS['i2c_pullup'], candidates_ohm=[2200])
    return evaluate(dict(s,**kwargs))['candidates'][0]


def device(**kwargs):
    s = deepcopy(SPECS['tvs'])
    s['candidates'] = [dict(s['candidates'][0],**kwargs)]
    return evaluate(s)['candidates'][0]


class I2C(unittest.TestCase):
    def test_published_candidates(self):
        a,b,c = evaluate(SPECS['i2c_pullup'])['candidates']
        self.assertIn('sink current',a['reasons'][0])
        self.assertTrue(b['pass'])
        self.assertEqual(b['values_ohm'],{'R3':2200})
        self.assertAlmostEqual(b['rise_ns'][1],259.331438,places=5)
        self.assertIn('rise time too long',c['reasons'])

    def test_zero_leakage_and_tolerance(self):
        row = line(leakage_ua=0,tol_pct=0,bus_pf=[100,100],parallel_ohm=[])
        self.assertEqual(row['effective_ohm'],[2200,2200])
        self.assertAlmostEqual(row['rise_ns'][0],220*log(7/3))
        self.assertEqual(*row['rise_ns'])
        self.assertAlmostEqual(row['sink_at_vol_ma'],3100/2200)

    def test_all_pullups_contribute_at_each_corner(self):
        row = line(parallel_ohm=[dict(ohm=2200,tol_pct=1)]*2)
        self.assertEqual(row['effective_ohm'][0],726)
        self.assertAlmostEqual(row['effective_ohm'][1],2222/3)
        self.assertLess(row['sink_margin_ma'],0)
        self.assertFalse(row['pass'])

    def test_modes_and_fast_minimum(self):
        self.assertIn('rise time too short',line(bus_pf=[10,10])['reasons'])
        self.assertIn('clock exceeds mode limit',line(mode='standard')['reasons'])
        self.assertTrue(line(mode='standard',clock_khz=100,bus_pf=[100,400])['pass'])
        self.assertIn('rise time too long',line(mode='fast_plus',clock_khz=1000)['reasons'])
        self.assertIn('bus capacitance exceeds mode limit',line(bus_pf=[90,401])['reasons'])

    def test_unreachable_and_budget(self):
        row = line(leakage_ua=1000)
        self.assertIsNone(row['rise_ns'][1])
        self.assertFalse(row['pass'])
        json.dumps(row,allow_nan=False)
        self.assertIn('pull-up exceeds max_power_mw at 0 V',line(max_power_mw=5)['reasons'])

    def test_invalid_conditions(self):
        for kw in (dict(candidates_ohm=[10,10.0]),dict(tol_pct=100),dict(clock_khz=True),
                   dict(parallel_ohm=[{'ohm':2000}]),dict(supply_v=[1.8,2]),
                   dict(bus_pf=[100,99]),dict(mode='ultrafast'),dict(tol_percent=1)):
            with self.subTest(kw=kw),self.assertRaises(ValueError):
                line(**kw)


class Surge(unittest.TestCase):
    def test_published_candidates_and_dynamic_clamp(self):
        a,b = evaluate(SPECS['tvs'])['candidates']
        self.assertEqual(a['supplier_parts'],{'D3':'C900000001'})
        self.assertTrue(a['pass'])
        self.assertEqual(a['linear_check_v'],8.5)
        self.assertEqual(a['pin_range_v'],[-1.8,8.8])
        self.assertEqual(a['pin_margin_v'],[.2,.2])
        self.assertIn('positive pin limit exceeded',b['reasons'])
        self.assertFalse(device(rdyn_max_ohm=.6)['pass'])

    def test_reject_out_of_condition_without_voltage_estimate(self):
        for kw in (dict(waveform='10/1000us'),dict(waveform='TLP'),dict(prebias_v=3.3),
                   dict(temperature_c=[30,80]),dict(clamp_at_a=[6,4]),dict(clamp_at_a=[5,3])):
            with self.subTest(kw=kw):
                row=device(**kw)
                self.assertFalse(row['pass'])
                self.assertNotIn('pin_range_v',row)

    def test_each_bound_is_independent(self):
        for kw in (dict(rated_peak_a=[4,10]),dict(rated_peak_a=[10,3]),dict(basis='typical'),
                   dict(basis='estimate'),dict(vrwm_v=3.5),dict(clamp_max_v=[8,1.8]),
                   dict(cap_max_pf=13),dict(leak_max_ua=1.1)):
            with self.subTest(kw=kw):
                self.assertFalse(device(**kw)['pass'])

    def test_no_inference_from_only_dynamic_resistance(self):
        for key in ('clamp_max_v','vbr_max_v','rdyn_max_ohm','prebias_v'):
            s=deepcopy(SPECS['tvs'])
            del s['candidates'][0][key]
            with self.subTest(key=key),self.assertRaises(ValueError):
                evaluate(s)

    def test_signs_duplicates_and_boundaries(self):
        self.assertTrue(device(clamp_max_v=[8.7,1.7],rated_peak_a=[5,4])['pass'])
        for kw in (dict(clamp_max_v=[8,-1.7]),dict(supplier_part='X1'),dict(supplier_part='C 2'),
                   dict(temperature_c=[70,-10]),dict(basis='yes'),dict(leak_max_ua=float('inf'))):
            with self.subTest(kw=kw),self.assertRaises(ValueError):
                device(**kw)
        s = deepcopy(SPECS['tvs'])
        s['candidates']*=2
        with self.assertRaisesRegex(ValueError,'duplicate'):
            evaluate(s)


if __name__=='__main__':
    unittest.main()

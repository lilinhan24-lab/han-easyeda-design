"""Physical unit checks, failure cases and manufacturer examples for size_caps."""
import json
from pathlib import Path
import re
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from size_caps import evaluate


def bank():
    return dict(kind='decoupling',refs=['C1','C2'],step_ma=80,rise_ns=4,unserved_ns=100,
                max_droop_mv=100,rail_peak_v=3.6,candidates=[dict(
                    values_pf=[100000,100000],effective_min_pf=[70000,70000],
                    voltage_limit_v=[6.3,6.3],bank_esr_max_mohm=20,loop_inductance_nh=.8)])


def xtal():
    return dict(kind='crystal_load',refs=['C2','C3'],target_cl_pf=10,allowed_error_pf=1,
                stray_pf=[3,3],resonator=dict(esr_max_ohm=50,drive_limit_uw=200),
                candidates=[dict(values_pf=[15,15],tol_pct=[0,0])])


class Decoupling(unittest.TestCase):
    def test_step_charge_esr_and_inductance(self):
        report=evaluate(bank())
        self.assertEqual(report['target_impedance_mohm'],1250)
        row=report['candidates'][0]
        self.assertTrue(row['pass'])
        self.assertEqual(row['values_pf'],{'C1':100000,'C2':100000})
        self.assertEqual(row['effective_total_pf'],140000)
        self.assertEqual(row['inductive_drop_mv'],16)
        self.assertEqual(row['esr_drop_mv'],1.6)
        self.assertAlmostEqual(row['charge_drop_mv'],57.142857143)
        self.assertAlmostEqual(row['required_effective_pf'],97087.378640777)
        self.assertAlmostEqual(row['droop_margin_mv'],25.257142857)

    def test_nominal_total_cannot_mask_bias_and_voltage_failure(self):
        spec=bank()
        spec['candidates'][0].update(effective_min_pf=[40000,40000],voltage_limit_v=[4,3])
        report=evaluate(spec)
        self.assertEqual(report['status'],'no_match')
        row=report['candidates'][0]
        self.assertEqual(len(row['reasons']),2)
        self.assertEqual(row['voltage_margin_v']['C2'],-.6)
        self.assertEqual(row['estimated_droop_mv'],117.6)

    def test_no_capacitance_can_fix_an_exhausted_esr_or_esl_budget(self):
        for change in [dict(loop_inductance_nh=4.92),dict(bank_esr_max_mohm=1250)]:
            spec=bank()
            spec['candidates'][0].update(change)
            row=evaluate(spec)['candidates'][0]
            self.assertFalse(row['pass'])
            self.assertIsNone(row['required_effective_pf'])

    def test_same_nominal_different_parts(self):
        spec=bank()
        spec['candidates'][0].update(supplier_parts={'C1':'C100','C2':'C100'})
        spec['candidates'].append(dict(spec['candidates'][0],supplier_parts={'C1':'C101','C2':'C101'},
                                       effective_min_pf=[30000,30000]))
        a,b=evaluate(spec)['candidates']
        self.assertTrue(a['pass'])
        self.assertFalse(b['pass'])
        self.assertEqual(b['supplier_parts']['C2'],'C101')
        del spec['candidates'][0]['supplier_parts']
        with self.assertRaisesRegex(ValueError,'supplier_parts'):
            evaluate(spec)

    def test_incomplete_or_nonphysical_inputs(self):
        for change in [dict(rise_ns=0),dict(step_ma=True),dict(unserved_ns=float('inf')),
                       dict(refs=['C1','C1']),dict(max_droop_mv=3600),dict(candidates=[]),
                       dict(candidates=bank()['candidates']*2),dict(additional_key=1)]:
            with self.assertRaises(ValueError):
                evaluate(dict(bank(),**change))
        for change in [dict(effective_min_pf=[10]),dict(effective_min_pf=[1,110000]),
                       dict(loop_inductance_nh=-1),dict(values_pf=[1,'100nF'])]:
            spec=bank()
            spec['candidates'][0].update(change)
            with self.assertRaises(ValueError):
                evaluate(spec)


class Crystal(unittest.TestCase):
    def test_rp2040_nominal_load_and_unverified_drive(self):
        report=evaluate(xtal())
        self.assertEqual(report['current_rms_limit_ma'],2)
        row=report['candidates'][0]
        self.assertEqual(row['load_pf'],[10.5,10.5])
        self.assertEqual(row['margin_pf'],.5)
        self.assertIsNone(row['drive_uw'])
        self.assertIn('drive_level_across_PVT',report['pending'])

    def test_tolerance_and_stray_both_matter(self):
        spec=xtal()
        spec.update(stray_pf=[2.8,3.2],allowed_error_pf=.85)
        spec['candidates'][0]['tol_pct']=[2,2]
        row=evaluate(spec)['candidates'][0]
        self.assertEqual(row['load_pf'],[10.15,10.85])
        self.assertEqual(row['margin_pf'],0)
        self.assertTrue(row['pass'])
        spec['allowed_error_pf']=.849
        self.assertEqual(evaluate(spec)['status'],'no_match')
        spec.update(stray_pf=[11,12])
        self.assertIsNone(evaluate(spec)['equal_cap_range_before_tolerance_pf'])

    def test_asymmetric_pair_and_gain_limits(self):
        spec=xtal()
        spec['candidates'][0]['values_pf']=[10,20]
        self.assertAlmostEqual(evaluate(spec)['candidates'][0]['load_pf'][0],3+20/3)
        spec['stm32']=dict(frequency_hz=8e6,c0_max_pf=7,external_max_ohm=0,gm_min_us=25000)
        self.assertEqual(evaluate(spec)['status'],'no_match')

    def test_st_an2867_section_3_4_distinguishes_two_datasheet_conventions(self):
        spec=xtal()
        spec['candidates'][0]['values_pf']=[14,14]
        spec['resonator']['esr_max_ohm']=80
        model=dict(frequency_hz=8e6,c0_max_pf=7,external_max_ohm=0,gm_min_us=25000)
        spec['stm32']=model
        report=evaluate(spec)
        self.assertAlmostEqual(report['gm_crit_at_target_us']/1000,.23,places=2)
        self.assertAlmostEqual(report['gain_margin_at_target'],107,places=0)
        model['gm_min_us']=1000
        self.assertEqual(evaluate(spec)['status'],'no_match')
        model['gm_crit_max_us']=1000
        with self.assertRaisesRegex(ValueError,'either'):
            evaluate(spec)
        del model['gm_min_us']
        self.assertEqual(evaluate(spec)['status'],'feasible')
        model['external_max_ohm']=1000
        self.assertEqual(evaluate(spec)['status'],'no_match')

    def test_drive_uses_crystal_esr_only(self):
        spec=xtal()
        spec['candidates'][0]['current_rms_ma']=2
        self.assertEqual(evaluate(spec)['candidates'][0]['drive_uw'],200)
        self.assertEqual(evaluate(spec)['status'],'feasible')
        spec['candidates'][0]['current_rms_ma']=2.01
        self.assertEqual(evaluate(spec)['status'],'no_match')
        del spec['resonator']
        with self.assertRaisesRegex(ValueError,'resonator'):
            evaluate(spec)

    def test_reject_invalid_crystal_inputs(self):
        for change in [dict(stray_pf=[3,2]),dict(stray_pf=[-1,2]),dict(target_cl_pf=0),
                       dict(refs=['C1']),dict(stm32={}),dict(allowed_error_pf=-1)]:
            with self.assertRaises(ValueError):
                evaluate(dict(xtal(),**change))
        spec=xtal()
        spec['candidates'][0]['tol_pct']=[100,0]
        with self.assertRaisesRegex(ValueError,'tol_pct'):
            evaluate(spec)

    def test_documented_examples_have_good_and_rejected_options(self):
        source=(ROOT/'references/size-caps.md').read_text('utf-8-sig')
        samples=re.findall(r'```json\s*(.*?)\s*```',source,re.S)
        self.assertGreaterEqual(len(samples),2)
        for sample in samples:
            rows=evaluate(json.loads(sample))['candidates']
            self.assertEqual({r['pass'] for r in rows},{True,False})


if __name__=='__main__':
    unittest.main()

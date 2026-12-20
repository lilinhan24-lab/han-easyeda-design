"""Model boundaries, schematic roles, proposal generation and pre-CLI rejection."""
from copy import deepcopy
import contextlib
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import draft_circuit as dc
from component_sizing import evaluate
import sizing_plan
import run_design


def load(name):
    return run_design.load(ROOT/'assets'/name)


def examples():
    for doc in (ROOT/'references').glob('size-*.md'):
        for block in re.findall(r'```json\s*(.*?)\s*```',doc.read_text('utf-8-sig'),re.S):
            spec=json.loads(block)
            yield spec['kind'],spec


class Passives(unittest.TestCase):
    def setUp(self):
        self.pull=load('stm32-circuits.json')[0]['spec']
        self.rc=load('rc-circuits.json')[0]['spec']

    def test_pull_both_directions(self):
        rows=evaluate(self.pull)['candidates']
        self.assertEqual([r['pass'] for r in rows],[False,True,False])
        self.assertIn('driver_ma exceeded',rows[0]['reasons'])
        self.assertIsNone(rows[2]['threshold_us'])
        up=dict(self.pull,direction='up',driver_level_v=.1)
        for spec in (self.pull,up):
            good=evaluate(spec)['candidates'][1]
            self.assertTrue(good['pass'])
            end=good['idle_worst_v']
            start=0 if spec['direction']=='up' else 3.6
            v=end+(start-end)*math.exp(-good['threshold_us']/(10100*50e-6))
            self.assertAlmostEqual(v,1.77 if spec['direction']=='up' else .5)
        self.assertEqual(evaluate(dict(up,driver_level_v=.7))['status'],'no_match')
        self.assertEqual(evaluate(dict(up,deadline_us=.01))['status'],'no_match')

    def test_rc_loaded_bounds(self):
        result=evaluate(self.rc)
        self.assertEqual(result['passing_indices'],[3])
        row=result['candidates'][3]
        self.assertAlmostEqual(row['dc_gain_min'],47000/(47000+1060))
        self.assertAlmostEqual(row['cutoff_hz'][0],(1/1060+1/100000)/(2*math.pi*110020e-12))
        self.assertAlmostEqual(row['cutoff_hz'][1],(1/990+1/47000)/(2*math.pi*90e-9))
        self.assertAlmostEqual(math.exp(-row['settling_max_us']*1e-6*2*math.pi*row['cutoff_hz'][0]),.01)
        for change in [dict(cap_limit_v=2),dict(max_peak_ma=.1),dict(max_power_mw=1),
                       dict(max_settle_us=1),dict(min_dc_gain=1)]:
            self.assertEqual(evaluate(dict(self.rc,**change))['status'],'no_match')

    def test_cn0577_ideal_pole_only(self):
        # Compare with the passive pole in ADI CN0577. Not an ADC settling model.
        spec=dict(self.rc,candidates_ohm=[24.9],candidates_pf=[82],tol_pct=0,
                  load_ohm=None,source_ohm=[0,0],stray_pf=[0,0],effective_factor=[1,1],
                  cutoff_hz=[77e6,79e6],step_v=.1)
        row,=evaluate(spec)['candidates']
        self.assertTrue(row['pass'])
        self.assertAlmostEqual(row['cutoff_hz'][0]/1e6,77.95,delta=.01)

    def test_rc_power_is_maximal_inside_resistor_tolerance(self):
        row,=evaluate(dict(self.rc,candidates_ohm=[1000],candidates_pf=[1e5],
                    tol_pct=10,step_v=2,source_ohm=[975,990]))['candidates']
        self.assertAlmostEqual(row['power_max_mw']['R1'],1000/975)

    def test_refuse_malformed_inputs(self):
        for bad in (dict(self.pull,driver_ma=True),dict(self.pull,tol_pct=100),dict(self.pull,node_pf=0),
                    dict(self.pull,rail_v=[2,3.6],driver_level_v=3.4,vih_min_v=3),
                    dict(self.rc,cap_ref='R1'),dict(self.rc,candidates_pf=[1,1]),
                    dict(self.rc,error_pct=100),dict(self.rc,source_ohm=[1,0]),dict(self.rc,stary_pf=[0,1])):
            with self.assertRaises(ValueError):
                evaluate(bad)


class Proposals(unittest.TestCase):
    def setUp(self):
        self.rc=load('rc-circuits.json')[0]
        self.plan=load('rc-demo.json')
        self.specs=dict(examples())

    def example(self,kind):
        ports={
            'decoupling':dict(supply='U1.16',**{'return':'U1.15'}),
            'crystal_load':dict(xin='U1.2',xout='U1.3',xtal_in='Y1.1',xtal_out='Y1.3',**{'return':'U1.15'}),
            'opamp_noninv':dict(input='U1.3',inverting='U1.2',output='U1.1',**{'return':'J2.2'}),
            'mosfet_gate':dict(drive='U1.4',gate='Q1.1',source='Q1.2'),
            'i2c_pullup':dict(signal='U1.9',supply='U1.16'),
            'tvs':dict(line='J1.1',**{'return':'J1.2'}),
        }[kind]
        links={p:[pin,{'xtal_in':'xin','xtal_out':'xout'}.get(p,p)] for p,pin in ports.items()}
        if kind=='opamp_noninv':
            links['input'].append('J1.1')
        spec=self.specs[kind]
        return dict(spec=spec,source='test assumptions',ports=links,
                    pins={ref:['1','2'] for ref in sizing_plan.topology(spec)[0]})

    def test_every_published_model_roundtrips(self):
        self.assertEqual(len(self.specs),6)
        for kind in self.specs:
            with self.subTest(kind=kind):
                result=dc.draft(self.example(kind))
                self.assertTrue(result['checked']['pass'])
                self.assertEqual(sizing_plan.check(result),[result['checked']])
                json.dumps(result,allow_nan=False)

    def test_reject_wrong_polarity_and_supplier(self):
        proposal=dc.draft(self.example('tvs'))
        ports=proposal['sizing'][0]['ports']
        ports['anode'],ports['cathode']=ports['cathode'],ports['anode']
        with self.assertRaisesRegex(ValueError,'polarity'):
            sizing_plan.check(proposal)
        proposal=dc.draft(self.example('tvs'))
        proposal['rules']['parts']['D3']['Supplier Part']='C900000002'
        with self.assertRaises(ValueError):
            sizing_plan.check(proposal)

    def test_do_not_turn_an_oscillator_series_branch_into_a_short(self):
        brief=self.example('crystal_load')
        brief['ports']['xtal_out'][1]='after R5'
        with self.assertRaises(ValueError):
            dc.draft(brief)
        brief=self.example('crystal_load')
        brief['spec']['stm32']=dict(frequency_hz=8000000,c0_max_pf=7,external_max_ohm=10,gm_min_us=25000)
        with self.assertRaisesRegex(ValueError,'series resistor'):
            dc.draft(brief)

    def test_equivalent_units_and_ambiguous_codes(self):
        for v in ('100n','100nF','0.1 uF','0.1µF','100000pF'):
            self.assertEqual(sizing_plan._pf('C1',v),100000)
        for v in ('104','100','1m','10kΩ',None,['1uF','10uF']):
            with self.assertRaises(ValueError):
                sizing_plan._pf('C1',v)

    def test_quotes_only_rank_feasible_complete_combinations(self):
        self.rc['spec'].update(candidates_ohm=[1000,1010,2200])
        quote=lambda r,cost:dict(cost=cost,values_ohm={'R1':r},values_pf={'C1':100000})
        self.rc['quotes']=[quote(2200,0),quote(1010,2),quote(1000,3)]
        pick=dc.draft(self.rc)
        self.assertEqual(pick['selection']['cost'],2)
        self.assertEqual(pick['checked']['values_ohm'],{'R1':1010})
        with self.assertRaisesRegex(ValueError,'review selection'):
            dc.attach(self.plan,[self.rc])
        self.rc['quotes']=[quote(2200,1)]
        with self.assertRaisesRegex(ValueError,'no feasible quoted'):
            dc.draft(self.rc)

    def test_anchors_across_fragments_must_agree(self):
        second=deepcopy(self.rc)
        second['ports']['input'][1]='different'
        with self.assertRaisesRegex(ValueError,'conflicting expected'):
            dc.propose([self.rc,second])

    def test_unmodelled_parallel_parts(self):
        rules=self.plan['rules']
        rules['groups']['VOUT']['required'].append('Z1.1')
        rules['groups']['GND']['required'].append('Z1.2')
        for raw,msg in [('100nF','capacitor'),('10kΩ','load'),('0R','zero-ohm')]:
            rules['parts']['Z1']={'Value':raw}
            with self.subTest(raw=raw),self.assertRaisesRegex(ValueError,msg):
                dc.attach(self.plan,[self.rc])
        rules['parts']['Z1']={'Value':'10pF'}
        out=sizing_plan.check(dc.attach(self.plan,[self.rc]))[0]
        self.assertEqual(out['parallel_review'],{'Z1':'10pF'})

    def test_each_existing_i2c_branch_needs_its_own_budget(self):
        proposal=dc.draft(self.example('i2c_pullup'))
        rules=proposal['rules']
        for ref in ('R4','R5'):
            rules['parts'][ref]={'Value':'4K7'}
            rules['groups']['signal']['required'].append(ref+'.1')
            rules['groups']['supply']['required'].append(ref+'.2')
            if ref=='R4':
                self.assertEqual(sizing_plan.check(proposal)[0]['parallel_review'],{'R4':'4K7'})
        with self.assertRaisesRegex(ValueError,'parallel_ohm'):
            sizing_plan.check(proposal)

    def test_attach_preserves_every_existing_field(self):
        original=deepcopy(self.plan)
        bound=dc.attach(self.plan,[self.rc])
        self.assertEqual(self.plan,original)
        self.assertTrue(sizing_plan.check(bound)[0]['pass'])
        bound.pop('sizing')
        self.assertEqual(bound,original)

    def test_cli_rejects_wrong_cap_pin_without_opening_eda(self):
        self.rc['pins']['C1'].reverse()
        with patch.object(sys,'argv',['run','plan','--circuits','brief','--apply','--name','mock','--out','mock']), \
             patch.object(run_design,'load',side_effect=[self.plan,[self.rc]]), \
             patch.object(subprocess,'run') as launch,patch.object(run_design,'dump') as write, \
             contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(run_design.main(),1)
            self.assertIn('pin_nets',err.getvalue())
            launch.assert_not_called()
            write.assert_not_called()


if __name__=='__main__':
    unittest.main()

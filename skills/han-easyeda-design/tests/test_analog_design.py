"""The requested transfer changes topology. Verify negative controls without a vendor binary."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from analog_design import solve,read_json,response,evaluate
from analog_build import requests,connections
from analog_report import failures
from analog_verify import bind,fixture,runs
from library_match import _rating


class Synthesis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b=read_json(ROOT/'assets/analog-brief.json')[0]
        cls.p=read_json(ROOT/'assets/analog-pool.json')[0]
        cls.r=solve(cls.b,cls.p)
        cls.sel=cls.r['selected']

    def test_from_brief(self):
        self.assertEqual(self.r['searched'],1200)
        self.assertEqual(self.r['bounds']['butterworth_min_order'],2)
        for k in ('one_pole_hz','equal_buffered_poles_hz'):
            a,b=self.r['bounds'][k]
            self.assertGreater(a,b)
        self.assertAlmostEqual(self.sel['nominal']['q'],.730815,5)
        self.assertAlmostEqual(self.sel['nominal']['f0_hz'],970.487,2)
        self.assertEqual(self.sel['topology'],'gain_then_unity_sk')
        self.assertEqual(self.sel['corners'],64)
        self.assertEqual(self.sel['parts']['R3'][0],51000)
        self.assertAlmostEqual(self.r['drive_requirements']['output_load_peak_ua'],38)
        self.assertGreater(self.sel['extrema']['dc_mv']['value'],13)
        self.assertLess(self.sel['extrema']['dc_mv']['value'],14)

    def test_different_needs_different_sheets(self):
        for delta,kind,count,pins in [
            (dict(min_stop_db=15),'rc_then_gain',10,23),
            (dict(output_v=[1/3,.95*4/3]),'gain_sk',12,27),
            ({},'gain_then_unity_sk',14,34)]:
            b=dict(self.b,**delta)
            s=solve(b,self.p)['selected']
            self.assertEqual(s['topology'],kind)
            self.assertEqual(len(requests(b,self.p,s)),count)
            self.assertEqual(sum(len(v.split()) for v in connections(s).values()),pins)

    def test_declines_unsupported(self):
        for delta in (dict(min_stop_db=55),dict(signal='differential'),dict(output_v=[1,1.7]),
                      dict(output_v=[0.1,0.38]),dict(output_v=[3,1]),dict(output_v=[1,6])):
            r=solve(dict(self.b,**delta),self.p)
            self.assertIsNone(r['selected'])
            self.assertIn('next_action',r)
        with self.assertRaisesRegex(ValueError,'outside'):
            fixture(dict(self.b,load_ohm=1000))

    def test_reference_math(self):
        a=solve(dict(self.b,output_v=[1.1,3.9]),self.p)
        self.assertFalse(a['within_supply'])
        x=a['positive_reference_option']
        for vin,vout in zip(self.b['input_v'],[1.1,3.9]):
            self.assertAlmostEqual(x['gain']*(x['input_weight']*vin+x['reference_weight']*5),vout)

    def test_bad_specs(self):
        for delta in [dict(stop_hz=40),dict(supply_v=True),dict(load_pf=float('nan')),
                      dict(max_pass_db=-1),dict(max_stop_db=15)]:
            with self.assertRaises(ValueError):
                solve(dict(self.b,**delta),self.p)

    def test_interior_peak_and_negative_damping(self):
        m=response(self.b,1e-6,.0004)
        self.assertGreater(m['pass_db'],7)
        values={r:v[0] for r,v in self.sel['parts'].items()}
        self.assertEqual(evaluate(self.b,self.p,'gain_sk',values,0)[1],'nonpositive_damping')
        values['C1'],values['C2']=values['C2'],values['C1']
        self.assertEqual(evaluate(self.b,self.p,'gain_then_unity_sk',values,0)[1],'pass_db')

    def test_voltage_alias_and_ambiguity(self):
        self.assertEqual(_rating({'Voltage Rated':'50V'},'min_voltage_v'),50)
        self.assertIsNone(_rating({'Voltage Rated':'50V','Voltage Rating':'6.3V'},'min_voltage_v'))

    def test_source_and_controls(self):
        q=requests(self.b,self.p,self.sel)
        doc={'components':{}}
        for r,nets in connections(self.sel).items():
            a=q[r]
            props={'Designator':r,'Supplier Part':a['code'],'Manufacturer Part':a.get('mpn','sample'),
                   'FootprintName':a['footprint'],'Value':a.get('value'),'Tolerance':'±0.1%',
                   'Power(Watts)':'100mW','Voltage Rated':'50V',**a.get('properties',{})}
            doc['components'][r]=dict(props=props,pinInfoMap={str(i):dict(net=n) for i,n in enumerate(nets.split(),1)})
        values=bind(doc,q)
        cases=list(runs(values,self.sel,True))
        self.assertEqual(len(cases),68)
        self.assertEqual(len({tuple(sorted(v.items())) for name,v,*_ in cases if name.startswith('corner-')}),64)
        self.assertEqual(cases[-1][1]['C2'],values['C1'])
        self.assertNotEqual(values['C1'],values['C2'])
        for r,field,new in [('U2','FootprintName','DBV'),('R1','Value','30Ω'),('C1','Tolerance','±10%')]:
            props=doc['components'][r]['props']
            old=props[field]
            props[field]=new
            with self.assertRaises(ValueError):
                bind(doc,q)
            props[field]=old
        pins=doc['components']['U1']['pinInfoMap']
        pins['1'],pins['3']=pins['3'],pins['1']
        with self.assertRaisesRegex(ValueError,'pin map'):
            bind(doc,q)

    def test_metrics_are_directional(self):
        m=dict(dc_mv=0,pass_db=.1,stop_db=36,rise_pct=1,fall_pct=2,rise_ms=1,fall_ms=1)
        self.assertFalse(failures(m,self.b))
        self.assertEqual(failures(dict(m,stop_db=-40,fall_ms=2),self.b),['stop_db','fall_ms'])


if __name__=='__main__':
    unittest.main()

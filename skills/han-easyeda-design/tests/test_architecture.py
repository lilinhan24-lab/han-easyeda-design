"""Offline trials against independent pin rules, the circuit sizer and error injections."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from architecture import read_json, solve
from draft_circuit import attach


def asset(name):
    return read_json(ROOT/'assets'/f'{name}.json')[0]


def netmap(rules):
    return {ep:net for net,g in rules['groups'].items() for ep in g['required']}


def one_choice():
    spec=asset('architecture-demo')
    spec['blocks']=[b for b in spec['blocks'] if b['id'] not in ('limited_current','weak_high','wrong_voltage')]
    return spec,{b['id']:b for b in spec['blocks']}


class Architecture(unittest.TestCase):
    def failure(self,spec,message):
        r=solve(spec)
        self.assertIsNone(r['selected'])
        self.assertIn(message,str([c['errors'] for c in r['comparison']]))

    def test_demo_matches_independent_drawing_and_sizing(self):
        spec=asset('architecture-demo')
        before=deepcopy(spec)
        report=solve(spec)
        self.assertEqual(before,spec)
        self.assertEqual(len(report['comparison']),6)
        self.assertEqual(sum(not r['errors'] for r in report['comparison']),1)
        selected=report['selected']
        self.assertEqual(selected['pending'],[])
        self.assertIn('SWDIO',selected['connectivity_only'])
        self.assertEqual(selected['signals'][0]['high_margin_v'],0.28)
        self.assertEqual(selected['signals'][0]['low_margin_v'],0.6)
        self.assertEqual(selected['rails']['3V3']['remaining_ma'],16.2)
        self.assertEqual(selected['rails']['3V3']['load_ma'],28.8)
        intent=asset('stm32-intent')
        self.assertEqual(netmap(selected['rules']),netmap(intent['rules']))
        self.assertEqual(selected['rules']['parts'],intent['rules']['parts'])
        self.assertEqual(len(attach(selected,asset('stm32-circuits'))['sizing']),2)
        spec['requires'].remove('indicator')
        result=solve(spec)['selected']
        self.assertNotIn('LED_A',result['rules']['groups'])
        self.assertEqual(result['rails']['3V3']['remaining_ma'],19.9)
        self.assertNotIn('R2',result['rules']['parts'])

    def test_alternative_topologies_and_dependency(self):
        # Candidate A powers a 3 V load directly from 5 V. B introduces an intermediate rail.
        spec=dict(requires=['feed','consumer'],blocks=[
            dict(id='direct',provides=['feed'],refs=['J1'],nets={'V':['J1.1'],'G':['J1.2']},
                 sources={'V':dict(v=[4.9,5.1],ma=100)}),
            dict(id='regulator',provides=['feed'],depends=['adapter'],refs=['U2'],
                 nets={'V':['U2.1'],'G':['U2.2'],'V5':['U2.3']},
                 sources={'V':dict(v=[3.2,3.4],ma=25)},loads={'V5':dict(v=[4.5,5.5],ma=30)}),
            dict(id='supply',provides=['adapter'],refs=['J1'],nets={'V5':['J1.1'],'G':['J1.2']},
                 sources={'V5':dict(v=[4.9,5.1],ma=100)}),
            dict(id='load',provides=['consumer'],refs=['U1'],nets={'V':['U1.1'],'G':['U1.2']},
                 loads={'V':dict(v=[3,3.6],ma=20)})])
        report=solve(spec)
        self.assertIn('voltage',report['comparison'][0]['errors'][0])
        chosen=report['selected']
        self.assertEqual(chosen['rails']['V5']['remaining_ma'],70)
        self.assertEqual(chosen['rails']['V']['remaining_ma'],5)
        self.assertEqual(netmap(chosen['rules'])['J1.1'],'V5')
        spec['blocks'].pop(2)
        report=solve(spec)
        self.assertIsNone(report['selected'])
        self.assertEqual(report['unmet'][0]['missing'],'adapter')

    def test_combined_capabilities_and_duplicate_refs(self):
        spec={'requires':['a','b'],'blocks':[
            {'id':'integrated','provides':['a','b'],'refs':['U1','R1'],'nets':{'X':['U1.1','R1.1']}},
            {'id':'separateA','provides':['a'],'refs':['U2'],'nets':{'X':['U2.1']}},
            {'id':'separateB','provides':['b'],'refs':['U2'],'nets':{'X':['U2.1']}}]}
        report=solve(spec)
        self.assertEqual(report['selected']['ids'],['integrated'])
        self.assertIn('duplicate refs',str(report['comparison'][1]['errors']))
        self.assertEqual(len(report['comparison']),2)
        spec['blocks']=[]
        self.assertEqual(solve(spec)['unmet'][0]['missing'],'a')

    def test_dc_roles_and_capacity_boundary(self):
        spec,b=one_choice()
        supply=b['regulated_input']['sources']['3V3']
        supply['ma']=33.8
        self.assertEqual(solve(spec)['selected']['rails']['3V3']['remaining_ma'],0)
        supply['ma']=33.799
        self.failure(spec,'shortfall')
        supply['ma']=50
        b['led'].pop('loads')
        self.failure(spec,'unaccounted power connection')
        b['regulated_input'].pop('sources')
        self.failure(spec,'one supply, found 0')
        spec,b=one_choice()
        b['left'].pop('passive')
        b['left']['sources']={'3V3':dict(v=[3,3.6],ma=5)}
        self.failure(spec,'one supply, found 2')

    def test_logic_valid_levels_but_excessive_voltage_or_different_return(self):
        spec,b=one_choice()
        tx=b['probe']['outputs']['J3.5']
        tx['v'][1]=5
        self.failure(spec,'output swing')
        tx['v'][1]=3.3
        b['probe']['nets']['ISO_GND']=['J3.6','J3.7']
        tx['return_net']='ISO_GND'
        self.failure(spec,'different voltage references')
        tx['return_net']='GND'
        del tx['v']
        self.assertIn('check full output swing',str(solve(spec)['selected']['pending']))
        tx['vol_max']=0.76
        self.failure(spec,'noise margin')

    def test_all_receivers_missing_or_duplicate_drivers(self):
        spec,b=one_choice()
        other=b['regulated_input']
        other.pop('high_z')
        self.assertIn('J2.1',str(solve(spec)['selected']['pending']))
        other['inputs']={'J2.1':dict(vil_max=0.9,vih_min=2.9)}
        self.failure(spec,'J3.5 -> J2.1')
        other.pop('inputs')
        other['outputs']={'J2.1':dict(vol_max=0.4,voh_min=2.9)}
        self.failure(spec,'driver, found 2')
        other.pop('outputs')
        b['probe'].pop('outputs')
        self.failure(spec,'driver, found 0')

    def test_singleton_and_explicit_nc(self):
        spec,b=one_choice()
        spec['requires'].remove('boot')
        b['left']['nets'].pop('BOOT0')
        b['left']['no_connect']=['J1.1']
        self.failure(spec,'single-ended net at U1.1')
        b['stm32f030']['nets'].pop('BOOT0')
        b['stm32f030']['no_connect']=['U1.1']
        self.assertEqual(set(solve(spec)['selected']['rules']['no_connect']),{'U1.1','J1.1'})

    def test_complete_cost_only_and_budget_boundary(self):
        spec,b=one_choice()
        spec.update(currency='CNY',cost_basis='hypothetical whole lot with independent costs')
        for block in spec['blocks']:
            block['cost']=0
        b['probe']['cost']=0.1
        b['regulated_input']['cost']=0.3
        alt=deepcopy(b['regulated_input'])
        alt.update(id='other',cost=0.2)
        spec['blocks'].append(alt)
        spec['budget']=0.3
        self.assertIn('other',solve(spec)['selected']['ids'])
        spec['budget']=0.29
        self.failure(spec,'budget exceeded')
        del alt['cost']
        self.failure(spec,'missing prices')
        del spec['budget']
        r=solve(spec)
        self.assertIn('other',r['unpriced_feasible'][0])
        self.assertEqual(r['selected']['cost'],0.4)
        del spec['cost_basis']
        with self.assertRaises(ValueError):
            solve(spec)

    def test_check_rejects_first_candidate_before_ranking(self):
        spec=asset('architecture-demo')
        alt=deepcopy(next(b for b in spec['blocks'] if b['id']=='regulated_input'))
        alt['id']='substitute'
        spec['blocks'].append(alt)
        seen=[]
        def check(candidate):
            self.assertEqual(netmap(candidate['rules'])['U1.16'],'3V3')
            seen.append([b['id'] for b in candidate['blocks']])
            candidate['rules']['groups'].clear()
            return ['catalog conflict on J2'] if 'regulated_input' in candidate['ids'] else []
        report=solve(spec,check=check)
        self.assertEqual(len(seen),2)
        self.assertIn('substitute',report['selected']['ids'])
        self.assertIn('catalog conflict on J2',report['comparison'][5]['errors'])
        self.assertIn('3V3',report['selected']['rules']['groups'])
        self.assertIsNone(solve(spec,check=lambda _: ['missing required pin'])['selected'])
        with self.assertRaises(ValueError):
            solve(spec,check=lambda _: None)

    def test_malformed_or_conflicting_declarations(self):
        for invalidate in [
            lambda b:b['probe']['nets'].update(WRONG=['J3.1']),
            lambda b:b['probe']['nets'].update(WRONG=['J1.14']),
            lambda b:b['probe'].update(no_connect=['J3.5']),
            lambda b:b['probe'].update(high_z=['J3.5']),
            lambda b:b['probe']['loads']['3V3'].update(ma=True),
            lambda b:b['probe']['loads']['3V3'].update(ma=float('nan')),
            lambda b:b['probe']['loads']['3V3'].update(v=[5,3]),
            lambda b:b['probe']['loads']['3V3'].update(mA=1),
            lambda b:b['probe'].update(passive=['3V3']),
            lambda b:b['probe']['outputs'].update({'J3.11':dict(vol_max=0.4,voh_min=2.9)})]:
            spec,b=one_choice()
            invalidate(b)
            with self.assertRaises(ValueError):
                solve(spec)


if __name__=='__main__':
    unittest.main()

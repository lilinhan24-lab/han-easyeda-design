"""Offline catalogue and geometry checks. Does not launch a client."""
from copy import deepcopy
import io
import contextlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import draft_circuit
import library_match as lib
import query_library
import run_design


def asset(name):
    return run_design.load(ROOT/'assets'/name)


def rc_records(plan):
    # Reconstruct only the two pin anchors per symbol from the RC case.
    out=[]
    for p in plan['parts']:
        if p['ref']=='J2':
            continue
        ref=p['ref']
        d={k:p[k] for k in ('mpn','code','footprint')}
        d.update(device='dev'+ref,symbol='S'+ref,package_id='P'+ref)
        coords=[(-15,5),(-15,-5)] if ref=='J1' else [(-20,0),(20,0)]
        attrs={'Supplier':'LCSC','Supplier Part':p['code'],'Manufacturer Part':p['mpn'],**plan['rules']['parts'].get(ref,{})}
        if ref=='R1':
            attrs.update({'Tolerance':'±1%','Power(Watts)':'1/10W'})
        if ref=='C1':
            attrs.update({'Voltage Rating':'50V','Tolerance':'±10%'})
        pins=[dict(x=x,y=y,pinNumber=str(i+1)) for i,(x,y) in enumerate(coords)]
        out.append(dict(ref=ref,id=d,attributes=attrs,
             s=dict(uuid=d['symbol'],pins=pins,bodyBBox=dict(minX=-5,minY=-5,maxX=5,maxY=5)),
             f=dict(uuid=d['package_id'],pads=[dict(padNumber='1'),dict(padNumber='2')])))
    return out


class Library(unittest.TestCase):
    def setUp(self):
        self.plan=asset('rc-demo.json')
        self.rows=rc_records(self.plan)
        self.req=lib.requirements(asset('rc-library.json'),draft_circuit.propose(asset('rc-circuits.json')))

    def test_fuzzy_results_keep_only_correct_electrical_and_physical_matches(self):
        matches=deepcopy(self.rows[1])
        a=matches['attributes']
        a.update({'Supplier':'LCSC','JLCPCB Part Class':'Basic Part','Tolerance':'±1%',
                  'Power(Watts)':'1/10W','Voltage-Supply(Max)':'75V'})
        self.assertEqual(lib.reject(self.req['R1'],matches),[])
        for key,val in [('Power(Watts)','25mW'),('Tolerance','±5%'),('Voltage-Supply(Max)','-'),
                        ('Value','100kΩ'),('Supplier Part','C100'),('JLCPCB Part Class','Extended Part')]:
            bad=deepcopy(matches)
            bad['attributes'][key]=val
            self.assertTrue(lib.reject(self.req['R1'],bad))
        bad=deepcopy(matches)
        bad['id']['footprint']='R1206'
        def fetch(action,queries):
            self.assertEqual(action,'libFind')
            return [dict(wd=queries[0]['wd'],total=123,devices=[bad,matches])]
        out=query_library.search_library(self.req,fetch,20,0)
        self.assertEqual(out['missing'],['C1'])
        self.assertEqual(out['results']['R1']['rejected_by'],{'footprint':1})
        self.assertEqual(out['results']['R1']['matches'][0]['part']['code'],'C21190')

    def test_wrong_nominal_before_query(self):
        requests=asset('rc-library.json')
        requests[0]['value']='10kΩ'
        with self.assertRaisesRegex(ValueError,'electrical value'):
            lib.requirements(requests,draft_circuit.propose(asset('rc-circuits.json')))

    def test_library_filters_cannot_weaken_sizing_assumptions(self):
        raw=asset('rc-library.json')
        raw[0].update(max_tol_pct=5,min_power_mw=10)
        raw[1]['min_voltage_v']=3
        req=lib.requirements(raw,draft_circuit.propose(asset('rc-circuits.json')))
        self.assertEqual((req['R1']['max_tol_pct'],req['R1']['min_power_mw'],req['C1']['min_voltage_v']),(1,50,5))
        raw[0]['max_tol_pct']=0.5
        req=lib.requirements(raw,draft_circuit.propose(asset('stm32-circuits.json')))
        self.assertEqual((req['R1']['max_tol_pct'],req['C1']['min_voltage_v'],req['C1']['code']),(0.5,6.3,'C14663'))

    def test_selection_binds_device_and_rechecks_power_at_inspection_and_preflight(self):
        row=self.rows[1]
        row['attributes'].update({'Supplier':'LCSC','JLCPCB Part Class':'Basic Part','Tolerance':'±1%',
                                  'Power(Watts)':'100mW','Voltage-Supply(Max)':'75V'})
        found=query_library.search_library({'R1':self.req['R1']},lambda _,qs:[
            dict(wd=qs[0]['wd'],total=1,devices=[deepcopy(row)])],20,0)
        receipt=query_library.inspect_library(self.plan,lambda *args:self.rows)
        receipt.update(info=dict(input_sha256='x',selection_sha256='s'))
        receipt['selected']=lib.selected_requirements(self.plan,receipt,found)
        lib.preflight(self.plan,receipt,'x')
        row['attributes']['Power(Watts)']='25mW'
        with self.assertRaisesRegex(ValueError,'min_power_mw'):
            lib.preflight(self.plan,receipt,'x')
        with self.assertRaisesRegex(ValueError,'min_power_mw'):
            lib.selected_requirements(self.plan,receipt,found)
        found['results']['R1']['matches'][0]['part']['device']='other'
        with self.assertRaisesRegex(ValueError,'qualified candidate'):
            lib.selected_requirements(self.plan,receipt,found)

    def test_missing_selection_or_changed_circuit_does_not_reach_editor(self):
        result=query_library.inspect_library(self.plan,lambda *args:self.rows)
        result.update(info={'input_sha256':'x','selection_sha256':'s'})
        with self.assertRaisesRegex(ValueError,'missing selection'):
            lib.preflight(self.plan,result,'x')
        result['info']={'input_sha256':run_design.hash_file(ROOT/'assets/rc-demo.json'),'circuits_sha256':'old'}
        argv=['run',str(ROOT/'assets/rc-demo.json'),'--library','receipt',
              '--circuits',str(ROOT/'assets/rc-circuits.json'),'--apply','--name','mock','--out','mock']
        with patch.object(run_design,'load',return_value=self.plan),patch.object(sys,'argv',argv), \
             patch.object(run_design.sch,'read_json',return_value=(result,'hash')), \
             patch.object(run_design.subprocess,'run') as spawn,contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(run_design.main(),1)
            self.assertIn('Circuit input changed',errors.getvalue())
            spawn.assert_not_called()

    def test_old_rotation_would_short_two_nets(self):
        result=lib.orientations(self.plan,self.rows,'C1')
        self.assertEqual([r['rotation'] for r in result if not r['issues']],[90])
        self.assertEqual(result[-1]['issues']['foreign_overlap'],1)
        self.assertEqual(self.plan['parts'][2]['rotation'],90)
        self.plan['parts'][2]['rotation']=270
        report=query_library.inspect_library(self.plan,lambda action,parts:self.rows)
        report.update(info={'input_sha256':'a'})
        with self.assertRaisesRegex(ValueError,'overlap'):
            lib.preflight(self.plan,report,'a')

    def test_projected_pins_include_both_uses_of_same_connector(self):
        def fetch(action,parts):
            self.assertEqual(len(parts),3)
            self.assertNotIn('x',parts[0])
            self.assertNotIn('rules',parts[0])
            return self.rows
        result=query_library.inspect_library(self.plan,fetch)
        self.assertEqual(result['geometry']['pins'],{'J1.1':[415,500],'J1.2':[415,490],
              'R1.1':[510,500],'R1.2':[550,500],'C1.1':[620,430],'C1.2':[620,470],
              'J2.1':[725,500],'J2.2':[725,490]})
        result.update(info={'input_sha256':'x'})
        with self.assertRaisesRegex(ValueError,'exact library'):
            lib.preflight(self.plan,result,'y')
        result['geometry']['pins']['J1.1'][0]+=1
        with self.assertRaisesRegex(ValueError,'reproduce'):
            lib.preflight(self.plan,result,'x')

    def test_identity_and_pin_map_fail_closed(self):
        for path,key,bad in [('id','device',''),('id','mpn','mismatch'),('attributes','Value','10kΩ'),
                             ('f','pads',[{'padNumber':'1'},{'padNumber':'3'}])]:
            rows=deepcopy(self.rows)
            rows[1][path][key]=bad
            with self.assertRaises(ValueError):
                lib.project(self.plan,rows)

    def test_property_rules_use_instance_names_and_recheck_shared_devices(self):
        self.rows[0]['attributes'].update({'Designator':'P?','Current Rating':'3A'})
        self.plan['parts'].reverse()
        self.plan['rules']['parts']['J2']={'Designator':'J2','Current Rating':['3A','5A'],
                                            'FootprintName':self.rows[0]['id']['footprint']}
        result=lib.project(self.plan,self.rows)
        self.assertEqual(result['attributes_check']['rules']['J2']['Current Rating'],'3A')
        self.rows[0]['attributes']['Current Rating']='1A'
        with self.assertRaisesRegex(ValueError,'J2.*Current Rating.*1A'):
            lib.project(self.plan,self.rows)

    def test_unknown_rule_attribute_remains_unconfirmed_in_inspection(self):
        self.plan['rules']['parts']['C1']['Temperature Coefficient']='X7R'
        receipt=query_library.inspect_library(self.plan,lambda *args:self.rows)
        self.assertEqual(receipt['attributes_check']['unverified'],{'C1':['Temperature Coefficient']})
        receipt.update(info=dict(input_sha256='x'))
        receipt['attributes_check']['unverified']={}
        with self.assertRaisesRegex(ValueError,'unverified.*C1.*Temperature Coefficient'):
            lib.preflight(self.plan,receipt,'x')

    def test_replayed_library_checks_new_sizing_and_ambiguous_ratings(self):
        plan=draft_circuit.attach(self.plan,asset('rc-circuits.json'))
        result=lib.verify_attributes(plan,self.rows)
        self.assertEqual(result['ratings']['R1'],{'max_tol_pct':1,'min_power_mw':100})
        self.rows[2]['attributes']['Voltage-Supply(Max)']='16V'
        with self.assertRaisesRegex(ValueError,'unverified.*C1.*min_voltage_v'):
            lib.verify_attributes(plan,self.rows)
        del self.rows[2]['attributes']['Voltage-Supply(Max)']
        plan['sizing'][0]['spec'].update(tol_pct=0.1,max_power_mw=1000,cap_limit_v=100)
        with self.assertRaises(ValueError) as error:
            lib.project(plan,self.rows)
        for key in ('max_tol_pct=0.1','min_power_mw=1000','min_voltage_v=100'):
            self.assertIn(key,str(error.exception))

    def test_executor_rechecks_limits_after_appending_circuits(self):
        self.rows[1]['attributes']['Power(Watts)']='25mW'
        receipt=query_library.inspect_library(self.plan,lambda *args:self.rows)
        plan_path=ROOT/'assets/rc-demo.json'
        receipt.update(info=dict(input_sha256=run_design.hash_file(plan_path)))
        argv=['run',str(plan_path),'--library','receipt','--circuits',str(ROOT/'assets/rc-circuits.json')]
        read_json=run_design.sch.read_json
        def read(path):
            if str(path)=='receipt':
                return receipt,'hash'
            return read_json(path)
        with patch.object(sys,'argv',argv),patch.object(run_design.sch,'read_json',side_effect=read), \
             patch.object(run_design.subprocess,'run') as spawn,contextlib.redirect_stderr(io.StringIO()) as errors, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_design.main(),1)
            self.assertIn('R1: rated 25 conflicts with min_power_mw=50',errors.getvalue())
            spawn.assert_not_called()

    def test_voltage_limit_follows_selected_decoupling_code_not_first_value(self):
        brief=asset('stm32-circuits.json')[1]
        brief.update(ports={'supply':['J2.1','VOUT'],'return':['J2.2','GND']},pins={'C1':['2','1']})
        self.plan['rules']['parts']['C1']['Supplier Part']='C14663'
        plan=draft_circuit.attach(self.plan,[brief])
        options=plan['sizing'][0]['spec']['candidates']
        options.insert(0,dict(options[0],supplier_parts={'C1':'C999'},voltage_limit_v=[100]))
        receipt=query_library.inspect_library(plan,lambda *args:self.rows)
        self.assertEqual(receipt['attributes_check']['limits']['C1']['min_voltage_v'],6.3)
        receipt.update(info=dict(input_sha256='x'))
        receipt['records'][2]['attributes']['Voltage Rating']='3V'
        with self.assertRaisesRegex(ValueError,'C1.*min_voltage_v=6.3'):
            lib.preflight(plan,receipt,'x')

    def test_led_and_loaded_divider_enforce_each_real_resistor_rating(self):
        p=deepcopy(self.plan)
        p['sizing']=[dict(source='indicator resistor',pin_nets={'R1.1':'VIN','R1.2':'VOUT'},
            spec=dict(kind='led_series',ref='R1',supply_v=[3.3,3.3],forward_v=[1.8,2.4],
                      current_ma=[0.8,1.6],candidates_ohm=[1000],tol_pct=1,max_power_mw=150))]
        with self.assertRaisesRegex(ValueError,'R1.*min_power_mw=150'):
            lib.verify_attributes(p,self.rows)
        p['parts'].append(dict(p['parts'][1],ref='R2'))
        p['rules']['parts']['R2']={'Value':'1kΩ'}
        p['rules']['groups']['VOUT']['required'].append('R2.1')
        p['rules']['groups']['GND']['required'].append('R2.2')
        p['sizing']=[dict(source='divider',pin_nets={'R1.1':'VIN','R1.2':'VOUT','R2.1':'VOUT','R2.2':'GND'},
            spec=dict(kind='loaded_divider',supply_v=[5,5],output_v=[2.4,2.6],load_ohm=[100000,100000],
                      top=dict(ref='R1',candidates_ohm=[1000],tol_pct=1,max_power_mw=20),
                      bottom=dict(ref='R2',candidates_ohm=[1000],tol_pct=0.5,max_power_mw=50)))]
        with self.assertRaisesRegex(ValueError,'R2.*max_tol_pct=0.5'):
            lib.verify_attributes(p,self.rows)

    def test_symbol_source_anchor_mismatch_falls_back(self):
        art={'pins':[[-20,0],[20,0]],'strokes':[{'path':[[-2,8],[-2,-8]],'closed':False}]}
        item=self.rows[2]
        item['artwork']=art
        for p in item['s']['pins']:
            p.update(side='left' if p['x']<0 else 'right',length=10)
        self.assertEqual(lib.project(self.plan,self.rows)['geometry']['symbols']['C1'][0]['path'],
                         [[612,448],[628,448]])
        art['pins'][0][0]=-22
        self.assertNotIn('symbols',lib.project(self.plan,self.rows)['geometry'])

    def test_no_editor_calls_for_stale_preflight(self):
        receipt=dict(operation='inspect',info={'input_sha256':'wrong'})
        argv=['run',str(ROOT/'assets/rc-demo.json'),'--library','receipt','--apply','--name','mock','--out','mock']
        with patch.object(run_design,'load',return_value=self.plan),patch.object(sys,'argv',argv), \
             patch.object(run_design.sch,'read_json',return_value=(receipt,'hash')), \
             patch.object(run_design.subprocess,'run') as spawn,contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(run_design.main(),1)
            self.assertIn('exact library',errors.getvalue())
            spawn.assert_not_called()

    def test_library_coordinates_cannot_overwrite_different_pads(self):
        model={'footprints':{'R1':dict(pads={'1':[1,2,3,4]},bbox=[-4,-4,4,4])},'pad_layers':{'R1':1}}
        with patch('auto_place.from_geometry',return_value=model):
            config=lib.use_footprints({},dict(routing={}),dict(footprints={}))
            self.assertIn('routing',config)
            old=deepcopy(config)
            old['footprints']['R1']['pads']['1'][0]+=1
            with self.assertRaisesRegex(ValueError,'pad geometry'):
                lib.use_footprints({},old,dict(footprints={}))


if __name__=='__main__':
    unittest.main()

"""Functional constraints from schematic intent through a routed prediction."""
from copy import deepcopy
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import functional_links as links
import plan_board as planner
import preview_links as preview
import run_design as runner


def line(*points,layer=1,net='N'):
    return dict(net=net,layer=layer,points=list(points))


class PinPair(unittest.TestCase):
    def setUp(self):
        self.row=dict(pins=['A.1','B.1'],net='N',role='reset',layer=1)
        self.plan=dict(goals=dict(source='test input',links=[self.row]),
                       rules=dict(groups={'N':dict(required=['A.1','B.1','A.2'])}),
                       goal_pad_sizes={'A.1':[40,40],'B.1':[40,40]})
        self.layout=dict(pads=[dict(ref=r,number='1',net='N',x=x,y=0,layer=1)
                               for r,x in [('A',0),('B',100)]])

    def measure(self,*paths):
        return links.measure(self.plan,self.layout,paths)[0]['trace_mil']

    def test_equivalent_splits_and_through_segments(self):
        for route in (line([0,0],[100,0]),line([0,0],[9,0],[91,0],[100,0]),
                      line([-50,0],[150,0]),line('B.1','A.1')):
            self.assertEqual(self.measure(route),100)
            self.row['max_trace_mil']=90
            with self.assertRaisesRegex(ValueError,'trace 100'):
                self.measure(route)
            del self.row['max_trace_mil']

    def test_branches_split_and_dijkstra_selects_shorter_path(self):
        routes=[line([120,30],[0,30]),line([0,0],[0,60],[100,60],[100,0])]
        self.assertEqual(self.measure(*routes),160)
        self.row.update(max_center_mil=101,max_trace_mil=159)
        with self.assertRaisesRegex(ValueError,'trace 160'):
            self.measure(*reversed(routes))

    def test_preview_and_measure_use_the_same_path(self):
        paths=[line([120,30],[0,30]),line([0,0],[0,60],[100,60],[100,0])]
        self.row['role']='label <script>alert(1)</script>'
        rows=links.measure(self.plan,self.layout,paths,with_paths=True)
        self.assertEqual(rows[0]['path'],[(0,0),(0,30),(100,30),(100,0)])
        self.assertNotIn('path',links.measure(self.plan,self.layout,paths)[0])
        board=dict(rows=rows,layers={'A':1,'B':1},vias=[],outline=[[-50,-50],[150,-50],[150,100],[-50,100]],
                   routes=[dict(r,width=8) for r in paths],
                   pads={p['ref']+'.1':dict(p,width=40,height=40) for p in self.layout['pads']})
        html=preview.render([board,board],dict(selected='baseline',moved_refs={}))
        self.assertEqual(html.count('<svg viewBox='),2)
        self.assertEqual(html.count('4.06 mm'),2)
        self.assertIn('&lt;script&gt;',html)
        self.assertNotIn('<script>',html)

    def test_no_phantom_connection_across_net_plane_layer_or_gap(self):
        for bad in (line([40,0],[60,0],net='X'),line([40,0],[60,0],layer=2),
                    line([40,0],[59,0]),line([0,11],[100,11])):
            with self.assertRaisesRegex(ValueError,'single-layer'):
                self.measure(line([0,0],[40,0]),bad,line([60,0],[100,0]))
        with self.assertRaisesRegex(ValueError,'single-layer'):
            self.measure()

    def test_pad_readback_and_frozen_envelope(self):
        direct=line('A.1','B.1')
        pad=self.layout['pads'][0]
        pad['net']='X'
        with self.assertRaisesRegex(ValueError,'readback'):
            self.measure(direct)
        pad.update(net='N',layer=2)
        with self.assertRaisesRegex(ValueError,'layer mismatch'):
            self.measure(direct)
        pad['layer']=12
        self.assertEqual(self.measure(direct),100)
        del self.plan['goal_pad_sizes']['A.1']
        with self.assertRaisesRegex(ValueError,'goal_pad_sizes'):
            links.check_plan(self.plan)

    def test_validation_requires_independent_matching_endpoints(self):
        for change in (dict(pins=['A.1','A.2']),dict(pins=['A.1','X.2']),dict(role=''),
                       dict(layer=True),dict(max_center_mil=-2),dict(path_weight=0),dict(width=20)):
            bad=deepcopy(self.plan)
            bad['goals']['links'][0].update(change)
            with self.assertRaises(ValueError):
                links.check_spec(bad)
        self.plan['goals']['links'].append(dict(self.row,pins=['B.1','A.1']))
        with self.assertRaisesRegex(ValueError,'duplicate'):
            links.check_spec(self.plan)
        self.plan['goals']['source']=''
        with self.assertRaisesRegex(ValueError,'source'):
            links.check_spec(self.plan)

    def test_never_relax_an_existing_limit(self):
        self.row.update(near_weight=2,max_center_mil=120)
        cfg=dict(placement=dict(near=[['B.1','A.1',2,110]]))
        self.assertEqual(links.placement_config(self.plan,cfg)['near'][0][3],110)
        self.row['max_center_mil']=90
        self.assertEqual(links.placement_config(self.plan,cfg)['near'][0][3],90)
        self.assertEqual(cfg['placement']['near'][0][3],110)
        self.row['near_weight']=3
        with self.assertRaisesRegex(ValueError,'conflicting'):
            links.placement_config(self.plan,cfg)

    def test_manual_resume_rechecks_before_editor_write(self):
        self.row['max_trace_mil']=120
        self.plan['pcb']=dict(routes=[line('A.1',[0,20],[100,20],'B.1')])
        with patch.object(runner,'load',return_value=self.layout),patch.object(runner,'dump') as write, \
             patch.object(runner,'check_copper',return_value={}),patch.object(runner,'js') as call:
            with self.assertRaisesRegex(ValueError,'trace 140'):
                runner.run_stage('mock',ROOT,dict(session='mock',ids={}),self.plan,'draw')
            write.assert_not_called()
            call.assert_not_called()


class Trial(unittest.TestCase):
    def setUp(self):
        self.assets=ROOT/'assets'
        self.intent=runner.load(self.assets/'stm32-intent.json')
        self.cfg=runner.load(self.assets/'stm32-config.json')
        self.intent['goals']=runner.load(self.assets/'stm32-goals.json')

    def test_reject_variation_of_locked_part(self):
        self.intent['goals']['search']=dict(rotate=['J1'])
        with self.assertRaisesRegex(ValueError,'fixed part'):
            list(planner._variations(self.intent,self.cfg))

    def test_invalid_selection_rejected_before_cli(self):
        self.intent.pop('goals')
        placed=planner.placement(self.intent,self.cfg)
        placed['rules']['parts']['R2']['Value']='680R'
        placed['sizing']=[dict(source='assumed LED',pin_nets={'R2.1':'3V3','R2.2':'LED_A'},
            spec=dict(kind='led_series',ref='R2',supply_v=[3.3,3.3],forward_v=[1.8,2.4],
                      current_ma=[0.8,1.6],candidates_ohm=[680,1000],tol_pct=1,max_power_mw=50))]
        with patch.object(sys,'argv',['run','fake.json','--apply','--name','mock','--out','mock']), \
             patch.object(runner,'load',return_value=placed),patch.object(subprocess,'run') as launch, \
             patch.object(runner,'dump') as write,contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(runner.main(),1)
            self.assertIn('current_ma above maximum',err.getvalue())
            write.assert_not_called()
            launch.assert_not_called()

    def test_search_via_main_does_not_write_or_launch(self):
        argv=['run',str(self.assets/'stm32-intent.json'),'--auto-config',str(self.assets/'stm32-config.json'),
              '--goals',str(self.assets/'stm32-goals.json')]
        out=io.StringIO()
        with patch.object(sys,'argv',argv),patch.object(subprocess,'run') as launch, \
             patch.object(runner,'dump') as write,patch.object(runner,'validate',wraps=runner.validate) as inspect, \
             contextlib.redirect_stdout(out),contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(runner.main(),0,err.getvalue())
            write.assert_not_called()
            launch.assert_not_called()
            pcb=inspect.call_args.args[0]['pcb']
            self.assertFalse(pcb['routes'] or pcb['vias'])
            for ref,pose in self.cfg['placement']['fixed'].items():
                self.assertEqual(pcb['placements'][ref],pose)
        trial=json.loads(out.getvalue().splitlines()[0])['prediction_only']
        rows={row['name']:row for row in trial['candidates']}
        best=rows[trial['selected']]
        self.assertLess(best['weighted_mil'],rows['baseline']['weighted_mil'])
        self.assertEqual(best['links'],trial['links'])
        self.assertTrue(trial['moved_refs'])
        self.assertEqual(set(trial['review_designators']),set(trial['moved_refs']))
        self.assertTrue(any('same_placement_as' in r for r in rows.values()))
        self.assertTrue(all('routes' not in r for r in rows.values()))

    def test_retry_after_a_valid_but_too_long_route(self):
        goals=self.intent['goals']
        goals.pop('search')
        reset=next(row for row in goals['links'] if row['net']=='NRST')
        reset['max_trace_mil']=376
        self.cfg['routing'].update(grid=5,retry_grids=[])
        placed=planner.placement(self.intent,self.cfg)
        with self.assertRaisesRegex(ValueError,'trace .* exceeds'):
            planner.trial(placed,self.cfg)
        self.cfg['routing']['retry_grids']=[2.5]
        report=planner.trial(placed,self.cfg)
        self.assertLessEqual(next(r['trace_mil'] for r in report['links'] if r['net']=='NRST'),376)


if __name__=='__main__':
    unittest.main()

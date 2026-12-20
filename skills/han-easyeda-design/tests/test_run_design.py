"""Runner safety tests. No live session, network or editor required."""
import contextlib
from copy import deepcopy
import io
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import run_design as runner


class Runner(unittest.TestCase):
    def setUp(self):
        self.example = ROOT / 'assets' / 'rc-demo.json'
        self.plan = runner.load(self.example)
        self.folder = Path('simulated-receipts')
        self.ctx = {'session':'dedicated', 'ids':{'project':'a'}}
        self.sessions = [{'sessionId':'dedicated', 'origin':'cli', 'status':'alive'}]
        self.docs = {'client.json':{'version':'1'}, 'context.json': self.ctx, 'plan.json':self.plan,
                     'layout.json':{}, 'inspect.json':{'pins':{'J1.1':[10,20]}}, 'sch-netlist.json':{'components':[1]},
                     'initial-pcb-netlist.json':{'components':[2]}}
        self.docs['layout-pause.json'] = {'sha256':{name:'unchanged' for name in self.docs}}

    def export_stage(self, audit, *, assembly='pass', mode='live', receipt=True):
        self.ctx['ids']['pcb']='target'
        self.plan['pcb'].update(layers=4,reference_check=dict(protect_return=['VIN'],ground='GND'))
        r=dict(files=sorted(runner.EXPORT_FILES),drcCount=0,failedItems=0,ratlines=0,issues=[])
        captured={}
        def collect(p,value):
            captured[p.name]=value
        with patch.object(runner,'js',return_value=r) as call, \
             patch.object(runner,'load',return_value={}),patch.object(runner,'dump',side_effect=collect), \
             patch.object(Path,'is_file',return_value=True),patch.object(Path,'stat') as stat, \
             patch.object(Path,'iterdir',return_value=[]),patch.object(runner,'ZipFile') as pack, \
             patch.object(runner,'compare',return_value=[]), \
             patch.object(runner,'validated_parts',return_value={'status':assembly}) as check, \
             patch('check_build.check_build',return_value=audit),contextlib.redirect_stdout(io.StringIO()):
            stat.return_value.st_size=32
            pack.return_value.__enter__.return_value.testzip.return_value=None
            if mode=='live':
                runner.run_stage('cli',self.folder,self.ctx,self.plan,'export')
                check.assert_called_once_with(self.folder,self.plan,'target')
                return captured['manifest.json']
            result=runner.verify_export(self.folder,self.plan,self.ctx['ids'],r if receipt else None,persist=False)
            call.assert_not_called()
            self.assertFalse(captured)
            return result

    def test_four_layer_export_only_defers_physical_review(self):
        audit=dict(status='review',geometry_status='match',manual_checks=['confirm_physical_stack_and_return_path'],
                   review=[],differences=[],gerber={'pour_check':{'reference_check':'screened'}})
        for mode in ('live','offline'):
            result=self.export_stage(audit,mode=mode)
            self.assertEqual((result['build_status'],result['geometry']),('review','match'))
            self.assertTrue(result['export_complete'])
            self.assertFalse(result['production_release'])
        for changes in (dict(review=['foreign gap']),dict(geometry_status='different'),
                        dict(differences=['G2 mismatch']),dict(manual_checks=['other']),
                        dict(gerber={'pour_check':{'reference_check':'unverified'}})):
            with self.assertRaisesRegex(ValueError,'geometry'):
                self.export_stage(dict(audit,**changes))
        with self.assertRaisesRegex(ValueError,'assembly'):
            self.export_stage(audit,assembly='review')
        with self.assertRaisesRegex(ValueError,'no export receipt'):
            self.export_stage(audit,mode='offline',receipt=False)

    def test_mechanical_evidence_needed_before_cleaning_pcb_for_pause(self):
        clean={'projectId':'a','components':{'u':{'pinInfoMap':{'1':{'number':'1','net':'SIG'}}}}}
        raw=deepcopy(clean)
        raw['components']['u']['pinInfoMap']['']={'number':'','net':''}
        self.plan['pcb']['mechanical_npth']={'J1':2}
        self.docs.update({'resume-sch.json':self.docs['sch-netlist.json'],'resume-pcb.json':raw,
                          'initial-pcb-netlist.json':raw})
        with patch.object(runner.check_transfer,'pcb_electrical',return_value=(clean,['J1'])), \
             patch.object(runner.check_transfer,'check_mechanical',return_value={'status':'match'}) as mech, \
             patch.object(Path,'read_bytes',return_value=b'saved'),patch.object(runner,'dump'), \
             patch.object(runner,'js') as execute:
            self.assertEqual(self.resume(self.plan,execute),self.ctx)
            mech.assert_called_once_with(b'saved',self.ctx['ids'],{'J1':2},pcb=raw)
            mech.side_effect=ValueError('wrong hole count')
            with self.assertRaisesRegex(ValueError,'wrong hole count'):
                self.resume(self.plan,execute)
            with self.assertRaisesRegex(ValueError,'Unnumbered'):
                runner.electrical_pcb(self.folder,raw,{'pcb':{}},self.ctx['ids'],'resume-')

    def test_offline_mode_forbids_apply_and_checks_plan(self):
        with patch.object(subprocess,'run') as launch,patch.object(runner,'dump') as dump, \
             contextlib.redirect_stderr(io.StringIO()), \
             patch.object(sys,'argv',['run',str(self.example),'--out',str(self.folder),'--recheck-export','--apply']):
            self.assertEqual(runner.main(),1)
            with patch.object(runner,'load',side_effect=[self.ctx,{}]):
                with self.assertRaisesRegex(ValueError,'final plan'):
                    runner.recheck_export(self.folder,self.plan)
            launch.assert_not_called()
            dump.assert_not_called()

    def test_unplaced_intent_requests_planning_without_launch(self):
        intent=ROOT / 'assets' / 'stm32-intent.json'
        with patch.object(sys,'argv',['run',str(intent)]), patch.object(subprocess,'run') as launch, \
             contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(runner.main(),1)
            self.assertIn('plan_board.py',err.getvalue())
            self.assertNotIn('active document',err.getvalue())
            launch.assert_not_called()

    def test_dry_run_never_launches(self):
        with patch.object(sys, 'argv', ['run',str(self.example)]), \
                patch.object(subprocess, 'run') as launch, patch.object(runner, 'dump') as write:
            self.assertEqual(runner.main(), 0)
            launch.assert_not_called()
            write.assert_not_called()

    def test_auto_trial_neither_launches_nor_writes(self):
        argv=['run',str(ROOT/'assets/stm32-intent.json'),'--auto-config',str(ROOT/'assets/stm32-config.json')]
        with patch.object(subprocess,'run') as launch, patch.object(runner,'dump') as write, \
                contextlib.redirect_stdout(io.StringIO()) as out,contextlib.redirect_stderr(io.StringIO()):
            with patch.object(sys,'argv',argv):
                self.assertEqual(runner.main(),0)
            self.assertIn('prediction_only',out.getvalue())
            for flag in ('--resume-layout','--recheck-export'):
                with patch.object(sys,'argv',argv+[flag,'--apply']):
                    self.assertEqual(runner.main(),1)
            launch.assert_not_called()
            write.assert_not_called()

    def test_ground_planes_cannot_substitute_for_an_unplanned_signal(self):
        self.plan['pcb']['routes']=[]
        with patch.object(runner,'load',return_value=self.plan), patch.object(subprocess,'run') as launch, \
             patch.object(sys,'argv',['run','test','--apply','--name','test','--out','test']), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(runner.main(),1)
            self.assertIn('VIN',err.getvalue())
            launch.assert_not_called()

    def test_failed_measured_routing_stops_before_resume_or_draw(self):
        with patch.object(runner,'load',return_value={'predicted':True}),patch.object(runner,'js') as send, \
                patch.object(runner,'resume_layout') as resume,patch.object(runner,'dump') as write:
            with self.assertRaisesRegex(ValueError,'Stopped at layout'):
                runner.continue_auto('cli',self.folder,self.plan,{},'1')
            resume.assert_not_called()
            send.assert_not_called()
            write.assert_not_called()

    def test_draw_preflight_resolves_actual_pads_before_sending(self):
        def pad(ref,n,x,y,net,layer=1):
            return dict(ref=ref,number=n,net=net,x=x,y=y,layer=layer)
        items=[pad('J1','1',100,100,'VIN'),pad('R1','1',210,100,'VIN'),
               pad('R1','2',300,180,'VOUT'),pad('C1','2',380,180,'VOUT'),pad('J2','1',450,180,'VOUT'),
               pad('C1','1',550,250,'GND'),pad('J1','2',160,100,'GND',12)]
        layout={'layers':2,'pads':items}
        with patch.object(runner,'load',return_value=layout),patch.object(runner,'js') as send, \
                patch.object(runner,'dump') as write:
            def draw():
                runner.run_stage('cli',self.folder,self.ctx,self.plan,'draw')
            with self.assertRaisesRegex(ValueError,'J1.2'):
                draw()
            items[-1]['layer']=2
            items.append(dict(items[0]))
            with self.assertRaisesRegex(ValueError,'ambiguous'):
                draw()
            items.pop()
            send.assert_not_called()
            write.assert_not_called()
            draw()
            send.assert_called_once()
            self.assertEqual(write.call_args.args[1],dict(segments=4,deferred=0,vias=1,pad_centres=7))

    def test_cli_failure_or_partial_json(self):
        for out in [b'bad response',b'{"ok":false,"value":{"ok":true}}',b'{"ok":true,"value":null}']:
            with self.subTest(out=out), patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess(
                    [], 0, out, b'')), self.assertRaises(ValueError):
                runner.invoke_cli('cli','invoke')

    def test_timeout_no_replay(self):
        with patch.object(runner,'dump') as write, patch.object(
                subprocess, 'run', side_effect=subprocess.TimeoutExpired('invoke',165)) as launch:
            with self.assertRaises(subprocess.TimeoutExpired):
                runner.js('cli','session',self.folder,'draw','return {};')
            launch.assert_called_once()
            write.assert_called_once()
            self.assertEqual(write.call_args.args[0].name, 'draw.sent.json')

    def test_existing_output_stops_before_session(self):
        with patch.object(sys,'argv',['run',str(self.example),'--cli','mock','--name','new',
                          '--apply','--out',str(ROOT/'assets')]), \
                patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'JLCEDA',b'')), \
                patch.object(runner,'start') as start, patch.object(runner,'dump') as write, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(runner.main(),1)
            self.assertIn('new or empty',err.getvalue())
            start.assert_not_called()
            write.assert_not_called()

    def resume(self, plan, execute):
        with patch.object(runner,'load',side_effect=lambda p:deepcopy(self.docs[p.name])), \
                patch.object(runner,'hash_file',return_value='unchanged'), \
                patch.object(Path,'exists',return_value=False), \
                patch.object(runner,'invoke_cli',return_value=self.sessions), \
                patch.object(runner,'js',execute), \
                patch.object(runner,'inspect_netlist'), patch.object(runner.sch,'check',return_value={'failed':0}):
            return runner.resume_layout('cli',self.folder,plan,'1')

    def test_paused_route_edit_allowed(self):
        plan=deepcopy(self.plan)
        plan['pcb']['routes'][0]['width']+=1
        self.docs['resume-sch.json']=self.docs['sch-netlist.json']
        self.docs['resume-pcb.json']=self.docs['initial-pcb-netlist.json']
        with patch.object(runner,'js') as execute:
            self.assertEqual(self.resume(plan,execute),self.ctx)
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args[3],'resume')
            self.assertNotIn('importChanges', execute.call_args.args[4])
            self.assertEqual(execute.call_args.kwargs['plan']['inspectedPins'],self.docs['inspect.json']['pins'])

    def test_pause_cannot_drop_or_relax_a_reference_check(self):
        self.plan['pcb']['reference_check']={'ground':'GND','protect_return':['VIN'],'return_margin':3}
        with patch.object(runner,'js') as execute:
            for new in (None,dict(self.plan['pcb']['reference_check'],return_margin=1)):
                changed=deepcopy(self.plan)
                if new is None:changed['pcb'].pop('reference_check')
                else:changed['pcb']['reference_check']=new
                with self.assertRaisesRegex(ValueError,'only routes'):
                    self.resume(changed,execute)
            execute.assert_not_called()

    def test_missing_inspected_pins_stops_resume(self):
        self.docs['layout-pause.json']['sha256'].pop('inspect.json')
        with patch.object(runner,'js') as execute, self.assertRaisesRegex(ValueError,'Incomplete'):
            self.resume(self.plan,execute)
        execute.assert_not_called()

    def test_pause_protects_layout_session_and_receipts(self):
        with patch.object(runner,'js') as execute:
            altered=deepcopy(self.plan)
            altered['pcb']['placements']['J1'][0]+=1
            with self.assertRaisesRegex(ValueError,'only routes'):
                self.resume(altered,execute)
            self.sessions[0]['origin']='manual'
            with self.assertRaisesRegex(ValueError,'dedicated CLI'):
                self.resume(self.plan,execute)
            hashes=self.docs['layout-pause.json']['sha256']
            hashes['plan.json']='changed'
            with self.assertRaisesRegex(ValueError,'Changed evidence'):
                self.resume(self.plan,execute)
            hashes.pop('layout.json')
            with self.assertRaisesRegex(ValueError,'Incomplete'):
                self.resume(self.plan,execute)
            execute.assert_not_called()

    def test_pause_rejects_changed_components(self):
        self.docs['resume-sch.json']={'components':[3]}
        with patch.object(runner,'js') as execute, self.assertRaisesRegex(ValueError,'component data'):
            self.resume(self.plan,execute)


if __name__ == '__main__':
    unittest.main(verbosity=2)

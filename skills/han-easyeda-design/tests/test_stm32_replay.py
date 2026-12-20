"""Offline comparisons against the STM32 trial. Runner receipts use a temporary folder."""
import argparse
import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import auto_place
import auto_route
import check_build as build
from check_silk import check_package
import run_design as runner
from plan_board import placement, routing

FIXTURE=None


def read(p):
    return build.parse(p.read_bytes())


class STM32Trial(unittest.TestCase):
    def test_trial_requires_every_numbered_pad_to_have_a_role(self):
        design=read(ROOT/'assets/stm32-intent.json')
        cfg=read(ROOT/'assets/stm32-config.json')
        design['rules']['groups']['GND']['required'].remove('U1.15')
        design['wires']=[w for w in design['wires'] if 'U1.15' not in w['points']]
        next(w for w in design['wires'] if w['net']=='GND').pop('label')
        with self.assertRaisesRegex(ValueError,'U1.15'):
            placement(design,cfg)

    def test_conflicting_purchase_code_stops_before_editor(self):
        design=read(ROOT/'assets/stm32-intent.json')
        cfg=read(ROOT/'assets/stm32-config.json')
        design['parts'][0]['code']='C99999999'
        with self.assertRaisesRegex(ValueError,'U1.*Supplier Part'):
            placement(design,cfg)

    def test_trial_without_limits(self):
        # Predicted pads only. This trial needs the shipped assets, no project archive.
        cfg = read(ROOT/'assets/stm32-config.json')
        design = read(ROOT/'assets/stm32-intent.json')
        settings = cfg['placement']
        settings.pop('limits')
        settings['zones'].update(C1=[750,710,850,810], C3=[220,710,320,810],
                                 C4=[400,400,550,525])
        settings['zone_weight'] = 30
        placed = placement(design, cfg)
        poses = placed['pcb']['placements']
        self.assertEqual(len(poses), 13)
        for ref, pose in settings['fixed'].items():
            self.assertEqual(poses[ref], pose)
        predicted = auto_place.project(placed, cfg, poses)
        self.assertTrue(predicted['predicted'])
        self.assertEqual(len(predicted['pads']), 63)
        routed = auto_route.route(placed, predicted, dict(cfg['routing'],
                                  footprints=cfg['footprints'], pad_layers=cfg['pad_layers']))
        # Assert the expected scope; legal path or via counts may vary by solver.
        self.assertEqual({line['net'] for line in routed['routes']}, set(design['rules']['groups']))
        self.assertEqual({line['layer'] for line in routed['routes']}, {1})
        self.assertEqual({via['net'] for via in routed['vias']}, {'GND'})
        self.assertEqual(placed['pcb']['reference_check']['protect_return'], ['SWCLK','SWDIO'])
        self.assertFalse(placed['pcb']['routes'] or placed['pcb']['vias'])


class STM32Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if FIXTURE is None:
            raise unittest.SkipTest('supply --fixture with the archived trial root')
        cls.first=FIXTURE/'交付'
        cls.middle=FIXTURE/'STM32F030-双面铺铜'
        cls.final=FIXTURE/'STM32F030-RevA'
        cls.config=read(ROOT/'assets/stm32-config.json')

    def audit(self,folder,plan=None,recheck=True):
        return build.check_build(folder,read(folder/'ids.json'),(plan or read(folder/'plan.json'))['pcb'],
                                 read(folder/'draw.json'),routing_config=self.config if recheck else None)

    def test_original_and_revised_silk(self):
        for folder, count in [(FIXTURE/'design',10),(self.middle,0),(self.final,0)]:
            with self.subTest(folder=folder.name):
                report=check_package((folder/'gerber.zip').read_bytes())
                self.assertEqual(report['sides']['top']['intersection_count'],count)
                self.assertEqual(report['status'],'review' if count else 'clear')

    def test_three_saved_boards_with_zero_drc(self):
        for folder,status,count in ((self.first,'different',3),(self.middle,'review',3),(self.final,'match',0)):
            with self.subTest(folder=folder.name):
                doc=self.audit(folder)
                self.assertEqual(doc['drc'],dict(state='passed',total=0,failed=0,ratlines=0))
                self.assertEqual(doc['status'],status,doc)
                self.assertEqual(doc['filled_layers'],[2] if folder==self.first else [1,2])
                check=doc['gerber']['pour_check']
                paths=check['protected_paths']
                self.assertEqual(len(paths),4)
                self.assertEqual(sum(len(row['gaps']) for row in paths),count)
                if count:
                    self.assertEqual({g['nearest_pth']['pin'] for row in paths for g in row['gaps']},
                                     {'J2.2','J2.1','J3.5'})
                if folder==self.final:
                    self.assertEqual(check['reference_check'],'screened')
                    self.assertEqual(check['layers']['GTL']['regions'],3)
                    self.assertEqual(check['layers']['GBL']['regions'],1)
                    self.assertTrue(all(v['via_centers_inside']==9 and v['track_match']
                                        for v in check['layers'].values()))

    def test_reroute_using_real_pads_and_preserved_checks(self):
        draft=placement(read(ROOT/'assets/stm32-intent.json'),self.config)
        plan,report=routing(draft,self.config,read(self.final/'layout.json'))
        self.assertEqual((report['parts'],report['pads']),(13,63))
        result=self.audit(self.final,plan,recheck=False)
        self.assertEqual(result['status'],'match',result)
        self.assertEqual(result['reference_policy']['source'],'plan')
        self.assertEqual(result['gerber']['pour_check']['reference_check'],'screened')
        plan['pcb'].pop('reference_check')
        self.assertEqual(plan,read(self.final/'plan.json'))

    def test_implicit_legacy_profile_is_conservative(self):
        check=self.audit(self.middle,recheck=False)
        self.assertEqual(check['status'],'review')
        self.assertEqual(len(check['gerber']['pour_check']['protected_paths']),4)

    def test_auto_runner_against_archived_responses(self):
        """Exercise the real Python workflow. Substitute the editor, never a live session.

        This archive began with a hand-staged schematic. Only its final inspected
        positions stand in for the early place/wire replies. The layout, resume
        exports and Rev A manufacturing files are actual archived evidence.
        """
        design=FIXTURE/'design'
        if not (design/'inspect.json').is_file():
            self.skipTest('also needs the original design/ schematic receipts')
        ctx=read(design/'context.json')
        stages=[]
        def cli(exe,*args,**kw):
            self.assertEqual(args,('session','list'))
            return [dict(sessionId=ctx['session'],origin='cli',status='alive')]
        def start(exe,folder,plan,args):
            self.assertFalse(plan['pcb']['routes'] or plan['pcb']['vias'])
            runner.dump(folder/'context.json',ctx)
            return ctx
        def reply(exe,session,folder,stage,*args,**kw):
            self.assertEqual(session,ctx['session'])
            stages.append(stage)
            for fn in {'inspect':['sch-netlist.json','sch-drc.json'],
                       'transfer':['initial-pcb-netlist.json'],
                       'resume':['resume-sch.json','resume-pcb.json'],
                       'export':runner.EXPORT_FILES}.get(stage,[]):
                shutil.copyfile((self.final if stage=='export' else design)/fn,folder/fn)
            if stage in ('place','wire','inspect'):
                result=read(design/'inspect.json')
            else:
                result=read((design if stage=='resume' else self.final)/(stage+'.json'))
            runner.dump(folder/(stage+'.json'),result)
            return result
        with tempfile.TemporaryDirectory() as work:
            out=Path(work)/'result'
            # The archived board is the original placement. Don't substitute
            # a new candidate's predicted poses for actual old editor replies.
            intent=read(ROOT/'assets/stm32-intent.json')
            intent['goals']=read(ROOT/'assets/stm32-goals.json')
            intent['goals'].pop('search')
            intent['sizing']=[dict(source='test assumptions for LED',
                pin_nets={'R2.1':'3V3','R2.2':'LED_A'},
                spec=dict(kind='led_series',ref='R2',supply_v=[3.3,3.3],forward_v=[1.8,2.4],
                          current_ma=[0.8,1.6],candidates_ohm=[680,1000,1500],tol_pct=1,max_power_mw=50))]
            runner.dump(Path(work)/'intent.json',intent)
            argv=['run',str(Path(work)/'intent.json'),'--auto-config',str(ROOT/'assets/stm32-config.json'),
                  '--circuits',str(ROOT/'assets/stm32-circuits.json'),
                  '--apply','--name','mock','--out',str(out),'--cli','mock']
            with patch.object(sys,'argv',argv),patch.object(runner,'start',start),patch.object(runner,'js',reply), \
                 patch.object(runner,'invoke_cli',cli),patch.object(subprocess,'run',return_value=subprocess.CompletedProcess(
                    [],0,b'archive-version',b'')) as run,contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(runner.main(),0,errors.getvalue())
                self.assertEqual(stages,['place','wire','inspect','transfer','layout','resume','draw','export'])
                routed=read(out/'routed-plan.json')
                self.assertEqual(routed['pcb']['routes'],read(self.final/'plan.json')['pcb']['routes'])
                self.assertEqual(read(out/'copper-preflight.json')['pad_centres'],63)
                metrics=read(out/'auto-routing.json')['metrics']
                self.assertEqual(metrics['segments'],107)
                self.assertEqual(set(metrics['by_net']),set(routed['rules']['groups']))
                self.assertEqual(metrics['by_net']['3V3']['widths_mil'],[10])
                self.assertEqual(metrics['by_net']['GND']['vias'],9)
                self.assertEqual(metrics['by_net']['GND']['pour_layers'],[1,2])
                self.assertEqual(sum(v['paths'] for v in metrics['by_net'].values()),metrics['paths'])
                self.assertEqual(read(out/'sch-check.json')['failed'],0)
                self.assertEqual(read(out/'manifest.json')['build_status'],'match')
                self.assertFalse(read(out/'manifest.json')['production_release'])
                links=read(out/'manifest.json')['links']
                self.assertEqual(len(links),8)
                self.assertEqual(links,read(out/'copper-preflight.json')['links'])
                self.assertEqual(links,read(out/'auto-routing.json')['links'])
                self.assertNotIn('trace_mil',next(l for l in links if l['net']=='GND'))
                reset=next(l for l in links if l['net']=='NRST')
                self.assertAlmostEqual(reset['center_mil'],164)
                self.assertAlmostEqual(reset['trace_mil'],374.599,places=3)
                sizing=read(out/'sizing-check.json')
                self.assertEqual(sizing[0]['values_ohm'],{'R2':1000})
                self.assertEqual(sizing[1]['values_ohm'],{'R1':10000})
                self.assertEqual(sizing[1]['other_pins'],{'BOOT0':['J1.1']})
                self.assertEqual(sizing[2]['values_pf'],{'C1':100000})
                self.assertEqual(sizing[2]['supplier_parts'],{'C1':'C14663'})
                self.assertAlmostEqual(sizing[2]['estimated_droop_mv'],41.3392857143)
                self.assertEqual(len(routed['sizing']),3)
                runner.recheck_export(out,routed)
                with (out/'sizing-check.json').open('a') as stream:
                    stream.write(' ')
                with self.assertRaisesRegex(ValueError,'changed evidence: sizing-check.json'):
                    runner.recheck_export(out,routed)
                with (out/'inspect.json').open('a') as stream:
                    stream.write(' ')
                with self.assertRaisesRegex(ValueError,'changed evidence: inspect.json'):
                    runner.recheck_export(out,routed)
                run.assert_called_once()

    def test_old_top_tracks_cannot_pass_as_new_even_without_manifest(self):
        read_bytes,is_file=Path.read_bytes,Path.is_file
        for with_manifest in (False,True):
            with self.subTest(manifest=with_manifest), patch.object(Path,'read_bytes',
                    lambda p:read_bytes(self.middle/'gerber.zip' if p==self.final/'gerber.zip' else p)),\
                    patch.object(Path,'is_file',lambda p:is_file(p) and (with_manifest or p.name!='SHA256.json')):
                doc=self.audit(self.final)
                self.assertEqual(doc['status'],'different')
                self.assertIn('GTL Track geometry/width differs from saved copper',doc['differences'])
                self.assertEqual('SHA256.json: changed export gerber.zip' in doc['differences'],with_manifest)
                self.assertEqual(doc['gerber']['pour_check']['reference_check'],'unverified')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--fixture',type=Path,required=True)
    FIXTURE=parser.parse_args().fixture
    unittest.main(argv=sys.argv[:1])

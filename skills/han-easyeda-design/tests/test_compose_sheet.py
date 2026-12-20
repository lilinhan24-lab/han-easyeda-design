"""Integration checks for native-ready schematic generation without an editor."""
import contextlib
from copy import deepcopy
from io import BytesIO,StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import compose_sheet as composer
import run_design
from sheet_review import archive_coverage
from architecture import solve
from draft_circuit import attach
from design_plan import validate


def asset(name):
    return run_design.load(ROOT/'assets'/(name+'.json'))


def rc():
    catalog=asset('rc-demo')
    base,cells,settings=composer.specification(catalog,asset('rc-sheet'))
    records=[]
    for part in base['parts'][:3]:
        ref=part['ref']
        connector=ref=='J1'
        d={k:part[k] for k in ('code','mpn','footprint')}
        d.update(symbol=ref+'S',device=ref+'D',package_id=ref+'F')
        attrs={'Supplier':'LCSC','Manufacturer Part':part['mpn'],'Supplier Part':part['code'],
               **base['rules']['parts'].get(ref,{})}
        if ref=='R1':
            attrs.update({'Tolerance':'±1%','Power(Watts)':'1/10W'})
        if ref=='C1':
            attrs['Voltage Rating']='50V'
        sides=[(-20,5,'left'),(-20,-5,'left')] if connector else [(-20,0,'left'),(20,0,'right')]
        pins=[dict(pinNumber=str(i),x=x,y=y,side=side) for i,(x,y,side) in enumerate(sides,1)]
        s=dict(uuid=d['symbol'],pins=pins,bodyBBox=dict(minX=-8,minY=-8,maxX=8,maxY=8))
        records.append(dict(ref=ref,id=d,attributes=attrs,s=s,
                            f=dict(uuid=d['package_id'],pads=[dict(padNumber=k) for k in ('1','2')])))
    return base,cells,settings,records


class Compose(unittest.TestCase):
    def test_infer_chain_and_bank_from_connections_without_hints(self):
        selected=solve(asset('architecture-demo'))['selected']
        for b in selected['blocks']:
            b.pop('layout')
            b['refs'].reverse()
        base,cells,cfg=composer.specification(asset('stm32-intent'),asset('stm32-sheet'),selected)
        led=next(c for c in cells if c['kind']=='chain')
        self.assertEqual(led['refs'],['R2','D1'])
        self.assertEqual(led['top'],'3V3')
        self.assertEqual(sum(c['kind']=='bank' for c in cells),3)
        block={'id':'mixed','refs':['A','B','C'],'nets':{'P':['A.1','B.1'],'X':['C.1'],
                                                         'G':['A.2','B.2','C.2']}}
        with self.assertRaisesRegex(ValueError,'ambiguous topology'):
            composer.infer_group(block,{'G'})

    def test_direct_runs_and_reflow_keep_sizing(self):
        inputs=rc()
        a,lib,report=composer.compile_sheet(*inputs,circuits=asset('rc-circuits'))
        self.assertEqual(report['sheet']['checked_segments'],7)
        self.assertEqual(a['wires'][0]['points'],['J1.1','R1.1'])
        self.assertEqual(len(lib['geometry']['pins']),8)
        self.assertTrue(report['sizing'][0]['pass'])
        b,cells,cfg=composer.specification(a,asset('rc-sheet'))
        cfg['view'][1]+=100
        updated,_,analysis=composer.compile_sheet(b,cells,cfg,inputs[-1])
        self.assertEqual(a['sizing'],updated['sizing'])
        self.assertEqual(report['sizing'],analysis['sizing'])
        self.assertNotEqual(a['parts'],updated['parts'])
        self.assertEqual(composer.preserved(a,updated,[])['checked'],8)
        self.assertNotIn('pcb',updated)
        with self.assertRaises(ValueError):
            validate(updated)

    def test_insufficient_area_and_inconsistent_connections(self):
        base,groups,cfg,rows=rc()
        with self.assertRaisesRegex(ValueError,'cannot fit'):
            composer.compile_sheet(base,groups,{**cfg,'view':[0,400,0,180]},rows)
        with self.assertRaisesRegex(ValueError,'adjacent'):
            composer.compile_sheet(base,groups,{**cfg,'direct':['GND']},rows)
        with self.assertRaisesRegex(ValueError,'exactly once'):
            composer.compile_sheet(base,groups[:-1],cfg,rows)

    def test_architecture_selection_falls_back_while_preserving_fixed_pins(self):
        data=asset('architecture-demo')
        original=asset('stm32-intent')
        verify=composer.screen(original,asset('stm32-sheet'),original,[])
        wrong=deepcopy(next(b for b in data['blocks'] if b['id']=='stm32f030'))
        wrong['id']='not-stocked'
        wrong['parts']['U1']['Supplier Part']='C99999'
        data['blocks'].insert(0,wrong)
        report=solve(data,check=verify)
        self.assertIn('stm32f030',report['selected']['ids'])
        self.assertTrue(any('differs from selected' in str(x['errors']) for x in report['comparison']))
        probe=next(b for b in data['blocks'] if b['id']=='probe')
        for a,b in [('SWDIO','NRST'),('3V3','GND')]:
            probe['nets'][a],probe['nets'][b]=probe['nets'][b],probe['nets'][a]
            report=solve(data,check=verify)
            self.assertIsNone(report['selected'])
            self.assertTrue(any('protected terminal' in str(x['errors']) for x in report['comparison']))
            probe['nets'][a],probe['nets'][b]=probe['nets'][b],probe['nets'][a]

    def test_no_indicator_at_32ma(self):
        data=asset('architecture-demo')
        original=asset('stm32-intent')
        b=next(b for b in data['blocks'] if b['id']=='regulated_input')
        b['sources']['3V3']['ma']=32
        self.assertIsNone(solve(data)['selected'])
        data['requires'].remove('indicator')
        for remove in ([],['R2','D1']):
            check=composer.screen(original,asset('stm32-sheet'),original,remove)
            selected=solve(data,check=check)['selected']
            if not remove:
                self.assertIsNone(selected)
                continue
            info=composer.scope_report(selected,[])
            self.assertEqual(info['rails'][0]['remaining_ma'],1.9)
            self.assertIn('SWDIO',info['connectivity_only'])
            self.assertEqual(info['signals'][0]['net'],'SWCLK')
            base,_,_=composer.specification(original,asset('stm32-sheet'),selected)
            self.assertEqual(composer.preserved(original,base,remove)['checked'],59)

    def test_schematic_only_run_stops_before_transfer(self):
        plan,_,_=composer.compile_sheet(*rc())
        with TemporaryDirectory() as folder:
            p=Path(folder)/'plan.json'
            run_design.dump(p,plan)
            argv=['run_design',str(p),'--apply','--cli','mock','--name','Test','--until','inspect',
                  '--out',str(Path(folder)/'draw')]
            with patch.object(sys,'argv',argv),patch.object(run_design,'start',return_value={}), \
                 patch.object(run_design,'run_stage') as step,patch.object(run_design.subprocess,'run') as proc, \
                 contextlib.redirect_stdout(StringIO()):
                proc.return_value.stdout=b'Editor mock'
                self.assertEqual(run_design.main(),0)
                self.assertEqual([c.args[-1] for c in step.call_args_list],['place','wire','inspect'])

    def test_archive_merge_reversal_and_lost_segment(self):
        def pack(end):
            stream=BytesIO()
            entries=[('DOCHEAD',dict(docType='SCH_PAGE',uuid='p')),('WIRE',{}),
                     ('ATTR',dict(key='NET',value='N',parentId='1')),
                     ('LINE',dict(lineGroup='1',startX=end,startY=-5,endX=10,endY=-5))]
            with ZipFile(stream,'w') as z:
                z.writestr('board.epru','\n'.join(json.dumps(dict(type=t,id=str(i)))+'||'+
                    json.dumps(row)+'|' for i,(t,row) in enumerate(entries)))
            return stream.getvalue()
        plan={'wires':[dict(net='N',points=['R1.1',[15,5]]),dict(net='N',points=[[15,5],[20,5]])]}
        item=dict(overlap={'pageUuid':'p'},pins={'R1.1':[10,5]})
        self.assertTrue(archive_coverage(plan,item,pack(20))['match'])
        with self.assertRaisesRegex(ValueError,'coverage'):
            archive_coverage(plan,item,pack(19))
        item['overlap']['pageUuid']='wrong'
        with self.assertRaisesRegex(ValueError,'page UUID'):
            archive_coverage(plan,item,pack(20))


if __name__=='__main__':
    unittest.main()

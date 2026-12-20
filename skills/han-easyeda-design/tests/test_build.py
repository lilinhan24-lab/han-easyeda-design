"""Synthetic EasyEDA exports, kept in memory. No editor or live board required."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from check_build import check_build, compare_routes


def archive(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def region(x=0, y=0, right=300, top=100):
    pts = [(x,y),(x,top),(right,top),(right,y),(x,y)]
    return "G36*\n" + ''.join(f"G01X{a*2540}Y{b*2540}D0{1 if i else 2}*\n"
                              for i,(a,b) in enumerate(pts)) + "G37*\n"


def layer(body):
    return ("%FSLAX45Y45*%\n%MOMM*%\nG04 Copper Start*\n" + body +
            "G04 Copper End*\nG04 Pad Start*\nG01X254000Y127000D03*\nG04 Pad End*\nM02*")


class Build(unittest.TestCase):
    def setUp(self):
        self.ids = dict(project='p', board='b', schematic='s', page='pg', pcb='target')
        ring = [[0, 0], [300, 0], [300, 100], [0, 100]]
        path = [0, 0, 'L', 0, 100, 300, 100, 300, 0, 0, 0]
        self.fill = [v/10 if isinstance(v,int) else v for v in path]
        self.layout = dict(layers=2, outline=ring, outlineWidth=8, placements={'J1': [100, 50, 0]},
                           routes=[dict(net='N', layer=1, width=8, points=['J1.1', [200, 50]])],
                           vias=[dict(net='N', x=200, y=50, hole=12, diameter=25)],
                           pours=[dict(net='N', layer=2, polygon=ring)],
                           labels=[dict(text='IN', size=30, stroke=5, x=90, y=80)])
        self.draw = dict(layers=2, layerIds=[1, 2], outlineId='edge', outlineSource=path,
                         placements={'J1': [100, 50, 0]},
                         pads=[dict(ref='J1', id='cp1', number='1', x=100, y=50, net='N', layer=1)],
                         routes=[dict(net='N', layer=1, width=8, points=[[100, 50], [200, 50]])],
                         vias=['v'], pours=[dict(id='pour', net='N', layer=2, lineWidth=1,
                                                 priority=0, fillCount=1)])
        self.records = [
            ('LAYER', 'top', dict(layerId=1, use=True)),
            ('LAYER', 'bot', dict(layerId=2, use=True)),
            ('LAYER', 'inner', dict(layerId=15, use=False)),
            ('POLY', 'edge', dict(path=path.copy(), layerId=11, width=8)),
            ('COMPONENT', 'c', dict(x=100, y=50, angle=0, layerId=1)),
            ('ATTR', 'a', dict(parentId='c', key='Designator', value='J1')),
            ('ATTR', 'b', dict(parentId='c', key='Footprint', value='fp')),
            ('PAD_NET', '["PAD_NET","c","1","p1"]', dict(padNet='N')),
            ('NET', '["NET","N"]', dict(retLine=True)),
            ('LINE', 'l1', dict(startX=150, startY=50, endX=100, endY=50,
                                layerId=1, netName='N', width=8)),
            ('LINE', 'l2', dict(startX=200, startY=50, endX=150, endY=50,
                                layerId=1, netName='N', width=8)),
            ('VIA', 'v', dict(netName='N', centerX=200, centerY=50, viaType='NORMAL',
                              holeDiameter=12, viaDiameter=25)),
            ('POUR', 'pour', dict(path=[path.copy()], layerId=2, netName='N', width=1,
                                  order=0, pourType={'pourType': 'SOLID'}, keepIsland=False)),
            ('POURED', '["POURED","pour"]', dict(pourFill=[dict(fill=True, path=[self.fill])])),
            ('STRING', 't', dict(layerId=3, x=90, y=80, text='IN', fontSize=30, strokeWidth=5,
                                 origin='CENTER_MIDDLE',angle=0,mirror=False,reverse=False)),
        ]
        self.records.extend([
            ('POUR', 'top-copper', dict(path=[['R',0,100,300,100,0,0]], layerId=1, netName='N', width=1,
                                       order=1, pourType={'pourType':'SOLID'}, keepIsland=False)),
            ('POURED', '["POURED","top-copper"]', dict(pourFill=[dict(fill=True,path=[self.fill])]))])
        self.layout['pours'].append(dict(net='N', layer=1, polygon=ring))
        self.draw['pours'].append(dict(id='top-copper',net='N',layer=1,lineWidth=1,priority=1,fillCount=1))
        self.documents = [
            ('DOCHEAD', '', dict(docType='BOARD', uuid='b')),
            ('DOCHEAD', '', dict(docType='SCH', uuid='s')), ('META', 'META', dict(board='b')),
            ('DOCHEAD', '', dict(docType='SCH_PAGE', uuid='pg')), ('META', 'META', dict(schematic='s')),
            ('DOCHEAD', '', dict(docType='FOOTPRINT', uuid='fp')),
            ('PAD', 'p1', dict(num='1', centerX=0, centerY=0, layerId=1)),
            ('DOCHEAD', '', dict(docType='PCB', uuid='other')), ('META', 'META', dict(board='other_board')),
            ('LINE', 'l1', dict(layerId=1, netName='wrong', width=7,
                                startX=0, startY=0, endX=50, endY=0)),
            ('DOCHEAD', '', dict(docType='PCB', uuid='target')), ('META', 'META', dict(board='b')),
        ]
        self.drc = dict(project='p', pcb='target', issues=[], drc=dict(
            state='passed', failedItems=0, totalCount=0, violations=[], groups=[dict(count=0)]),
            ratlines=dict(total=0, hasMore=False, items=[]))
        self.gerber = {f'board.{ext}': 'G01X10Y10D01*\nM02*' for ext in ('GTL', 'GBL', 'GKO')}
        for side, letter in [('Top','T'),('Bottom','B')]:
            for suffix, kind, x in [('O','Silkscreen',200000),('S','SolderMask',0)]:
                self.gerber[f'board.G{letter}{suffix}'] = (
                    f'G04 Layer: {side}{kind}Layer*\n%FSLAX45Y45*%\n%MOMM*%\n'
                    f'%ADD10C,1*%\nG54D10*\nG01X{x}Y0D03*\nM02*')
        self.gerber['pth.DRL'] = 'M48\nX1Y2\nM30'
        for ext in ('GTL','GBL'):
            self.gerber['board.'+ext] = layer(region())
        self.gerber['board.GTL'] = self.gerber['board.GTL'].replace('M02*',
            '%ADD10C,0.2032*%\nG04 Track Start*\nG54D10*\nG01X254000Y127000D02*\n'
            'G01X508000Y127000D01*\nG04 Track End*\nM02*')

    def test_silk_in_build(self):
        self.assertEqual(self.audit()['gerber']['silk_check']['status'],'clear')
        self.gerber['board.GTO']=self.gerber['board.GTO'].replace('X200000','X0')
        report=self.audit()
        self.assertEqual(report['geometry_status'],'review')
        self.assertEqual(report['gerber']['silk_check']['sides']['top']['intersection_count'],1)
        del self.gerber['board.GTO']
        self.assertEqual(self.audit()['geometry_status'],'review')

    def audit(self):
        epru = '\n'.join(json.dumps(dict(type=typ, id=i)) + '||' + json.dumps(d) + '|'
                         for typ, i, d in self.documents + self.records)
        files = {'board.epro2': archive({'project.epru': epru}), 'gerber.zip': archive(self.gerber),
                 'pcb-drc.json': json.dumps(self.drc).encode()}
        with patch.object(Path, 'is_file', lambda p: p.name in files), \
             patch.object(Path, 'read_bytes', lambda p: files[p.name]):
            return check_build(Path('test'), self.ids, self.layout, self.draw)

    def test_split_reversed_lines_and_outline(self):
        result = self.audit()
        self.assertEqual(result['status'], 'match', result)
        self.assertEqual(result['counts']['lines'], 2)

    def test_compacted_plan_overlap_reports_both_lengths(self):
        self.layout['routes'].append(dict(net='N', layer=1, width=8, points=[[145, 50], [120, 50]]))
        result = self.audit()
        self.assertEqual(result['status'], 'match', result)
        for source in ('draw', 'saved'):
            diff, = result['route_comparison'][source]['event_deltas']
            self.assertEqual(diff['status'], 'equivalent')
            self.assertGreater(diff['changed_events'], 0)
            self.assertEqual(diff['planned_length_mil'], 125)
            self.assertEqual(diff['observed_length_mil'], 100)
            self.assertEqual(diff['planned_overlap_mil'], 25)
            self.assertEqual(diff['retained_overlap_mil'], 0)
            self.assertEqual(diff['removed_overlap_mil'], 25)

    def test_off_axis_one_tick_is_not_an_inserted_point_on_a_perfect_diagonal(self):
        for mid in (1, 500, 2000):
            start, end, kink = (0, 0), (2*mid, 2*mid), (mid, mid+.0001)
            one = [('N', 1, 8, start, end)]
            two = [('N', 1, 8, start, kink), ('N', 1, 8, kink, end)]
            problems = []
            compare_routes(one, two, 'saved', problems)
            self.assertTrue(problems)

    def test_independent_rounding_on_a_diagonal_split_and_merge(self):
        # A repeated decimal from a metric plan. The two exported slopes differ by a tick.
        xy = [(x / .0254, (8-x) / .0254) for x in (1, 3, 7)]
        rounded = [tuple(round(v, 4) for v in p) for p in xy]
        def edges(a,b,c):
            return [('N', 1, 8, a, b), ('N', 1, 8, c, b)]
        def chord(a,b,c):
            return [('N', 1, 8, a, c)]
        for src,dst in [(chord(*xy), edges(*rounded)), (edges(*xy), chord(*rounded))]:
            problems = []
            info = compare_routes(src, dst, 'saved', problems)
            self.assertFalse(problems, info)
            self.assertEqual(info['event_deltas'][0]['status'], 'equivalent')
        bad = (rounded[1][0] + .0002, rounded[1][1])
        problems = []
        compare_routes(chord(*xy), edges(rounded[0], bad, rounded[2]), 'saved', problems)
        self.assertTrue(problems)

    def test_normalization_does_not_bridge_gaps_add_spurs_or_swap_widths(self):
        one = ('N', 1, 8, (0, 0), (100, 0))
        overlap = ('N', 1, 8, (25, 0), (50, 0))
        for actual in (
            [(*one[:4], (49.9999, 0)), (*one[:3], (50, 0), one[4])],
            [(*one[:4], (50, 0)), (*one[:3], (50.00001, 0), one[4])],
            [one, (*one[:3], (50, 0), (50, .0001))],
            [one, ('N', 1, 7.9999, *overlap[3:])],
            [one, ('N', 2, 8, *overlap[3:])],
            [one, ('M', 1, 8, *overlap[3:])],
            [one, overlap, overlap],
        ):
            with self.subTest(actual=actual):
                problems = []
                info = compare_routes([one, overlap], actual, 'saved', problems)
                self.assertTrue(problems, info)
                self.assertTrue(any(it['status'] == 'different' for it in info['event_deltas']))

    def test_selected_uuid_and_board_relation(self):
        self.ids['pcb'] = 'missing'
        self.assertIn('missing target DOCHEAD PCB', self.audit()['differences'])
        self.ids['pcb'] = 'target'
        self.documents[-1][2]['board'] = 'other_board'
        self.assertIn('different parent of PCB', self.audit()['differences'])

    def test_mismatches(self):
        for typ, key, bad in [('COMPONENT', 'x', 101), ('PAD_NET', 'padNet', 'bad'),
                              ('LINE', 'netName', 'bad'), ('LINE', 'width', 4), ('LINE', 'startX', 149),
                              ('LINE', 'layerId', 2), ('VIA', 'holeDiameter', 10), ('STRING', 'text', 'OUT'),
                              ('POURED', 'pourFill', []), ('POUR', 'netName', 'other'),
                              ('POLY', 'width', 9), ('LAYER', 'use', False)]:
            with self.subTest(typ=typ, key=key):
                rec = next(r for t, _, r in self.records if t == typ)
                before, rec[key] = rec[key], bad
                self.assertEqual(self.audit()['status'], 'different')
                rec[key] = before

    def four(self):
        self.layout['layers'] = self.draw['layers'] = 4
        self.draw['layerIds'] = [1, 2, 15, 16]
        self.layout['vias'][0].update(net='GND',x=30)
        next(r for kind,k,r in self.records if kind=='VIA').update(netName='GND',centerX=30)
        self.records[2][2].update(use=True,layerType='SIGNAL')
        self.records.append(('LAYER', 'inner2', dict(layerId=16, use=True,layerType='SIGNAL')))
        self.gerber.update({'In1.G1':layer(region()),'In2.G2':layer('')})
        self.records.extend([
            ('NET','["NET","GND"]',dict(retLine=True)),
            ('PAD_NET','["PAD_NET","c","2","p2"]',dict(padNet='GND')),
            ('POUR','inner-gnd',dict(path=[['R',0,100,300,100,0,0]],layerId=15,netName='GND',
                                     width=1,order=2,pourType={'pourType':'SOLID'},keepIsland=False)),
            ('POURED','["POURED","inner-gnd"]',dict(pourFill=[dict(fill=True,path=[self.fill])]))])
        self.documents.insert(7,('PAD','p2',dict(num='2',centerX=-50,centerY=0,layerId=12,plated=True,
                                                     defaultPad=dict(padType='ELLIPSE',width=35,height=35))))
        self.draw['pads'].append(dict(ref='J1',id='cp2',number='2',x=50,y=50,net='GND',layer=12))
        self.layout['pours'].append(dict(net='GND',layer=15,polygon=self.layout['outline']))
        self.draw['pours'].append(dict(id='inner-gnd',net='GND',layer=15,lineWidth=1,priority=2,fillCount=1))

    def test_four_layers(self):
        self.four()
        good=self.audit()
        self.assertEqual(good['status'],'match',good)
        self.assertEqual(set(good['gerber']['pour_check']['layers']),{'GTL','G1','G2','GBL'})
        for name in ('In1.G1','In2.G2'):
            data=self.gerber[name]
            self.gerber[name]='D01*\nM02*'
            self.assertNotEqual(self.audit()['status'],'match')
            self.gerber[name]=data
        self.gerber['In3.G3'] = self.gerber.pop('In2.G2')
        self.assertEqual(self.audit()['status'], 'different')

    def test_four_layer_shifted_and_empty_inner_copper_or_changed_top_width(self):
        self.four()
        for bad in (layer(''),layer(region(1,1,299,99))):
            self.gerber['In1.G1']=bad
            self.assertEqual(self.audit()['status'],'different')
        self.gerber['In1.G1']=layer(region())
        self.gerber['board.GTL']=self.gerber['board.GTL'].replace('0.2032','0.2050')
        self.assertEqual(self.audit()['status'],'different')

    def test_new_notch_between_unchanged_inner_vertices(self):
        self.four()
        extra="G01X254000Y254000D01*\nG01X254000Y180000D01*\nG01X300000Y180000D01*\nG01X300000Y254000D01*\n"
        self.gerber['In1.G1']=layer(region().replace('G01X762000Y254000D01*',extra+'G01X762000Y254000D01*'))
        r=self.audit()
        self.assertEqual(r['status'],'different')
        self.assertFalse(r['gerber']['pour_check']['layers']['G1']['linear_boundary_match'])

    def test_no_plane_or_swapped_inner_layer_inference(self):
        self.four()
        self.records[2][2]['layerType']='PLANE'
        self.assertEqual(self.audit()['status'],'review')
        self.records[2][2]['layerType']='SIGNAL'
        self.gerber['In1.G1']='G04 Layer: InnerLayer2*\n'+layer(region())
        self.assertEqual(self.audit()['status'],'review')

    def test_four_layer_projection_separate_from_physical_stack(self):
        self.four()
        self.layout['reference_check']=dict(protect_return=['N'],ground='GND')
        r=self.audit()
        self.assertEqual((r['status'],r['geometry_status']),('review','match'),r)
        self.assertEqual(r['gerber']['pour_check']['reference_check'],'screened')
        self.assertTrue(r['manual_checks'])
        self.gerber['In1.G1']=layer(region(0,0,300,30))
        r=self.audit()
        self.assertEqual(r['geometry_status'],'different')
        self.assertGreater(r['gerber']['pour_check']['protected_paths'][0]['residual_mm2'],0)

    def test_independent_pad_region_and_hole(self):
        for typ in ('PAD','REGION','HOLE'):
            self.records.append((typ,'extra',{} if typ=='HOLE' else dict(layerId=12)))
            r=self.audit()
            self.assertEqual(r['status'],'review')
            self.assertEqual(r['additional_geometry'][0]['id'],'extra')
            self.records.pop()

    def test_gerber_inventory(self):
        for name in self.gerber.copy():
            with self.subTest(name=name):
                old = self.gerber.pop(name)
                # Missing copper, outline or required drilling contradicts the build.
                # An absent silk/mask pair leaves the overlay unverified.
                expected = 'review' if name.endswith(('.GTO','.GTS','.GBO','.GBS')) else 'different'
                self.assertEqual(self.audit()['status'], expected)
                self.gerber[name] = old

    def test_unverified_drc(self):
        self.drc['ratlines']['hasMore'] = True
        self.assertEqual(self.audit()['status'], 'review')
        self.drc['ratlines']['hasMore'] = False
        self.drc['drc']['failedItems'] = 1
        self.assertEqual(self.audit()['status'], 'review')
        self.drc['project'] = 'wrong'
        self.assertEqual(self.audit()['status'], 'different')

    def test_both_sides_need_nonempty_fill(self):
        self.records[-1][2]['pourFill']=[]
        self.assertEqual(self.audit()['status'],'different')
        self.records=self.records[:-2]
        self.layout['pours'].pop()
        self.draw['pours'].pop()
        self.assertEqual(self.audit()['status'],'different')

    def test_historical_empty_fill_only(self):
        self.records.append(('POURED','["POURED","obsolete"]',dict(pourFill=[])))
        actual=self.audit()
        self.assertEqual(actual['obsolete_empty_fill_ids'],['obsolete'])
        self.assertEqual(actual['status'],'match')
        self.records[-1][2]['pourFill']=[dict(fill=True,path=[[1,2]])]
        self.assertEqual(self.audit()['status'],'different')

    def test_duplicate_dochead(self):
        self.records.append(('DOCHEAD', '', dict(docType='PCB', uuid='target')))
        with self.assertRaises(ValueError):
            self.audit()

    def test_gerber_flash_does_not_prove_fill(self):
        for ext in ('GTL','GBL'):
            filename='board.'+ext
            orig=self.gerber[filename]
            for bad in (layer(''), layer(region(501,0,550,100)), layer(region()+region(5,5,20,20))):
                with self.subTest(side=ext,data=bad[:60]):
                    self.gerber[filename]=bad
                    self.assertNotEqual(self.audit()['status'],'match')
            self.gerber[filename]=orig

    def test_mixed_track_export_even_with_same_region_count(self):
        for original,bad in [('508000','504000'),('0.2032','0.3048')]:
            old=self.gerber['board.GTL']
            self.gerber['board.GTL']=old.replace(original,bad)
            result=self.audit()
            self.assertEqual(result['status'],'different')
            self.assertFalse(result['gerber']['pour_check']['layers']['GTL']['track_match'])
            self.gerber['board.GTL']=old

    def test_unsupported_gerber_never_claims_verified_copper(self):
        data=layer(region())
        for bad in (data.replace('MOMM','MOIN'),data.replace('G36*','%LPC*%\nG36*'),
                    data.replace('G37*',''),data.replace('G01X0Y0D01','G01X100Y0D01'),
                    data.replace('G01X0Y0D02','G02X0Y0D02'),data.replace('G04 Copper Start*','')):
            with self.subTest(content=bad[:75]):
                self.gerber['board.GBL']=bad
                self.assertNotEqual(self.audit()['status'],'match')

    def test_silkscreen_orientation_or_mirror_changed(self):
        label=next(r for t,_,r in self.records if t=='STRING')
        for key,value in [('mirror',True),('angle',180),('origin','LEFT_TOP'),('reverse',True)]:
            before,label[key]=label[key],value
            self.assertEqual(self.audit()['status'],'different')
            label[key]=before

    def test_duplicate_decoded_fill_identity(self):
        self.records.append(('POURED','["POURED", "pour"]',self.records[-1][2]))
        with self.assertRaisesRegex(ValueError,'duplicate.*POURED'):
            self.audit()

    def test_reject_fake_fill_paths(self):
        f=self.records[-1][2]['pourFill'][0]
        for value in ([[]],[[0,1]],[[0,0,'L',10,10,0,0]]):
            f['path']=value
            self.assertNotEqual(self.audit()['status'],'match')


if __name__ == '__main__':
    unittest.main()


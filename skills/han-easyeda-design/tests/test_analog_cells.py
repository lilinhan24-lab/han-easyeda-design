"""Exercise five-pin analog symbols and real feedback paths without an editor."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from library_match import _position
from sheet_cells import draw_cell
from sheet_layout import arrange
from sheet_review import review


def _symbol(rows,x=20.5,y=20.5):
    return dict(pins=[dict(pinNumber=n,pinName=name,x=u,y=v,side=side)
                      for n,name,u,v,side in rows],
                bodyBBox=dict(minX=-x,minY=-y,maxX=x,maxY=y))


def _fixture(rectangular=False,swap_y=False):
    # Same number of terminals, different physical assignments for TI DCK and DBV.
    if rectangular:
        op=_symbol([('1','OUT',-35,10,'left'),('2','V-',-35,0,'left'),
                    ('3','IN+',-35,-10,'left'),('4','IN-',35,-10,'right'),
                    ('5','V+',35,10,'right')],25,20)
        roles=dict(plus='3',minus='4',out='1',vcc='5',gnd='2')
    else:
        y=-10 if swap_y else 10
        op=_symbol([('4','VOUT',40,0,'right'),('3','-IN',-40,y,'left'),
                    ('1','+IN',-40,-y,'left'),('5','V+',0,40,'top'),('2','V-',0,-40,'bottom')])
        roles=dict(plus='1',minus='3',out='4',vcc='5',gnd='2')
    group1=dict(kind='noninv',refs=['U1','R1','R2'],op_pins=roles.copy())
    group2=dict(kind='sallen_key',refs=['U2','R3','R4','C1','C2'],op_pins=roles.copy())
    parts={r:{'ref':r} for g in (group1,group2) for r in g['refs']}
    pair=_symbol([('2','2',20,0,'right'),('1','1',-20,0,'left')],10,5)
    symbols={r:deepcopy(op if r in ('U1','U2') else pair) for r in parts}
    nets={}
    for ref,(plus,minus,out) in [('U1',('VIN','FB','AMP')),('U2',('LP','VOUT','VOUT'))]:
        for role,net in dict(plus=plus,minus=minus,out=out,gnd='GND',vcc='VCC').items():
            nets[ref+'.'+roles[role]]=net
    for ref,ends in {'R1':('FB','AMP'),'R2':('FB','GND'),'R3':('AMP','MID'),
                     'R4':('MID','LP'),'C1':('MID','VOUT'),'C2':('LP','GND')}.items():
        nets[ref+'.1'],nets[ref+'.2']=ends
    return [group1,group2],parts,symbols,nets


def _gain_fixture(**kw):
    groups,parts,symbols,nets=_fixture(**kw)
    roles=groups[0]['op_pins']
    block=dict(kind='gain_sk',refs=['U1','R3','R4','C1','C2','R1','R2'],op_pins=roles)
    parts.pop('U2')
    symbols.pop('U2')
    parts['U1']['mpn']='TLV9061IDCKR'
    nets={key:value for key,value in nets.items() if not key.startswith('U2.')}
    nets['U1.'+roles['plus']]='LP'
    nets['U1.'+roles['out']]='VOUT'
    nets['R1.1'],nets['R1.2'],nets['R3.1']='VOUT','FB','VIN'
    return [block],parts,symbols,nets


def _validate(case,data,direct=('AMP',)):
    groups,parts,symbols,nets=data
    plan,report=arrange(groups,parts,symbols,nets,view=[60,1080,150,750],direct=direct)
    case.assertEqual(len(report['rows']),1)
    actual={key:w['net'] for w in plan['wires'] for key in w['points'] if isinstance(key,str)}
    case.assertEqual(actual,nets)
    pins={p['ref']+'.'+k['pinNumber']:_position(p,k['x'],k['y'])
          for p in plan['parts'] for k in symbols[p['ref']]['pins']}
    before={}
    for w in plan['wires']:
        n=w['net']
        points=[p if isinstance(p,str) else tuple(p) for p in w['points']]
        if w.get('branch'):
            case.assertTrue(points[0] in before[n] or points[-1] in before[n])
        elif n in before:
            case.assertTrue(w.get('label'))
            case.assertIn(n,('GND','VCC'))
        before.setdefault(n,set()).update(points)
    summary=review(plan,{'pins':pins})['summary']
    case.assertFalse(summary['counts'])
    case.assertEqual(summary['unresolved_segments'],0)
    return plan


class AnalogCells(unittest.TestCase):
    def test_gain_sk_distinct_feedback_paths(self):
        for swap in (False,True):
            data=_gain_fixture(swap_y=swap)
            if swap:
                data[3]['R1.1'],data[3]['R1.2']='FB','VOUT'
            plan=_validate(self,data,direct=())
            op=next(p for p in plan['parts'] if p['ref']=='U1')
            self.assertEqual(op['name_offset'],[15,-50])
            for net in ('FB','VOUT','LP','MID'):
                pins=[p for w in plan['wires'] if w['net']==net for p in w['points'] if isinstance(p,str)]
                self.assertCountEqual(pins,[k for k,v in data[3].items() if v==net])
            # The FB divider and C1 use separate explicit junctions on the output.
            out=[w['points'] for w in plan['wires'] if w['net']=='VOUT']
            tap=next(row[0] for row in out if row[-1] in ('R1.1','R1.2'))
            port=next(row[0] for row in out if row[-1]=='C1.2')
            self.assertIn(['U1.4',tap],out)
            self.assertNotEqual(tap,port)
            self.assertIn([tap,port],out)

    def test_gain_sk_with_bypass_bank_and_title_fits_two_rows(self):
        groups,parts,symbols,nets=_gain_fixture()
        groups.append(dict(kind='bank',refs=['C3','C4','C5','C6','C7','C8'],top='VCC'))
        for ref in groups[1]['refs']:
            parts[ref]=dict(ref=ref)
            symbols[ref]=symbols['C2']
            nets[ref+'.1'],nets[ref+'.2']='VCC','GND'
        _,report=arrange(groups,parts,symbols,nets,view=[60,1080,150,750],
                         title='Analog',gap=20)
        self.assertEqual(len(report['rows']),2)

    def test_gain_sk_rejects_collapsed_nodes_and_bad_returns(self):
        for key,net in [('C1.2','FB'),('C2.2','VOUT'),('R1.1','MID'),('R2.2','VCC'),
                        ('U1.3','VOUT'),('R3.1','FB'),('R3.1','GND')]:
            groups,parts,symbols,nets=_gain_fixture()
            nets[key]=net
            with self.subTest(key=key,net=net),self.assertRaises(ValueError):
                draw_cell(groups[0],parts,symbols,nets)
        groups,*rest=_gain_fixture(rectangular=True)
        with self.assertRaisesRegex(ValueError,'triangular'):
            draw_cell(groups[0],*rest)

    def test_dck_name_anchor_preserved_for_previous_cells(self):
        data=_fixture()
        for ref in ('U1','U2'):
            data[1][ref]['mpn']='TLV9061IDCKR'
        plan=_validate(self,data)
        self.assertEqual([p.get('name_offset') for p in plan['parts'] if p['ref'] in ('U1','U2')],
                         [[15,-50],[15,-50]])

    def test_tlv9061_dck_wiring_and_follower(self):
        plan=_validate(self,_fixture())
        branches=[w['points'] for w in plan['wires'] if w['net']=='AMP']
        self.assertEqual(branches[0][0],'U1.4')
        self.assertIn([branches[0][-1],'R3.1'],branches)
        # Both the inverting input and the capacitive feedback connect to OUT.
        dest=[p for w in plan['wires'] if w['net']=='VOUT' for p in w['points'] if isinstance(p,str)]
        self.assertCountEqual(dest,['U2.4','U2.3','C1.2'])

    def test_compatible_symbol_variants(self):
        _validate(self,_fixture(rectangular=True))
        _validate(self,_fixture(swap_y=True))
        data=_fixture()
        data[3]['C1.1'],data[3]['C1.2']='VOUT','MID'
        _validate(self,data)

    def test_distinct_package_mapping_and_reversed_inputs(self):
        for roles in [dict(plus='3',minus='4',out='1',vcc='5',gnd='2'),
                      dict(plus='3',minus='1',out='4',vcc='5',gnd='2')]:
            groups,*rest=_fixture()
            groups[0]['op_pins']=roles
            with self.assertRaisesRegex(ValueError,'pin name'):
                draw_cell(groups[0],*rest)

    def test_dont_draw_wrong_feedback(self):
        for group,key,net in [(0,'R1.2','GND'),(0,'R2.2','VCC'),(1,'U2.3','LP'),
                              (1,'C1.2','GND'),(1,'C2.2','VOUT'),(1,'R4.1','VIN')]:
            groups,parts,symbols,nets=_fixture()
            nets[key]=net
            with self.subTest(group=group,key=key,net=net),self.assertRaises(ValueError):
                draw_cell(groups[group],parts,symbols,nets)

    def test_unsupported_orientation_or_missing_part(self):
        groups,parts,symbols,nets=_fixture()
        symbols['U2']['pins'][0].update(x=0,y=40,side='top')
        with self.assertRaisesRegex(ValueError,'unsupported'):
            draw_cell(groups[1],parts,symbols,nets)
        groups[0]['refs'].pop()
        with self.assertRaisesRegex(ValueError,'part count'):
            draw_cell(groups[0],parts,symbols,nets)


if __name__=='__main__':
    unittest.main()

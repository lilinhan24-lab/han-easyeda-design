"""Small local symbols exercise the same coordinate and group rules as the CLI."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from sheet_cells import draw_cell
from library_match import _position


def symbol(*spec):
    return dict(pins=[dict(pinNumber=n,x=x,y=y,side=s) for n,x,y,s in spec],
                bodyBBox=dict(minX=-10,maxX=10,minY=-10,maxY=10))


def pair(n=20):
    # Right pin first in the data, to detect reliance on array order.
    return symbol(('2',n,0,'right'),('1',-n,0,'left'))


def draw(symbols,nets,kind,**opts):
    parts={r:dict(ref=r,code='C123') for r in symbols}
    block=dict(kind=kind,refs=list(parts),**opts)
    return draw_cell(block,parts,symbols,nets)


def pins_of(diagram,symbols):
    return {p['ref']+'.'+pin['pinNumber']:_position(p,pin['x'],pin['y'])
            for p in diagram['parts'] for pin in symbols[p['ref']]['pins']}


class Cells(unittest.TestCase):
    def test_filter_rotation_follows_actual_net_ownership(self):
        s={'R1':pair(),'C1':pair()}
        n={'R1.1':'IN','R1.2':'OUT','C1.2':'OUT','C1.1':'GND'}
        before=deepcopy(s)
        rc=draw(s,n,'filter',left='IN')
        pins=pins_of(rc,s)
        self.assertEqual([p['rotation'] for p in rc['parts']],[0,90])
        self.assertLess(pins['R1.1'][0],pins['R1.2'][0])
        self.assertGreater(pins['C1.2'][1],pins['C1.1'][1])
        output=[w for w in rc['wires'] if w['net']=='OUT']
        self.assertEqual(len(output),3)
        junction=output[0]['points'][-1]
        self.assertTrue(all(w.get('branch') and w['points'][0]==junction for w in output[1:]))
        n['C1.2'],n['C1.1']='GND','OUT'
        self.assertEqual(draw(s,n,'filter',left='IN')['parts'][1]['rotation'],270)
        self.assertEqual(s,before)
        self.assertFalse(any('x' in p for p in s.values()))

    def test_bank_uses_separate_creates_for_each_interior_tap(self):
        s={ref:pair(30 if ref=='SW1' else 20) for ref in ('SW1','C1','C2','C3')}
        n={ref+'.'+ep:v for ref in s for ep,v in [('1','RESET'),('2','GND')]}
        rc=draw(s,n,'bank',top='RESET')
        self.assertEqual({p['y'] for p in rc['parts']},{0})
        for net in ('RESET','GND'):
            w=[w for w in rc['wires'] if w['net']==net]
            self.assertEqual(len(w),5)
            self.assertFalse(w[0].get('branch'))
            self.assertTrue(all(edge.get('branch') for edge in w[1:]))
            for ref in ('C1','C2'):
                tap=next(edge for edge in w if any(isinstance(k,str) and k.startswith(ref+'.')
                                                   for k in edge['points']))
                point=tap['points'][0]
                self.assertEqual(sum(point in (v['points'][0],v['points'][-1]) for v in w),3)

    def test_chain_preserves_polarity_with_reverse_pins(self):
        s={'R1':pair(),'D1':symbol(('1',20,0,'right'),('2',-20,0,'left'))}
        n={'R1.1':'3V3','R1.2':'ANODE','D1.1':'ANODE','D1.2':'GND'}
        d=draw(s,n,'chain',top='3V3')
        pins=pins_of(d,s)
        self.assertEqual(d['wires'][1]['points'],['R1.2','D1.1'])
        self.assertEqual(len({x for x,y in pins.values()}),1)
        seq=[pins[k][1] for k in n]
        self.assertTrue(all(a>b for a,b in zip(seq,seq[1:])))

    def test_adapt_bank_pitch_to_wide_next_symbol(self):
        s={'A':pair(),'B':pair()}
        s['B']['bodyBBox'].update(minY=-100,maxY=100)
        n={'A.1':'P','A.2':'N','B.1':'P','B.2':'N'}
        d=draw(s,n,'bank',top='P')
        xa,xb=(p['x'] for p in d['parts'])
        self.assertGreater(xb-100,xa+10)
        self.assertEqual([pins_of(d,s)[k][0] for k in ('B.1','B.2')],[xb,xb])

    def test_io_mirrored_rotated_pin_and_long_net_gutter(self):
        s={'J1':symbol(('1',-20,0,'left'))}
        name='DATA_READY_ACTIVE_LOW'
        d=draw(s,{'J1.1':name},'io',mirror=True)
        tip=d['wires'][0]['points'][1]
        self.assertGreater(tip[0],20)
        self.assertGreater(d['bounds'][2]-tip[0],len(name)*4)
        d=draw(s,{'J1.1':name},'io',mirror=True,rotation=90)
        self.assertGreater(d['wires'][0]['points'][1][1],20)

    def test_io_local_group_stops_at_no_connect_and_other_sides(self):
        s={'U1':symbol(('1',-20,20,'left'),('2',-20,10,'left'),('3',-20,0,'left'),
                       ('4',-20,-10,'left'),('5',20,0,'right'))}
        n={'U1.'+str(i):'3V3' for i in (1,2,4,5)}
        d=draw(s,n,'io')
        w=d['wires']
        self.assertEqual(sum(bool(v.get('label')) for v in w),2)
        self.assertEqual(sum(not v.get('branch') for v in w),3)
        self.assertEqual({x for v in w for x in v['points'] if isinstance(x,str)},set(n))

    def test_reject_wrong_topology_before_drawing(self):
        s={'A':pair(),'B':pair()}
        n={'A.1':'IN','A.2':'OUT','B.1':'IN','B.2':'GND'}
        for kind in ('chain','bank'):
            with self.assertRaises(ValueError):
                draw(s,n,kind,top='IN')
        with self.assertRaises(ValueError):
            draw(s,n,'filter',left='IN')
        with self.assertRaises(ValueError):
            draw({'A':pair(22)},{'A.1':'IN'},'io')
        with self.assertRaises(ValueError):
            draw({'A':pair()},{'A.3':'IN'},'io')

    def test_reject_geometrically_impossible_or_ambiguous_symbol(self):
        for malformed in [
            symbol(('1',-20,0,'right')),
            symbol(('1',-20,0,'left'),('1',20,0,'right')),
            symbol(('1',-20,0,'left'),('2',-20,0,'left')),
            symbol(('1',-20,0,'left'),('2',-30,0,'left')),
        ]:
            with self.assertRaises(ValueError):
                draw({'A':malformed},{'A.1':'IN'},'io')


if __name__=='__main__':
    unittest.main()

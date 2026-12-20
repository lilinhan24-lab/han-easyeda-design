"""Board-level failure modes: layer keepouts, sub-mil kinks and lost copper."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from route_polish import polish, proposals
from route_readback import compare
from route_trials import rank


class RoutingCheck(unittest.TestCase):
    def setUp(self):
        self.pads=[['U.1','A',0,0,10,10,1,'RECT'],['J.1','A',100,20,10,10,1,'RECT'],
                   ['U.2','GND',0,40,10,10,1,'RECT']]
        pts=[[0,0],[28,0],[29,1],[81,1],[100,20]]
        self.d=dict(R=[['A',1,8,[a,b]] for a,b in zip(pts,pts[1:])],V=[],fails=[],issues=[])
        self.z=dict(id="p1",layer=1,margin=0,points=[[45,4],[55,4],[55,12],[45,12]])
        self.b=dict(lines=[['A',1,0,0,100,0,8,'l1'],['GND',2,3,4,5,6,12,'g1']],
                    vs=[['A',100,0,24,12,'v1']])

    def test_smooth_across_rows(self):
        original=deepcopy(self.d)
        def feasible(doc, patch):
            return rank(self.pads,{'one':doc},gap=6)['best']=='one'
        result,h=polish(self.d,self.pads,['A'],feasible=feasible,corridor=3)
        self.assertEqual(self.d,original)
        self.assertTrue(h)
        self.assertEqual(h[0]['removed_turns'],2)
        self.assertEqual(result['V'],self.d['V'])
        self.assertEqual({tuple(v)for row in result['R'] for v in row[3]},
                         {(0,0),(80,0),(100,20)})

    def test_blocked_edits_do_not_leak(self):
        for verdict in (False,None,1):
            out,h=polish(self.d,self.pads,['A'],feasible=lambda *args:verdict,corridor=3)
            self.assertEqual((out,h),(self.d,[]))
        with self.assertRaises(ValueError):
            polish(self.d,self.pads,['A'],feasible=None,corridor=3)
        self.assertFalse(list(proposals(self.d,self.pads,['A'],corridor=.01)))

    def test_tap_and_width_preserved(self):
        for mode in ('tap','via','width','land','offset'):
            d,pads=deepcopy(self.d),deepcopy(self.pads)
            if mode=='tap':d['R'].append(['A',1,8,[[29,1],[29,-35]]])
            if mode=='offset':d['R'].append(['A',1,8,[[30,-2],[30,-35]]])
            if mode=='via':d['V'].append(['A',29,1,20,10])
            if mode=='land':pads.append(['J.2','A',29,1,10,10,1,'RECT'])
            if mode=='width':d['R'][2][2]=12
            for _,patch in proposals(d,pads,{'A'},corridor=3):
                self.assertNotIn((29,1),patch['before'][1:-1],mode)

    def test_layer_aware_width_and_margin(self):
        def row(**kw):
            return rank(self.pads,{'one':self.d},gap=5,
                        track_keepouts=[dict(self.z,**kw)])['rows'][0]
        self.assertFalse(row()['eligible'])
        self.assertEqual(row()['track_keepout_hits'][0]['region'],'p1')
        self.assertTrue(row(layer=2)['eligible'])
        p=[[45,6],[55,6],[55,12],[45,12]]
        self.assertTrue(row(points=p)['eligible'])
        self.assertFalse(row(points=p,margin=1)['eligible'])
        for kw in (dict(layer=3),dict(margin=-1),dict(points=[[0,0],[1,1],[0,1],[1,0]])):
            with self.assertRaises(ValueError):row(**kw)

    def test_reopen_ignores_id_direction_but_detects_ground_omission(self):
        new=deepcopy(self.b)
        new['lines'][0]=['A',1,100,0,0,0,8,'rerouted']
        new['lines'].reverse()
        self.assertTrue(compare(self.b,new)['same'])
        new['lines'].pop(0)
        report=compare(self.b,new)
        self.assertFalse(report['same'])
        self.assertEqual(report['lines']['missing'][0][0],'GND')

    def test_reopen_records_multiplicity_and_context(self):
        for field,i,v in [('lines',1,2),('lines',6,10),('vs',4,10)]:
            new=deepcopy(self.b)
            new[field][0][i]=v
            self.assertFalse(compare(self.b,new)['same'])
        new=deepcopy(self.b)
        new['lines'].append(new['lines'][0][:-1]+['extra'])
        self.assertFalse(compare(self.b,new)['same'])
        self.assertFalse(compare(self.b,dict(self.b,pcb='another'))['same'])
        with self.assertRaises(ValueError):compare(self.b,dict(self.b,lines=self.b['lines']*2))


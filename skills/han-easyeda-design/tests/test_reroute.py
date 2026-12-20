"""Two-layer geometry examples for deterministic, bounded local rip-up."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from shapely.geometry import LineString, Point

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from auto_route import Board, NoPath, route


def pad(n,x,y,i=0,layer=1):
    return dict(ref=n+str(i),net=n,number='1',x=x,y=y,layer=layer,w=20,h=20)


class Reroute(unittest.TestCase):
    def setUp(self):
        border=[[0,0],[400,0],[400,320],[0,320]]
        self.plan=dict(pcb=dict(layers=2,outline=border,
            pours=[dict(layer=l,net='GND',polygon=border) for l in (1,2)]))
        # The horizontal nets reach the edge setback, forming top-layer barriers.
        self.layout=dict(layers=2,pads=[pad('A',23,110),pad('A',377,110,1),
                                      pad('B',200,23),pad('B',200,297,1)])
        self.cfg=dict(width=8,clearance=6.5,edge=12,hole=12,diameter=24,grid=5,
                      attempts=1,top_only=['B'],priority=['A','B'])

    def solve(self,**kw):
        return route(self.plan,self.layout,dict(self.cfg,**kw))

    def test_single_blocker_real_geometry(self):
        before=deepcopy((self.plan,self.layout,self.cfg))
        with self.assertRaisesRegex(ValueError,'Unreachable'):
            self.solve()
        result=self.solve(ripup_trials=1,widths={'A':12})
        self.assertEqual(result,self.solve(ripup_trials=1,widths={'A':12}))
        self.assertEqual(before,(self.plan,self.layout,self.cfg))
        self.assertEqual([v['net'] for v in result['vias']],['A','A'])
        for name,levels,w in [('A',[1,2,1],12),('B',[1],8)]:
            tracks=[t for t in result['routes'] if t['net']==name]
            self.assertEqual([t['layer'] for t in tracks],levels)
            self.assertTrue(all(t['width']==w for t in tracks))
            for p in self.layout['pads']:
                if p['net']==name:
                    self.assertLess(min(LineString(t['points']).distance(Point(p['x'],p['y']))
                                        for t in tracks),6)

    def test_group_needed_and_bounded(self):
        self.layout['pads'].extend([pad('D',23,210),pad('D',377,210,1)])
        self.cfg['priority']=['A','D','B']
        for settings in [dict(ripup_trials=1),dict(ripup_trials=8,ripup_group=1),
                         dict(ripup_trials=8,ripup_locked=['D'])]:
            with self.assertRaisesRegex(ValueError,'Unreachable'):
                self.solve(**settings)
        result=self.solve(ripup_trials=2,ripup_group=2)
        self.assertEqual({r['net'] for r in result['routes']},{'A','B','D'})
        self.assertEqual(len(result['vias']),4)

    def test_successful_order_never_rewritten(self):
        self.cfg['priority']=['B','A']
        self.assertEqual(self.solve(),self.solve(ripup_trials=10))

    def test_reference_and_protected_shapes_untouched(self):
        self.layout['pads'].extend([pad('GND',65,45,0,12),pad('GND',65,255,1,12)])
        b=Board(self.plan,self.layout,dict(self.cfg,ripup_trials=3,protect_return=['A']))
        with self.assertRaisesRegex(NoPath,'Unreachable'):
            b.solve()
        self.assertEqual([o.net for o in b.shadows],['A'])
        self.assertEqual(b._neighbors('B'),[])

    def test_displaced_failure_rolls_back_and_cannot_relax_rule(self):
        b=Board(self.plan,self.layout,dict(self.cfg,ripup_trials=3,allow_bottom=False))
        with self.assertRaisesRegex(NoPath,'Unreachable'):
            b.solve()
        self.assertEqual([t['net'] for t in b.routes],['A'])
        self.assertEqual([o.net for o in b.dynamic],['A'])
        self.assertFalse(b.vias)
        self.assertEqual(b.net,'B')

    def test_multi_pin_failed_prefix_removed(self):
        self.layout['pads'].append(pad('B',250,40,2))
        result=self.solve(ripup_trials=1,seed_pairs={'B':['B0.1','B2.1']})
        b=[r for r in result['routes'] if r['net']=='B']
        self.assertEqual(len(b),2)
        self.assertTrue(all(t['layer']==1 for t in b))

    def test_unrelated_routes_survive(self):
        self.layout['pads'].extend([pad('C',35,60),pad('C',100,60,1)])
        b=Board(self.plan,self.layout,dict(self.cfg,priority=['C','A','B'],ripup_trials=1))
        with patch.object(b,'_route_net',wraps=b._route_net) as route_net:
            b.solve()
        self.assertEqual([call.args[0] for call in route_net.call_args_list],['C','A','B','B','A'])

    def test_four_layers_reference_rechecked(self):
        self.plan['pcb']['layers']=self.layout['layers']=4
        self.plan['pcb']['pours'][1]['layer']=15
        self.layout['pads'].extend([pad('GND',70,55,0,12),pad('GND',290,215,1,12)])
        b=Board(self.plan,self.layout,dict(self.cfg,ripup_trials=1))
        with patch.object(b,'plane_check',wraps=b.plane_check) as checker:
            result=b.solve()
        self.assertEqual(checker.call_count,2)
        self.assertEqual(b.plane_layer,15)
        self.assertEqual([v['net'] for v in result['vias']],['A','A'])
        self.assertEqual({t['layer'] for t in result['routes']},{1,2})

    def test_reference_rejection_rolls_back(self):
        b=Board(self.plan,self.layout,dict(self.cfg,ripup_trials=1))
        with patch.object(b,'plane_check',side_effect=NoPath('GND','fragmented')) as checker:
            with self.assertRaisesRegex(NoPath,'Unreachable'):
                b.solve()
        checker.assert_called_once()
        self.assertEqual([t['net'] for t in b.routes],['A'])
        self.assertFalse(b.vias)

    def test_existing_verifier_can_still_reject(self):
        def reject(result):
            raise ValueError("independent check")
        with self.assertRaisesRegex(ValueError,"independent check"):
            route(self.plan,self.layout,dict(self.cfg,ripup_trials=1),verify_solution=reject)

    def test_invalid_controls(self):
        for kwargs in (dict(ripup_trials=True),dict(ripup_trials=-1),dict(ripup_group=0),
                       dict(ripup_locked='A'),dict(ripup_locked=['Z']),dict(ripup_locked=['A','A'])):
            with self.assertRaisesRegex(ValueError,"ripup_"):
                self.solve(**kwargs)


if __name__=="__main__":
    unittest.main()

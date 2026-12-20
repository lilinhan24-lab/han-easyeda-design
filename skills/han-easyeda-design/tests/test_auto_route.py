"""Offline trial routes with geometric checks, no editor or hardware required."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

from shapely.geometry import LineString, Point, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from auto_route import route


def pad(ref, net, x, y, layer=1, w=20, h=20, pin='1'):
    return dict(ref=ref, number=pin, net=net, x=x, y=y, layer=layer, w=w, h=h)


def outline(x,y,a,b):
    return [[x,y],[x,b],[a,b],[a,y]]


class AutoRoute(unittest.TestCase):
    def setUp(self):
        self.pcb = dict(layers=2, outline=outline(0,0,400,320),
                        pours=[dict(layer=2, net='GND', polygon=outline(12,12,388,308))])
        self.plan = dict(pcb=self.pcb)
        self.config = dict(width=8, clearance=6.5, edge=12, hole=12, diameter=24, grid=5)
        self.pads = [pad('U','A',40.3,161.1),pad('J','A',360,160,12)]
        self.layout = dict(layers=2,pads=self.pads)

    def solve(self, **extra):
        return route(self.plan,self.layout,{**self.config,**extra})

    def test_invalid_net_width_must_not_fall_back_to_default(self):
        for key in ('A ', 'a', 'other'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'widths'):
                self.solve(widths={key:10})
        solution=self.solve(widths={'A':10})
        self.assertEqual({r['width'] for r in solution['routes']},{10})

    def test_top_pour_entirely_in_edge_setback_is_not_effective(self):
        self.pcb['pours'].append(dict(layer=1,net='A',polygon=outline(1,1,12,80)))
        with self.assertRaisesRegex(ValueError,'pour.*layer 1'):
            self.solve()
        # An oversized pour border is fine if it actually reaches the legal area.
        self.pcb['pours'][-1]['polygon']=outline(-50,-30,415,350)
        self.solve()

    def test_unconnected_pad_inside_all_layer_keepout(self):
        self.pads.append(pad('NC','',130,70))
        with self.assertRaisesRegex(ValueError,'NC.1.*keepout'):
            self.solve(keepouts=[[135,65,138,75]])

    def test_adjacent_ground_pours_merge_without_cross_layer_bridges(self):
        self.pads.append(pad('G','GND',300,260,12))
        self.pcb['pours'][0]['polygon']=outline(12,12,210,308)
        self.pcb['pours'].append(dict(net='GND',layer=2,polygon=outline(190,12,388,308)))
        self.assertTrue(self.solve(protect_return=['A'])['routes'])
        self.pcb['pours'][1]['polygon']=outline(245,12,388,308)
        with self.assertRaises(ValueError): self.solve(protect_return=['A'])
        self.layout['layers']=self.pcb['layers']=4
        with self.assertRaisesRegex(ValueError,'adjacent'): self.solve(protect_return=['A'])

    def test_competing_fill_cannot_supply_ground_or_a_protected_reference(self):
        self.pads.append(pad('G','GND',300,260,12))
        self.pcb['pours'].append(dict(net='3V3',layer=2,polygon=outline(280,240,320,280)))
        with self.assertRaisesRegex(ValueError,'Ground through pad'): self.solve()
        with self.assertRaisesRegex(ValueError,'single reference'): self.solve(protect_return=['A'])

    def test_failed_protected_net_goes_first_on_retry(self):
        from auto_route import Board, NoPath
        self.pads.extend([pad('G','GND',100,260,12),pad('U2','B',50,50),pad('J2','B',330,50)])
        b=Board(self.plan,self.layout,dict(self.config,protect_return=['A','B']))
        original,calls=b.signals,[]
        def blocked_once(pins):
            calls.append(b.net)
            if calls==['A','B']:raise NoPath('B','blocked on first attempt')
            original(pins)
        b.signals=blocked_once
        b.solve()
        self.assertEqual(calls,['A','B','B','A'])

    def test_protected_trace_skirts_through_pad_cutout(self):
        self.pads.extend([pad('G','GND',100,260,12),pad('J2','',200,188,12)])
        result=self.solve(through_pad_gap=20, protect_return=['A'],direct_first=True)
        lines=[LineString(t['points']) for t in result['routes'] if t['net']=='A']
        self.assertTrue(lines)
        self.assertTrue(all(line.distance(box(190,178,210,198))>=24-1e-6 for line in lines))

    def test_protected_path_stays_over_reference_including_direct_optimization(self):
        from shapely.geometry import Polygon
        self.pads.append(pad('G','GND',100,260,12))
        plane=self.pcb['pours'][0]
        plane['polygon']=[[12,12],[12,308],[388,308],[388,12],[240,12],[240,185],[160,185],[160,12]]
        for direct in (True,False):
            with self.subTest(direct=direct):
                track,=self.solve(protect_return=['A'],return_margin=6,direct_first=direct)['routes']
                self.assertTrue(Polygon(plane['polygon']).covers(LineString(track['points']).buffer(10)))
        plane['polygon']=outline(12,200,388,308)
        with self.assertRaisesRegex(ValueError,'terminal'):
            self.solve(protect_return=['A'])

    def test_reference_foreign_pad_and_inner_layer(self):
        self.pads.extend([pad('G','GND',100,260,12),pad('B','B',200,160,2,w=80,h=42)])
        options=dict(protect_return=['A'],direct_first=True,return_margin=6)
        track,=self.solve(**options)['routes']
        self.assertGreaterEqual(LineString(track['points']).distance(box(160,139,240,181)),16.5-1e-6)
        # With inner GND the bottom pad does not cut the reference layer.
        self.layout['layers']=self.pcb['layers']=4
        self.pcb['pours'][0]['layer']=15
        track,=self.solve(**options)['routes']
        self.assertEqual(len(track['points']),2)

    def test_reference_margin_reserves_foreign_through_pad_and_keepout(self):
        self.pads.append(pad('G','GND',100,260,12))
        for use_pad in (False,True):
            with self.subTest(use_pad=use_pad):
                if use_pad:self.pads.append(pad('B','',200,185,12))
                track,=self.solve(protect_return=['A'],direct_first=True,return_margin=12,
                                  keepouts=[] if use_pad else [[190,175,210,195]])['routes']
                self.assertGreaterEqual(LineString(track['points']).distance(box(190,175,210,195)),22.5-1e-6)

    def test_protected_trace_on_disconnected_reference_island(self):
        self.pads.append(pad('G','GND',100,260,12))
        with self.assertRaisesRegex(ValueError,'island'):
            self.solve(protect_return=['A'],keepouts=[[0,205,400,215]])

    def test_no_writes_and_off_grid_pin(self):
        before = deepcopy((self.plan,self.layout,self.config))
        result = self.solve()
        self.assertEqual(result, self.solve())
        self.assertEqual((self.plan,self.layout,self.config),before)
        self.assertEqual(result['vias'],[])
        track, = result['routes']
        self.assertEqual(track['layer'],1)
        self.assertEqual(sorted(track['points']),[[40,160],[360,160]])

    def test_unconnected_pad_and_keepout_are_obstacles(self):
        self.pads.append(pad('NC','',130,160,w=40,h=40))
        keepout=[235,135,265,185]
        result = self.solve(keepouts=[keepout],allow_bottom=False)
        for track in result['routes']:
            points = track['points']
            for a,b in zip(points,points[1:]):
                dx,dy = abs(b[0]-a[0]),abs(b[1]-a[1])
                self.assertTrue(dx==0 or dy==0 or dx==dy)
            for obstacle in (box(110,140,150,180),box(*keepout)):
                self.assertGreaterEqual(LineString(points).distance(obstacle),10.5)

    def test_multidrop_width_and_terminal_coverage(self):
        self.pads.extend((pad('C','A',250,40),pad('U2','A',200,275)))
        result = self.solve(widths={'A':12},allow_bottom=False,optimize=True)
        segments = []
        for t in result['routes']:
            self.assertEqual(t['width'],12)
            segments.append(LineString(t['points']))
        for p in self.pads:
            self.assertLess(min(Point(p['x'],p['y']).distance(t) for t in segments),3)
        for s in segments:
            self.assertTrue(any(t!=s and s.intersects(t) for t in segments))

    def test_bottom_bridge_and_rejection_if_forbidden(self):
        # A full-height exposed top pad divides the usable top layer.
        self.pads.append(pad('B','BLOCK',200,160,1,30,295))
        result = self.solve()
        self.assertEqual(len(result['vias']),1)
        self.assertEqual({t['layer'] for t in result['routes']},{1,2})
        v,=result['vias']
        self.assertEqual(v['net'],'A')
        self.assertTrue(all([v['x'],v['y']] in t['points'] for t in result['routes']))
        with self.assertRaisesRegex(ValueError,'Unreachable'):
            self.solve(top_only=['A'])

    def test_ground_via_clearance_and_pour_required(self):
        self.pads.extend([pad('C','GND',220,90),pad('P','GND',60,275,12)])
        result = self.solve(widths={'GND':10})
        via, = [v for v in result['vias'] if v['net']=='GND']
        self.assertGreaterEqual(Point(via['x'],via['y']).distance(box(210,80,230,100)),
                                via['diameter']/2+self.config['clearance'])
        self.assertTrue(any([via['x'],via['y']] in t['points'] for t in result['routes']))
        self.pcb['pours']=[]
        with self.assertRaisesRegex(ValueError,'ground pour'):
            self.solve()

    def test_plane_fragmentation_stops_completion(self):
        self.pads[:]=[pad('P','GND',80,90,12),pad('Q','GND',310,225,12)]
        with self.assertRaisesRegex(ValueError,'fragmented'):
            self.solve(keepouts=[[185,0,215,320]])

    def test_edge_setback_cannot_be_used_as_a_ground_bridge(self):
        self.pads[:]=[pad('P','GND',80,90,12),pad('Q','GND',310,225,12)]
        # An oversized pour is common. A 15 mil passage minus the 6.5 mil
        # keepout clearance lies entirely in the 12 mil board-edge setback.
        self.pcb['pours'][0]['polygon']=outline(-50,-50,450,370)
        for layers,reference in ((2,2),(4,15)):
            with self.subTest(layers=layers):
                self.pcb['layers']=self.layout['layers']=layers
                self.pcb['pours'][0]['layer']=reference
                with self.assertRaisesRegex(ValueError,'fragmented'):
                    self.solve(keepouts=[[185,15,215,305]])
                # A wider passage does contain permitted copper.
                self.assertEqual(self.solve(keepouts=[[185,35,215,285]])['vias'],[])

    def test_return_island_after_edge_setback(self):
        self.pcb['pours'][0]['polygon']=outline(0,0,400,320)
        self.pads.append(pad('G','GND',80,260,12))
        original=deepcopy(self.pcb['pours'])
        with self.assertRaisesRegex(ValueError,'island'):
            self.solve(protect_return=['A'],keepouts=[[15,205,385,215]])
        self.assertTrue(self.solve(protect_return=['A'],keepouts=[[35,205,365,215]])['routes'])
        self.assertEqual(self.pcb['pours'],original)

    def test_return_margin_measured_from_legal_copper_edge(self):
        self.pcb['pours'][0]['polygon']=outline(-50,-50,450,370)
        for p in self.pads:p['y']=26.25
        self.pads.append(pad('G','GND',80,260,12))
        for direct in (False,True):
            track,=self.solve(protect_return=['A'],return_margin=11,direct_first=direct)['routes']
            self.assertGreaterEqual(min(y for x,y in track['points']),12+11+track['width']/2)

    def test_tangent_pour_is_not_a_reference_region(self):
        self.pcb['pours'][0]['polygon']=outline(20,40,385,308)
        self.pcb['pours'].append(dict(layer=2,net='GND',polygon=outline(100,0,300,12)))
        self.pads.append(pad('G','GND',80,260,12))
        self.assertTrue(self.solve(protect_return=['A'])['routes'])
        self.pcb['pours'].pop(0)
        with self.assertRaisesRegex(ValueError,'board-edge setback'):
            self.solve(protect_return=['A'])

    def test_missing_dimensions_and_rotated_library_size(self):
        self.pads[0].pop('w')
        self.layout['placements']={'U':[40,160,90]}
        with self.assertRaisesRegex(ValueError,'Missing rotated pad size'):
            self.solve()
        self.pads.append(pad('B','',70,200,1,10,10))
        self.assertTrue(self.solve(footprints={'U':{'pads':{'1':[0,0,14,52]}}})['routes'])

    def test_preview_requires_explicit_layer_and_accepts_through_pad(self):
        self.layout.pop('layers')
        self.layout['predicted']=True
        for p in self.pads:
            p.pop('layer')
        with self.assertRaisesRegex(ValueError,'pad layer'):
            self.solve()
        self.assertTrue(self.solve(pad_layers={'U':1,'J.1':12})['routes'])

    def test_source_net_and_layer_mismatch(self):
        self.plan['rules']={'groups':{'A':{'required':['U.1','J.1']}}}
        self.pads[0]['net']='B'
        with self.assertRaisesRegex(ValueError,'Unexpected pad'):
            self.solve()
        self.layout['layers']=4
        with self.assertRaisesRegex(ValueError,'stack'):
            self.solve()

    def test_invalid_dimensions_and_existing_routes(self):
        for extra in (dict(width=0),dict(hole=30),dict(edge=float('nan')),dict(grid=-5)):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.solve(**extra)
        self.pcb['routes']=[{}]
        with self.assertRaisesRegex(ValueError,'fresh placement'):
            self.solve()

    def test_guard_rejects_bottom_crossing_under_top_signal(self):
        self.pads[:] = [pad('L','CLK',25,160),pad('R','CLK',375,160),
                       pad('T','B',200,65,2),pad('B','B',200,260,2),
                       pad('P','GND',65,65,12),pad('Q','GND',330,65,12)]
        self.assertEqual(len(self.solve()['routes']),2)
        with self.assertRaisesRegex(ValueError,'Unreachable'):
            self.solve(protect_return=['CLK'])

    def test_raster_only_detour_is_relaxed_after_exact_check(self):
        self.pads.append(pad('B','NC',200,139.5,w=30,h=20))
        # Center line y=160, pad edge y=149.5, half width 4, gap exactly 6.5.
        initial,=self.solve()['routes']
        self.assertGreater(len(initial['points']),2)
        revised,=self.solve(direct_first=True)['routes']
        self.assertEqual(sorted(revised['points']),[[40,160],[360,160]])
        self.pads[-1]['y']+=0.25
        unsafe,=self.solve(direct_first=True)['routes']
        self.assertGreater(len(unsafe['points']),2)

    def test_seed_pair_routes_the_named_branch_first(self):
        self.pads.append(pad('C','A',92,210))
        chosen=self.solve(seed_pairs={'A':['U.1','J.1']},direct_first=True)['routes'][0]
        self.assertEqual(sorted(chosen['points']),[[40,160],[360,160]])
        with self.assertRaisesRegex(ValueError,'seed pair'):
            self.solve(seed_pairs={'A':['U.1','C.2']})
        with self.assertRaisesRegex(ValueError,'seed pair'):
            self.solve(seed_pairs={'A':['U.1','U.1']})

    def test_header_fanout_order_uses_measured_span(self):
        self.pads[0].update(w=48,h=12)
        self.pads.extend([pad('V','B',160,70,w=48,h=12),pad('X','B',240,70,12)])
        by_distance = self.solve(fanout_order='long_first')
        self.assertEqual(by_distance['routes'][0]['net'],'A')
        by_priority = self.solve(fanout_order='long_first',priority=['B'])
        self.assertEqual(by_priority['routes'][0]['net'],'B')
        with self.assertRaisesRegex(ValueError,'fanout_order'):
            self.solve(fanout_order='unknown')

    def test_reserved_inward_escape_deflects_early_net(self):
        self.pads[:]=[pad('L','P',180,30),pad('R','P',180,290)]
        for i,(x,y) in enumerate([(110,110),(110,190),(290,110),(290,190)]):
            self.pads.append(pad('IC',str(i),x,y,1,60,12,str(i)))
        original,=self.solve()['routes']
        self.assertEqual(len(original['points']),2)
        revised,=self.solve(fanout_reserve={'P':40},direct_first=True,allow_bottom=False)['routes']
        self.assertGreater(len(revised['points']),2)
        self.assertGreater(LineString(revised['points']).distance(box(140,104,180,116)),10)

    def test_grid_fallback_preserves_strict_pad_landing(self):
        self.pads[0].update(x=42.5,y=157.5,w=9,h=9)
        with self.assertRaisesRegex(ValueError,'No free grid terminal'):
            self.solve(grid=5)
        branch,=self.solve(grid=5,retry_grids=[2.5])['routes']
        self.assertIn([42.5,157.5],branch['points'])

    def test_pad_edge_and_foreign_copper_clearance(self):
        self.pads[0]['x']=12
        with self.assertRaisesRegex(ValueError,'edge setback'):
            self.solve()
        self.pads[0]['x']=40
        self.pads.append(pad('X','B',62,160))
        with self.assertRaisesRegex(ValueError,'Pad envelope clearance'):
            self.solve()

    def test_four_layers_can_use_inner_ground(self):
        self.pcb['layers']=self.layout['layers']=4
        self.pcb['pours'][0]['layer']=15
        self.pads.extend((pad('P','GND',80,90,12),pad('Q','GND',310,225)))
        via,=self.solve()['vias']
        self.assertEqual(via['net'],'GND')


if __name__ == '__main__':
    unittest.main(verbosity=2)

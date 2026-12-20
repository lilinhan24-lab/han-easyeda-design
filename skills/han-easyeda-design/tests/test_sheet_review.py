"""The single-sheet visual review never edits wires or infers pin geometry."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from sheet_review import read_json,review,blocked


def wire(net,*points):
    return {'net':net,'points':list(points)}


class SheetGeometry(unittest.TestCase):
    def test_single_wire_can_touch_foreign_and_nc_pins_without_crossing_a_wire(self):
        plan=dict(wires=[wire('VIN',[0,0],[20,0])],rules=dict(
            groups={'GND':{'required':['U1.1']},'VIN':{'required':['U1.3']}},no_connect=['U1.2']))
        r=review(plan,dict(pins={'U1.1':[10,0],'U1.2':[20,0],'U1.3':[0,0]}))
        self.assertEqual(r['summary']['counts'],{'foreign_pin':1,'nc_pin':1})
        self.assertTrue(blocked(r['summary']))
        r=review(plan,dict(pins={'U1.1':[10,1],'U1.2':[20,-1],'U1.3':[0,0]}))
        self.assertFalse(blocked(r['summary']))

    def test_crossing_and_different_net_t(self):
        main=wire('A',[0,0],[20,0])
        for extra,kind in [
                (wire('B',[10,5],[10,-5]),'foreign_crossing'),
                (wire('B',[10,5],[10,0]),'foreign_junction'),
                (wire('B',[20,0],[30,0]),'foreign_junction'),
                (wire('A',[10,5],[10,-5]),'same_net_crossing')]:
            for wires in [[main,extra],[extra,main]]:
                result=review(dict(wires=wires))
                self.assertEqual(result['summary']['counts'],{kind:1})
                self.assertEqual(result['findings'][0]['point'],[20,0] if extra['points'][0]==[20,0] else [10,0])

    def test_collinear_overlap_and_backtrack(self):
        for net,kind in [('A','repeated_trace'),('B','foreign_overlap')]:
            r=review(dict(wires=[wire('A',[1,5],[1,-3]),wire(net,[1,9],[1,3])]))
            self.assertEqual(r['summary']['counts'],{kind:1})
            self.assertEqual(r['findings'][0]['span'],[[1,3],[1,5]])
        r=review(dict(wires=[wire('A',[0,0],[5,0],[2,0])]))
        self.assertEqual(r['summary']['counts'],{'backtrack':1})
        self.assertEqual(r['findings'][0]['span'],[[2,0],[5,0]])

    def test_preserve_pins_and_branches(self):
        straight=wire('A',[10,0],[5,0],[0,0])
        r=review(dict(wires=[straight]))
        self.assertEqual(r['summary']['counts'],{'collinear_vertex':1})
        self.assertEqual(r['findings'][0]['point'],[5,0])
        r=review(dict(wires=[straight]),{'pins':{'U1.1':[5,0]}})
        self.assertFalse(r['findings'])
        branch=wire('A',[5,0],[5,10])
        branch['branch']=True
        r=review(dict(wires=[straight,branch]))
        self.assertFalse(r['findings'])
        branch['net']='B'
        r=review(dict(wires=[straight,branch]))
        self.assertEqual(r['summary']['counts'],{'foreign_junction':1})

    def test_missing_endpoint_never_bridges_a_gap(self):
        p=dict(wires=[wire('A',[0,0],'U1.1',[20,0]),wire('B',[10,-2],[10,10])])
        r=review(p)
        self.assertEqual(r['summary']['checked_segments'],1)
        self.assertEqual(r['summary']['unresolved_segments'],2)
        self.assertEqual(r['missing_pins'],['U1.1'])
        self.assertIn('unresolved_pin_coordinates',r['unchecked'])
        self.assertFalse(r['findings'])
        actual=review(p,dict(pins={'U1.1':[10,0]}))
        self.assertEqual(actual['summary']['counts'],{'foreign_junction':1})

    def test_only_explicit_interior_body_overlap(self):
        p=dict(parts=[dict(ref='U1'),dict(ref='U2')],wires=[
            wire('A','U1.1',[10,0]),wire('B',[0,-2],[10,-2]),
            wire('C',[0,2],[3,2]),wire('D',[5,6],[5,3])])
        q=dict(pins={'U1.1':[0,0]},refs=['U1','U2'])
        r=review(p,q)
        self.assertIn('missing_symbol_body_boxes',r['unchecked'])
        self.assertFalse(r['findings'])
        q['body_boxes']={'U1':[-1,-1,1,1],'U2':[3,-2,6,3]}
        r=review(p,q)
        rows=[f for f in r['findings'] if f['kind']=='through_body']
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['ref'],rows[0]['span']),('U2',[[3,0],[6,0]]))
        self.assertNotIn('missing_symbol_body_boxes',r['unchecked'])

    def test_clip_and_degenerate_segments(self):
        p=dict(view=[-10,10,-20,20],wires=[
            wire('A',[10,20],[11,20]),wire('B',[0,0],[1,1]),wire('C',[4,4],[4,4])])
        r=review(p)
        self.assertEqual(r['summary']['counts'],{'outside_view':1,'diagonal':1,'zero_length':1})
        self.assertEqual(r['summary']['invalid_segments'],2)
        self.assertIn('invalid_segment_intersections',r['unchecked'])

    def test_bad_evidence(self):
        p=dict(parts=[dict(ref='R1')],wires=[wire('A','R1.1',[0,5])])
        for bad in [dict(refs=['R2']),dict(refs=['R1','R1']),dict(pins={'R1.1':[1,None]}),
                    dict(body_boxes={'R1':[1,5,1,6]}),dict(body_boxes={'R4':[0,0,1,1]})]:
            with self.assertRaises(ValueError):
                review(p,bad)

    def test_stm32_branch_vertices_and_missing_geometry(self):
        plan=read_json(ROOT/'assets/stm32-intent.json')[0]
        original=deepcopy(plan)
        r=review(plan)
        self.assertEqual((r['summary']['wires'],r['summary']['segments']),(58,75))
        self.assertEqual(r['summary']['unresolved_segments'],63)
        self.assertFalse(r['findings'])
        self.assertEqual(plan,original)
        json.dumps(r,allow_nan=False)


if __name__=='__main__':
    unittest.main()

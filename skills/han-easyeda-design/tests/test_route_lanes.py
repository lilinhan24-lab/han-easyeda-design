from pathlib import Path
from copy import deepcopy
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from route_lanes import bundle,trim_corners

class LaneTests(unittest.TestCase):
    def setUp(self):
        self.traces=[["A",1,8,[[15,20],[60,20],[90,50],[90,100]]]]
        self.b=dict(R=self.traces,V=[],pads=[])
        self.cfg=dict(gap=8,editable=["A"],setback=10,outline=[[0,0],[120,0],[120,120],[0,120]])

    def test_left_and_right(self):
        r=bundle([[0,0],[100,0],[100,100],[200,100]],
                 [["a",10,-10,10],["b",10,10,10]],layer=1,gap=10,min_run=10)
        self.assertEqual(r[0][-1],[[0,-10],[100,-10],[110,0],[110,80],[120,90],[200,90]])
        self.assertEqual(r[1][-1][0],[0,10])
        self.assertEqual(r[1][-1][-1],[200,110])

    def test_mirror(self):
        r=bundle([[20,90],[20,20],[-100,20]],[["CLK",12,-3,8]],layer=2,gap=8,min_run=2)
        self.assertEqual(r[0][-1],[[17,90],[17,31],[9,23],[-100,23]])

    def test_invalid_pitches(self):
        for offset in (8,17,40):
            with self.assertRaises(ValueError):
                bundle([[0,0],[50,0],[50,50]],[["a",10,0,10],["b",10,offset,10]],layer=1,gap=8,min_run=5)

    def test_local(self):
        old=deepcopy(self.b)
        t,log=trim_corners(self.b,**self.cfg)
        self.assertEqual(t['R'][1][-1],[[80,20],[90,30]])
        self.assertEqual(len(log),1)
        self.assertEqual(old,self.b)
        self.assertFalse(trim_corners(t,**self.cfg)[1])

    def test_branch_and_anchors(self):
        for field,row in [('pads',['R.1','A',75,35,10,10,1,'RECT']),
                          ('R',['A',1,8,[[60,20],[60,10]]]),
                          ('V',['A',90,50,20,10]),('V',['B',91,15,20,10])]:
            b=deepcopy(self.b);b[field].append(row)
            self.assertEqual(trim_corners(b,**self.cfg)[1],[])

    def test_keepout(self):
        area=dict(id='k',layer=1,margin=1,points=[[78,20],[86,20],[86,24],[78,24]])
        self.assertFalse(trim_corners(self.b,track_keepouts=[area],**self.cfg)[1])
        area['layer']=2
        self.assertTrue(trim_corners(self.b,track_keepouts=[area],**self.cfg)[1])

    def test_outline(self):
        self.cfg["outline"]=[[0,0],[68,0],[68,28],[110,28],[110,120],[0,120]]
        self.assertEqual(trim_corners(self.b,**self.cfg)[1],[])

    def test_unordered_ends(self):
        self.b['R']=[["A",1,8,pts] for pts in [
            [[90,50],[60,20]],[[90,100],[90,50]],[[60,20],[15,20]]]]
        q,_=trim_corners(self.b,**self.cfg)
        self.assertEqual(q['R'][0][-1],[[90,30],[80,20]])


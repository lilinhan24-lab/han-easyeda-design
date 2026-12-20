"""局部回归。仅执行本目录的几何函数，不连接编辑器。"""
import math,unittest
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import copper_audit as ca
from copper_audit import Point,sh,MIL
from shapely.geometry import box
import check_build as cb

class TrackAudit(unittest.TestCase):
    def setUp(self):
        self.line=(25000,(0,0),(100000,0))

    def test_counts_can_differ_geometry_exact(self):
        actual=[(25000,(0,0),(34000,0)),(25000,(34000,0),(100000,0))]
        want=[self.line]
        ev=lambda rows:cb.segment_events(('',1,w,a,b) for w,a,b in rows)
        self.assertEqual(ev(actual),ev(want))
        self.assertEqual(ca.compare_track_metal(actual,want,True,lambda:None)['classification'],'exact_events')

    def test_unduplicated_same_metal(self):
        self.assertEqual(ca.compare_track_metal([self.line]*2,[self.line],False,lambda:box(2,2,3,3))['classification'],'event_only')

    def test_missing_line_changes_exposed_metal(self):
        for mask,kind in ((box(-2,-2,3,3),'masked_by_other_artwork'),(box(0,-1,.1,1),'uncovered_metal_change')):
            audit=ca.compare_track_metal([self.line],[],False,lambda:mask)
            self.assertEqual(audit['classification'],kind)
            self.assertGreater(audit['cam_only_mm2'],.25)
            self.assertEqual(audit['epru_only_mm2'],0)

    def test_same_path_different_width(self):
        x=ca.compare_track_metal([self.line],[(20000,*self.line[1:])],False,lambda:box(2,2,3,3))
        self.assertEqual(x['classification'],'uncovered_metal_change')
        self.assertAlmostEqual(x['cam_only_uncovered']['area_mm2'],.05+math.pi*(.125**2-.1**2),places=5)

    def test_covered_by_other_width(self):
        y=ca.compare_track_metal([self.line],[(20000,*self.line[1:]),self.line],False,lambda:box(2,2,3,3))
        self.assertEqual(y['classification'],'masked_by_other_widths')

class GroundAudit(unittest.TestCase):
    def test_missing_input(self):
        plane={1:box(0,0,1,1),2:box(0,0,1,1)}
        with self.assertRaises(ValueError):ca.islands(plane,plane,[],[],[])
        with self.assertRaises(ValueError):ca.islands({1:plane[1]},plane,[],[],[])
        p=dict(id='P',net='GND',layer=1,pos=(.5,.5))
        with self.assertRaises(ValueError):ca.islands(plane,plane,[p,p],[],[])
    def test_detached_and_small(self):
        via=dict(id='via/1',pos=(0,0),layer=12,net='GND',hole=dict(width=.3/MIL,height=.3/MIL))
        smd=dict(id='R1.1',pos=(5,5),layer=1,net='GND')
        ground={1:box(-1,-1,1,1)|box(4,4,6,6),2:box(-2,-2,2,2)}
        planes={1:box(-.5,-.5,-.3,-.3)|box(4,4,6,6),2:box(-2,-2,2,2)}
        drill=dict(pos=(0,0),d=.3,len=.3,shape=Point(0,0).buffer(.15))
        r=ca.islands(ground,planes,[via,smd],[drill],[])
        self.assertEqual(r['checks'],[])
        self.assertEqual(r['clusters'],2)
        self.assertEqual(r['off_main_clusters_with_component_pads'],1)
        self.assertEqual(r['layers']['GTL']['components_with_small_pour_on_main'],1)
        self.assertEqual(r['layers']['GTL']['off_main_pour_mm2'],4)
        self.assertEqual(r['items'][1]['pads'],['R1.1'])
        self.assertTrue(ca.islands(ground,planes,[via,smd],[],[])['checks'])

if __name__=='__main__':unittest.main()

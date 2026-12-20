"""Regression of local G36 screening. Synthetic 2-layer data in memory only."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from design_plan import reference_policy
from gerber_regions import read_regions, screen
from plan_board import apply_policy


def cam(coords):
    commands = ['%FSLAX45Y45*%','%MOMM*%','G04 Copper Start*','G36*']
    for path in coords:
        for i,(x,y) in enumerate(path):
            commands.append(f'G01X{x*2540}Y{y*2540}D0{1 if i else 2}*')
    return '\n'.join([*commands,'G37*','G04 Copper End*','M02*']).encode()


def square(x,y,a,b):
    return [(x,y),(a,y),(a,b),(x,b),(x,y)]


def cut(left=80,right=100):
    hole = square(left,40,right,60)
    # Retrace the cut-in so that the enclosed area is a hole.
    return [(0,0),(120,0),(120,100),(0,100),(0,40),*hole,(0,40),(0,0)]


class CopperScreen(unittest.TestCase):
    def setUp(self):
        ring = square(0,0,120,100)
        self.settings = dict(protect_return=['CLK'],ground='AG',terminal_relief_mil=5)
        self.layout = dict(layers=2,outline=ring,
                           pours=[dict(layer=i,net='AG',polygon=ring) for i in (1,2)],
                           vias=[dict(x=20,y=25,net='AG')])
        apply_policy(self.layout,dict(routing=self.settings))
        self.files={'T.GTL':cam([ring]),'B.GBL':cam([cut()])}
        self.draw = dict(routes=[dict(net='CLK',layer=1,width=6,points=[[10,50],[90,50]])],
                         pads=[dict(ref='J1',number='1',id='a',layer=12,net='CLK',x=90,y=50)])

    def run_check(self, sizes=None):
        different,review=[],[]
        s=screen(self.files,self.layout,self.draw,{1:1,2:1},{'a':(12,12)} if sizes is None else sizes,
                 different,review)
        return s,different,review

    def test_terminal_hole_reported_separately(self):
        s,d,r=self.run_check()
        self.assertFalse(d or r, (d,r))
        self.assertEqual(s['reference_check'],'screened')
        row,=s['protected_paths']
        self.assertGreater(row['raw_gap_mm2'],0)
        self.assertEqual(row['terminal_cutouts'],['J1.1'])
        self.assertEqual(row['residual_mm2'],0)
        self.assertEqual(s['layers']['GBL']['via_centers_inside'],1)

    def test_foreign_or_interior_pad_does_not_excuse_gap(self):
        for option in ('foreign','midpoint','merged','unverified','via'):
            with self.subTest(option=option):
                self.setUp()
                if option=='foreign':
                    self.draw['pads'][0]['net']='ADJACENT'
                if option=='midpoint':
                    self.draw['routes'][0]['points'][-1]=[115,50]
                if option=='merged':
                    self.files['B.GBL']=cam([cut(10,100)])
                if option=='via':
                    self.layout['vias'].append(dict(net='DATA',x=85,y=50))
                s,d,r=self.run_check({} if option=='unverified' else None)
                self.assertEqual(s['reference_check'],'review')
                self.assertGreater(s['protected_paths'][0]['residual_mm2'],0)
                self.assertTrue(r)

    def test_foreign_gap_has_a_location_even_with_valid_terminal(self):
        self.draw['pads'][0].update(net='OTHER')
        s,_,_=self.run_check()
        gap,=s['protected_paths'][0]['gaps']
        self.assertAlmostEqual(gap['bounds_mm'][0],80*.0254)
        self.assertGreater(gap['area_mm2'],0)
        self.assertEqual(gap['nearest_pth']['net'],'OTHER')

    def test_missing_guarded_route_or_anchor(self):
        for change in ('no_route','via','no_anchor','mixed','bottom'):
            with self.subTest(change=change):
                self.setUp()
                if change=='no_route':self.draw['routes']=[]
                if change=='via':self.layout['vias'].append(dict(x=15,y=35,net='CLK'))
                if change=='no_anchor':self.layout['vias']=[]
                if change=='mixed':self.layout['pours'].append(dict(net='P',layer=2,polygon=square(5,5,10,10)))
                if change=='bottom':self.draw['routes'][0]['layer']=2
                s,d,r=self.run_check()
                self.assertTrue(r or d)
                self.assertNotEqual(s['reference_check'],'screened')

    def test_same_net_anchor_on_different_island(self):
        self.files['B.GBL']=cam([square(0,0,120,30),square(0,40,120,100)])
        s,d,r=self.run_check()
        self.assertTrue(any('anchored' in item for item in r))
        self.assertEqual(s['reference_check'],'review')

    def test_width_and_requested_margin_are_checked(self):
        self.draw['routes'][0]['points']=[[10,38],[110,38]]
        self.assertEqual(self.run_check()[0]['reference_check'],'review')
        self.draw['routes'][0]['points']=[[10,36],[110,36]]
        self.assertEqual(self.run_check()[0]['reference_check'],'screened')
        self.layout['reference_check']['return_margin']=2
        self.assertEqual(self.run_check()[0]['reference_check'],'review')

    def test_profile_and_invalid_contours(self):
        valid=read_regions(cam([square(0,0,100,50),square(0,60,100,80)]))
        self.assertEqual(len(valid),2)
        for pts in ([(0,0),(100,100),(100,0),(0,100),(0,0)],[(0,0),(100,0),(0,100)]):
            with self.assertRaises(ValueError):
                read_regions(cam([pts]))
        for bad in (b'%LPC*%',b'%MOIN*%',b'%SRX2Y1I20J0*%',b'%LMX*%'):
            with self.assertRaises(ValueError):
                read_regions(bad+b'\n'+self.files['T.GTL'])

    def test_no_silent_loss_of_projection_policy(self):
        before=deepcopy(self.layout)
        for changed in (dict(protect_return=[]),dict(ground='GND'),dict(terminal_relief_mil=30)):
            with self.assertRaises(ValueError):
                apply_policy(self.layout,dict(routing={**self.settings,**changed}))
        self.assertEqual(self.layout,before)
        for item in ('CLK',['CLK','CLK'],['AG'],[None]):
            with self.assertRaises(ValueError):
                reference_policy(dict(self.settings,protect_return=item))
        with self.assertRaises(ValueError):
            reference_policy(dict(self.settings,return_margin=-1))

    def test_four_layer_reference_requires_stack_review(self):
        self.layout['layers']=4
        s,d,r=self.run_check()
        self.assertTrue(r)
        self.assertEqual(s['reference_check'],'manual')


if __name__=='__main__':
    unittest.main()

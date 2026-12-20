"""Silk and opening geometry, intentionally independent of the EDA rule checker."""
import io
from pathlib import Path
import sys
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from check_silk import screen_layers, check_package
from silk_artwork import artwork, ROUND_RECT


def layer(name, body):
    return (f'G04 Layer: {name}Layer*\n%FSLAX45Y45*%\n%MOMM*%\nG75*\n'
            '%ADD10C,1*%\nG54D10*\n'+body+'\nM02*\n').encode()


def flash(x):
    return f'G01X{x}Y0D03*'


def package(files):
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        for name,raw in files.items():
            z.writestr(name,raw)
    return data.getvalue()


class Silk(unittest.TestCase):
    def setUp(self):
        self.files={'a.GTO':layer('TopSilkscreen',flash(200000)),
                    'a.GTS':layer('TopSolderMask',flash(0)),
                    'b.gbo':layer('BottomSilk',''),
                    'b.gbs':layer('BottomSolderMask',flash(0))}

    def test_original_and_independent_candidate(self):
        self.assertEqual(screen_layers(self.files)['status'],'clear')
        good=self.files['a.GTO']
        self.files['a.GTO']=layer('TopSilkscreen',flash(0))
        report=check_package(package(self.files),.1,candidate=('trial.gto',good))
        row=report['sides']['top']
        self.assertEqual(report['status'],'review')
        self.assertEqual(row['intersection_count'],1)
        self.assertAlmostEqual(row['overlap_mm2'],.7854,places=3)
        self.assertEqual(report['sides']['bottom']['status'],'no_ink')
        self.assertNotEqual(row['silk_sha256'],report['separate_candidate']['silk_sha256'])
        self.assertEqual(row['mask_sha256'],report['separate_candidate']['mask_sha256'])
        self.assertEqual(report['separate_candidate']['status'],'clear')

    def test_no_false_pass_from_empty_files(self):
        self.files['a.GTO']=layer('TopSilkscreen','')
        self.assertEqual(screen_layers(self.files)['status'],'review')
        self.files['b.gbo']=layer('BottomSilk',flash(0))
        self.assertEqual(screen_layers(self.files)['sides']['bottom']['status'],'overlap')
        self.files['b.gbs']=layer('BottomSolderMask','')
        self.assertEqual(screen_layers(self.files)['sides']['bottom']['status'],'empty_mask')

    def test_clear_polarity_and_redraw(self):
        body=flash(0)+'\n%LPC*%\n'+flash(0)+'\n%LPD*%\n'
        self.files['a.GTO']=layer('TopSilk',body+flash(200000))
        self.assertEqual(screen_layers(self.files)['status'],'clear')
        self.files['a.GTO']=layer('TopSilk',body+flash(0))
        self.assertEqual(screen_layers(self.files)['sides']['top']['status'],'overlap')

    def test_limit_and_invalid_gap(self):
        for gap,state in [(1.1,'below_clearance'),(1,'near_limit'),(.9,'clear')]:
            self.assertEqual(screen_layers(self.files,gap)['sides']['top']['status'],state)
        for gap in [-.1,True,float('nan'),float('inf')]:
            with self.assertRaises(ValueError):
                screen_layers(self.files,gap)

    def test_incomplete_or_wrong_side(self):
        top=self.files['a.GTO']
        for bad in [b'',top[:-6],top.replace(b'G75',b'G74'),top.replace(b'Top',b'Bottom'),
                    layer('TopSilk','G36*\nG01X0Y0D02*\nG01X0Y100D01*\nG37*')]:
            self.files['a.GTO']=bad
            self.assertEqual(screen_layers(self.files)['sides']['top']['status'],'unsupported')
        del self.files['a.GTO']
        self.assertEqual(screen_layers(self.files)['sides']['top']['status'],'missing_or_ambiguous')
        self.files.update({'a.GTO':top,'more/a.gto':top})
        self.assertEqual(screen_layers(self.files)['status'],'review')
        with self.assertRaises(ValueError):
            check_package(package(self.files),candidate=('x.GTO',top))

    def test_full_circle_and_rectangles(self):
        ring='G01X100000Y0D02*\nG03X100000Y0I-100000J0D01*'
        area,_=artwork(layer('TopSilk',ring),'GTO')
        self.assertAlmostEqual(area.area,6.283,delta=.004)
        self.assertEqual(len(area.interiors),1)
        for ap,expected in [('R,1X2',2),('O,1X2',1.7854),('RoundRect,1X1X1X-1X1',8.7854)]:
            body=f'{ROUND_RECT}\n%ADD11{ap}*%\nD11*\n'+flash(0)
            area,_=artwork(layer('TopSilk',body),'GTO')
            self.assertAlmostEqual(area.area,expected,delta=.001)


if __name__=='__main__':
    unittest.main()

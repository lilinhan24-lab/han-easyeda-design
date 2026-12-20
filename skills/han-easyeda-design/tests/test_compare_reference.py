"""Read-only comparison of CAM and check_reference evidence."""
import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from check_reference import check
from compare_reference import compare, main


def cam():
    route = dict(ref='GBL', length_mm=5, projection_mm2=1.2,
                 gnd_predrill=dict(gap_mm2=.2, centre_gap_mm=1),
                 g36=dict(gap_mm2=.4, centre_gap_mm=2))
    return dict(unit='mm', pcb='p', scope=['full width'], differences=[],
                active_pours=[dict(layer=i, net='GND') for i in (1, 2)],
                projection=dict(SPI=dict(paths=dict(GTL=route))))


def segment():
    return check(dict(unit='mm', filled=True, layers=['L1', 'L2'],
                      copper=[dict(layer='L2', net='GND', holes=[],
                                   polygon=[[0, 0], [9, 0], [9, 4], [0, 4]])],
                      paths=[dict(id='SPI', segments=[dict(layer='L1', ref_layer='L2',
                                                          ref_net='GND', points=[[1, 2], [8, 2]],
                                                          width=.2)])]))


class Compare(unittest.TestCase):
    def test_area_and_centre_can_disagree(self):
        after = cam()
        p = after['projection']['SPI']['paths']['GTL']
        p['gnd_predrill'].update(gap_mm2=.3, centre_gap_mm=.9)
        p['g36'].update(gap_mm2=.5, centre_gap_mm=2.2)
        result = compare(cam(), after)
        self.assertEqual(result['summary'], {'mixed': 1})
        self.assertAlmostEqual(result['rows'][0]['delta']['gap_mm2'], .1)
        self.assertEqual(result['after_gap_count'], 1)
        self.assertTrue(result['review_required'])
        self.assertEqual(compare(cam(), after, 'g36')['summary'], {'worsened': 1})

    def test_shorter_still_fully_exposed(self):
        after = cam()
        p = after['projection']['SPI']['paths']['GTL']
        p.update(length_mm=.5, gnd_predrill=dict(gap_mm2=.1, centre_gap_mm=.5))
        result = compare(cam(), after)
        self.assertEqual(result['summary'], {'improved': 1})
        self.assertEqual(result['rows'][0]['after']['centre_gap_fraction'], 1)
        self.assertTrue(result['review_required'])

    def test_missing_layer_net_and_basis_are_never_zero(self):
        after = cam()
        paths = after['projection']['SPI']['paths']
        paths['GBL'] = dict(paths['GTL'], ref='GTL')
        del paths['GTL']['gnd_predrill']
        result = compare(cam(), after, expect=['CLK'])
        self.assertEqual(result['summary'], {'not_compared': 2})
        self.assertEqual(result['missing'], dict(before=['CLK'], after=['CLK']))
        self.assertEqual({r['reason'] for r in result['rows']}, {'after_only', 'missing_evidence'})
        after['projection']['CLK'] = after['projection'].pop('SPI')
        self.assertEqual(compare(cam(), after)['missing'], dict(before=['CLK'], after=['SPI']))
        after['projection']['CLK']['paths'] = {}
        self.assertEqual(compare(cam(), after)['missing']['after'], ['CLK', 'SPI'])

    def test_invalid_or_incompatible_reports(self):
        for other in (dict(unit='mil'), dict(pcb='q'), dict(scope=['widened']),
                      dict(active_pours=[dict(layer=2, net='REF')]), dict(differences=['bad'])):
            with self.subTest(other=other), self.assertRaises(ValueError):
                compare(cam(), dict(cam(), **other))
        for area in (-1, True, float('nan'), 2):
            d = cam()
            d['projection']['SPI']['paths']['GTL']['gnd_predrill']['gap_mm2'] = area
            with self.assertRaises(ValueError):
                compare(d, cam())
        with self.assertRaises(ValueError):
            compare(cam(), segment())

    def test_check_reference_segments(self):
        a = segment()
        self.assertFalse(compare(a, a)['review_required'])
        b = deepcopy(a)
        b['segments'][0].update(status='projection_gap', gap_area_mm2=.02, centerline_exposed_mm=0)
        self.assertEqual(compare(a, b)['summary'], {'worsened': 1})
        self.assertFalse(compare(b, a)['review_required'])
        for status in ('review_island', 'reference_overlap', 'missing_reference'):
            b = segment()
            b['segments'][0].update(status=status)
            self.assertTrue(compare(a, b)['review_required'])
        self.assertEqual(compare(a, b)['summary'], {'not_compared': 1})
        with self.assertRaises(ValueError):
            compare(a, a, 'g36')

    def test_segment_identity_and_transitions(self):
        a, b = segment(), segment()
        b['segments'][0]['ref_net'] = 'AGND'
        self.assertEqual(compare(a, b)['summary'], {'not_compared': 2})
        b = segment()
        b['segments'].append(dict(b['segments'][0], segment=1))
        self.assertEqual(compare(a, b)['summary'], {'not_compared': 2})
        self.assertTrue(compare(a, dict(a, transitions=[dict(status='review_return')]))['review_required'])
        b['segments'][1]['segment'] = 0
        with self.assertRaises(ValueError):
            compare(a, b)

    def test_cli_duplicate_key(self):
        raw = json.dumps(cam()).replace('"pcb":', '"pcb": "bad", "pcb":')
        with patch.object(Path, 'read_text', return_value=raw), patch.object(sys, 'argv', ['cmp', 'a', 'b']), \
                contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as exc:
            main()
        self.assertEqual(exc.exception.code, 2)
        self.assertIn('duplicate JSON key', err.getvalue())


if __name__ == '__main__':
    unittest.main()

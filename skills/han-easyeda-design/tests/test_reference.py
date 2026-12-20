"""Synthetic copper and trace fixtures in mm."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from check_reference import check, main


def copper(a, b, layer='L2', net='GND'):
    return dict(layer=layer, net=net, polygon=[[a, 0], [b, 0], [b, 4], [a, 4]], holes=[])


class Projection(unittest.TestCase):
    def setUp(self):
        self.s = dict(layer='L1', ref_layer='L2', ref_net='GND', width=.2, points=[[1, 2], [9, 2]])
        self.d = dict(unit='mm', filled=True, layers=['L1', 'L2'], copper=[copper(0, 10)],
                      paths=[dict(id='CLK', segments=[self.s])])

    def status(self):
        return check(self.d)['segments'][0]['status']

    def test_control(self):
        result = check(self.d)
        self.assertFalse(result['review_required'])
        self.assertEqual(self.status(), 'projection_covered')
        self.assertEqual(result['segments'][0]['same_layer_anchor'], 'not_supplied')

    def test_overlap_under_trace(self):
        self.d['copper'].append(copper(2, 7, net='VDD'))
        result = check(self.d)
        self.assertTrue(result['review_required'])
        row = result['segments'][0]
        self.assertEqual(row['status'], 'reference_overlap')
        conflict, = row['overlaps']
        self.assertEqual(conflict['net'], 'VDD')
        self.assertAlmostEqual(conflict['area_mm2'], 1.0)
        self.assertEqual(conflict['bounds_mm'], (2, 1.9, 7, 2.1))

    def test_local_overlap_only(self):
        self.d['layers'] += ['L3', 'L4']
        self.d['copper'] += [copper(2, 7, 'L3', 'VDD'), copper(9.5, 10, net='VDD')]
        self.assertFalse(check(self.d)['review_required'])

    def test_other_net_in_hole_is_gap_only(self):
        self.d['copper'][0]['holes'] = [[[3, 1], [4, 1], [4, 3], [3, 3]]]
        self.d['copper'].append(dict(copper(3, 4, net='VDD'),
                                     polygon=self.d['copper'][0]['holes'][0]))
        row, = check(self.d)['segments']
        self.assertEqual(row['status'], 'projection_gap')
        self.assertNotIn('overlaps', row)

    def test_review_components_without_and_with_anchor(self):
        self.d['copper'].append(copper(11, 12))
        result = check(self.d)
        self.assertTrue(result['review_required'])
        row, = result['segments']
        self.assertEqual(row['status'], 'review_island')
        self.assertEqual(row['same_layer_anchor'], 'not_supplied')
        self.assertEqual(row['component_count'], 2)
        self.d['anchors'] = [dict(layer='L2', net='GND', point=[11.5, 1])]
        result = check(self.d)
        self.assertTrue(result['review_required'])
        self.assertEqual(result['segments'][0]['same_layer_anchor'], 'different_component')
        self.d['anchors'].append(dict(layer='L2', net='GND', point=[1, 1]))
        result = check(self.d)
        self.assertFalse(result['review_required'])
        row, = result['segments']
        self.assertEqual(row['same_layer_anchor'], 'same_component')
        self.assertEqual(row['anchor_indices'], [1])

    def test_joined_polygons_and_invalid_anchors(self):
        self.d['copper'] = [copper(0, 4), copper(4, 10)]
        anchor = dict(layer='L2', net='GND', point=[1, 1])
        self.d['anchors'] = [anchor]
        self.assertFalse(check(self.d)['review_required'])
        self.d['copper'].append(copper(2, 3, net='VDD'))
        for bad in [dict(point=[0, 1]), dict(point=[-1, 1]), dict(point=[2.5, 1]),
                    dict(point=[True, 1]), dict(net='AGND'), dict(layer='L1')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check(dict(self.d, anchors=[dict(anchor, **bad)]))

    def test_slot(self):
        self.d['copper'] = [copper(0, 4), copper(6, 10)]
        self.assertEqual(self.status(), 'projection_gap')

    def test_other_layer(self):
        self.d['copper'][0]['layer'] = 'L1'
        self.assertEqual(self.status(), 'missing_reference')

    def test_other_net(self):
        self.d['copper'][0]['net'] = 'VCC'
        self.assertEqual(self.status(), 'missing_reference')

    def test_l4_split(self):
        self.d['layers'] += ['L3', 'L4']
        self.s.update(layer='L4', ref_layer='L3', ref_net='A')
        self.d['copper'] += [copper(0, 4, 'L3', 'A'), copper(6, 10, 'L3', 'B')]
        self.assertEqual(self.status(), 'projection_gap')
        self.d['copper'] = [copper(0, 10, 'L3', 'A')]
        self.assertEqual(self.status(), 'projection_covered')

    def test_edge_hits_hole(self):
        self.d['copper'][0]['holes'] = [[[3, 2.05], [4, 2.05], [4, 3], [3, 3]]]
        self.assertEqual(self.status(), 'projection_gap')
        self.assertEqual(check(self.d)['segments'][0]['centerline_exposed_mm'], 0)

    def test_transition(self):
        self.d['layers'] += ['L3', 'L4']
        self.d['paths'][0]['segments'].append(dict(self.s, layer='L4', points=[[9, 2], [9, 3]]))
        result = check(self.d)
        self.assertTrue(result['review_required'])
        self.assertEqual(result['transitions'][0]['status'], 'review_return')

    def test_transition_does_not_transfer_anchor_between_layers(self):
        self.d['layers'] += ['L3', 'L4']
        self.d['copper'] += [copper(0, 10, 'L3'), copper(11, 12, 'L3')]
        self.d['anchors'] = [dict(layer='L2', net='GND', point=[1, 1])]
        self.d['paths'][0]['segments'].append(
            dict(self.s, layer='L4', ref_layer='L3', points=[[9, 2], [9, 3]]))
        result = check(self.d)
        first, second = result['segments']
        self.assertEqual(first['same_layer_anchor'], 'same_component')
        self.assertEqual(second['same_layer_anchor'], 'not_supplied')
        self.assertEqual(second['status'], 'review_island')
        self.d['anchors'].append(dict(layer='L3', net='GND', point=[1, 1]))
        result = check(self.d)
        self.assertTrue(result['review_required'])
        self.assertEqual(result['transitions'][0]['at'], [9, 2])
        self.assertEqual([r['status'] for r in result['segments']], ['projection_covered'] * 2)

    def test_cli_duplicate_fields_do_not_hide_holes(self):
        raw = json.dumps(self.d).replace('"holes": []', '"holes": [1], "holes": []')
        with patch.object(Path, 'read_text', return_value=raw), patch.object(sys, 'argv', ['check', 'case.json']), \
                contextlib.redirect_stderr(io.StringIO()) as stderr, contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as failure:
            main()
        self.assertEqual(failure.exception.code, 2)
        self.assertIn('duplicate JSON key', stderr.getvalue())

    def test_incomplete(self):
        for data in [dict(self.d, filled=False), dict(self.d, paths=[]), dict(self.d, copper=[])]:
            with self.assertRaises(ValueError):
                check(data)
        del self.s['ref_net']
        with self.assertRaises(KeyError):
            check(self.d)


if __name__ == '__main__':
    unittest.main()

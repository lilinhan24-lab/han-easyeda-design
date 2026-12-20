"""Positive artwork conversion tests. Optional --fixture is the archived N647 trial."""
import argparse
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from check_build import check_build, segment_events
from check_reference import check
from check_schematic import read_json
from design_plan import reference_policy
from gerber_regions import screen
from reference_input import from_build

FIXTURE = None


def digest(draw):
    return sha256(json.dumps(draw, sort_keys=True, allow_nan=False).encode()).hexdigest()


def archive(files):
    stream = BytesIO()
    with ZipFile(stream, 'w') as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    return stream.getvalue()


def artwork(name, loop, track=False):
    lines = [f'G04 Layer: {name}*', 'G04 Layer Configs: 1,2*', '%FSLAX45Y45*%', '%MOMM*%',
             '%ADD10C,0.1524*%', 'G04 Copper Start*', 'G36*']
    for i, (x, y) in enumerate(loop):
        lines.append(f'G01X{x*2540}Y{y*2540}D0{1 if i else 2}*')
    lines += ['G37*', 'G04 Copper End*']
    if track:
        lines += ['G04 Track Start*', 'G54D10*', 'G01X25400Y127000D02*',
                  'G01X228600Y127000D01*', 'G04 Track End*']
    return '\n'.join([*lines, 'M02*']).encode()


class PositivePair(unittest.TestCase):
    def setUp(self):
        loop = [(0, 0), (120, 0), (120, 100), (0, 100), (0, 0)]
        hole = [(80, 40), (100, 40), (100, 60), (80, 60), (80, 40)]
        cut = [*loop[:-1], (0, 40), *hole, (0, 40), (0, 0)]
        self.files = {'T.GTL': artwork('TopLayer', loop, True), 'B.GBL': artwork('BottomLayer', cut),
                      'EDGE.GKO': b'G01X0Y0D01*\nM02*'}
        self.raw = archive(self.files)
        policy = reference_policy(dict(protect_return=['CLK'], ground='AG', return_margin=1,
                                       terminal_relief_mil=5))
        pours = [dict(net='AG', layer=layer, polygon=loop) for layer in (1, 2)]
        layout = dict(reference_check=policy, layers=2, outline=loop, pours=pours,
                      vias=[dict(net='AG', x=20, y=25)])
        self.draw = dict(layers=2, layerIds=[1, 2], pours=pours,
                         pads=[dict(id='p', ref='J1', number='1', x=90, y=50, layer=12, net='CLK')],
                         routes=[dict(net='CLK', layer=1, width=6, points=[[10, 50], 'J1.1'])])
        saved = lambda pts: [v/10 for p in pts for v in p]
        diffs, review = [], []
        evidence = screen(self.files, layout, self.draw, {1: 1, 2: 1}, {'p': (12, 12)}, diffs, review,
                          saved_tracks=[('CLK', 1, 6, (10, 50), (90, 50))], events=segment_events,
                          saved_rings={1: [saved(loop)], 2: [saved(loop), saved(hole)]})
        self.assertEqual((diffs, review), ([], []))
        self.report = dict(pcb='p', draw_sha256=digest(self.draw), status='match', geometry_status='match',
                           sha256={'gerber.zip': sha256(self.raw).hexdigest()}, layerIds=[1, 2],
                           counts=dict(layers=2), manual_checks=[], differences=diffs, review=review,
                           route_comparison={s: dict(groups=1, event_deltas=[]) for s in ('draw', 'saved')},
                           reference_policy=dict(source='plan', options=policy),
                           gerber=dict(copper=['B.GBL', 'T.GTL'], pour_check=evidence))

    def convert(self, report=None, draw=None, raw=None):
        with patch.object(Path, 'read_bytes', return_value=self.raw if raw is None else raw):
            return from_build('.', report or self.report, draw or self.draw)

    def test_no_terminal_exemptions_margin_or_automatic_anchor(self):
        terminal, = self.report['gerber']['pour_check']['protected_paths']
        self.assertEqual(terminal['terminal_cutouts'], ['J1.1'])
        data = json.loads(json.dumps(self.convert(), allow_nan=False))
        self.assertNotIn('anchors', data)
        self.assertEqual(len(data['copper'][0]['holes']), 1)
        segment, = data['paths'][0]['segments']
        self.assertEqual((segment['ref_layer'], segment['ref_net']), ('GBL', 'AG'))
        self.assertAlmostEqual(segment['width'], .1524)
        self.assertAlmostEqual(segment['points'][-1][0], 2.286)
        info = data['provenance']
        self.assertEqual(info['reference_policy']['options']['return_margin'], 1)
        self.assertFalse(info['return_margin_applied'] or info['terminal_relief_applied'])
        self.assertEqual(check(data)['segments'][0]['status'], 'projection_gap')

    def test_changed_receipt_or_zip(self):
        with self.assertRaisesRegex(ValueError, 'drawing SHA'):
            self.convert(draw=dict(self.draw, pads=[]))
        with self.assertRaisesRegex(ValueError, 'Gerber SHA'):
            self.convert(raw=self.raw + b'other')
        with patch.object(Path, 'read_bytes', side_effect=FileNotFoundError('missing')):
            with self.assertRaises(ValueError):
                from_build('.', self.report, self.draw)

    def test_missing_wrong_or_negative_layer(self):
        for replacement in (None, b'G04 Layer: TopLayer*', b'%LPC*%'):
            files = dict(self.files)
            if replacement is None:
                files.pop('B.GBL')
            else:
                files['B.GBL'] = files['B.GBL'].replace(b'G04 Layer: BottomLayer*', replacement)
            raw = archive(files)
            report = dict(self.report, sha256={'gerber.zip': sha256(raw).hexdigest()})
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                self.convert(report=report, raw=raw)

    def test_all_layer_evidence_and_requested_route_set_required(self):
        for key, value in (('reference_check', 'not_requested'), ('protected_paths', []),
                           ('reference_layer', 'GTL'), ('layers', {})):
            report = deepcopy(self.report)
            report['gerber']['pour_check'][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.convert(report=report)
        for layer, key, value in (('GTL', 'track_match', False), ('GBL', 'planned_nets', ['AG', 'DG']),
                                  ('GTL', 'saved_boundaries', 2), ('GBL', 'saved_regions', 0)):
            report = deepcopy(self.report)
            report['gerber']['pour_check']['layers'][layer][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.convert(report=report)
        for options in (None, dict(protect_return=['CLK', 'OTHER'], ground='AG')):
            report = dict(self.report, reference_policy=dict(source='plan', options=options))
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.convert(report=report)
        for changes in (dict(layer=2), dict(net='OTHER'), dict(width=7),
                        dict(points=[[10, 51], 'J1.1'])):
            draw = dict(self.draw, routes=[dict(self.draw['routes'][0], **changes)])
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.convert(report=dict(self.report, draw_sha256=digest(draw)), draw=draw)


class FourLayerArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if FIXTURE is None:
            raise unittest.SkipTest('provide --fixture for the archived N647 trial')

    def test_top_csi_against_positive_g1(self):
        folder = FIXTURE / 'final-export'
        draw = read_json(folder / 'draw-readback.json')[0]
        ids, layout = [read_json(FIXTURE / name)[0] for name in ('ids.json', 'layout-check.json')]
        nets = ['CSI_CKP', 'CSI_CKN', 'CSI_D0P', 'CSI_D0N', 'CSI_D1P', 'CSI_D1N']
        layout['reference_check'] = dict(protect_return=nets, ground='GND')
        report = check_build(folder, ids, layout, draw)
        data = from_build(folder, report, draw)
        self.assertEqual(data['layers'], ['GTL', 'G1', 'G2', 'GBL'])
        self.assertEqual(data['provenance']['build_status'], 'review')
        self.assertTrue(data['provenance']['manual_checks'])
        self.assertEqual({p['net'] for p in data['paths']}, set(nets))
        area, = data['copper']
        self.assertEqual((area['layer'], area['net'], len(area['holes'])), ('G1', 'GND', 59))
        result = check(json.loads(json.dumps(data, allow_nan=False)))
        self.assertEqual(len(result['segments']), 64)
        self.assertTrue(all(s['status'] == 'projection_covered' and s['same_layer_anchor'] == 'not_supplied'
                            for s in result['segments']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixture', type=Path)
    FIXTURE = parser.parse_args().fixture
    unittest.main(argv=sys.argv[:1], verbosity=2)

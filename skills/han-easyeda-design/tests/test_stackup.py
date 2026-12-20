"""Synthetic, in-memory EasyEDA Pro live and archived stackup snapshots."""
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from check_stackup import check_stackup


def record(kind, body, number=None):
    header = {'type': kind}
    if number is not None:
        header['id'] = json.dumps([kind, number])
    return (json.dumps(header) + '||' + json.dumps(body) + '|\n').encode()


def archive(*sources):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as z:
        for i, doc in enumerate(sources):
            z.writestr(str(i) + '.epru', doc)
    return buffer.getvalue()


def snapshot(uid='target', *, two=False, omit=(), changes=None, planes=()):
    sequence = [(1, 'TOP'), (361, 'SUBSTRATE')]
    if not two:
        sequence += [(15, 'SIGNAL'), (362, 'SUBSTRATE'), (16, 'SIGNAL'), (363, 'SUBSTRATE')]
    sequence += [(2, 'BOTTOM'), (8, 'BOT_PASTE_MASK')]
    raw = record('DOCHEAD', {'docType': 'PCB', 'uuid': uid})
    for z, (key, role) in enumerate(sequence):
        if key in planes:
            role = 'PLANE'
        dielectric = role == 'SUBSTRATE'
        raw += record('LAYER', dict(layerId=key, layerType=role, use=not dielectric), key)
        if key not in omit:
            row = dict(zIndex=z, thickness=3.8 if dielectric else 1.37,
                       material='FR4' if dielectric else None, permittivity=4.1, lossTangent=0.02)
            row.update((changes or {}).get(key, {}))
            raw += record('LAYER_PHYS', row, key)
    return raw + record('LAYER', dict(layerId=18, layerType='SIGNAL', use=False), 18)


class Stackup(unittest.TestCase):
    def setUp(self):
        self.live = snapshot()

    def test_plane_only_checks_physical_records(self):
        for ids in ((15,), (16,), (15, 16)):
            target = snapshot(planes=ids)
            result = check_stackup(target, archive(target), 4)
            self.assertEqual(result['status'], 'pass')
            self.assertEqual(result['target_plane_layers'], list(ids))
            self.assertEqual(result['saved_plane_layers'], list(ids))
            self.assertFalse(result['plane_geometry_checked'])

    def test_plane_changes_cannot_pass_as_signal_or_hide_omissions(self):
        target = snapshot(planes=(15,))
        for saved, omitted in ((self.live, []), (snapshot(omit=(15,)), [15])):
            result = check_stackup(target, archive(saved), 4)
            self.assertEqual(result['status'], 'fail')
            self.assertEqual(result['missing_physical'], omitted)
            self.assertEqual(result['changes'][15]['type'], {'target':'PLANE', 'saved':'SIGNAL'})
        swapped = snapshot(planes=(16,))
        self.assertEqual(set(check_stackup(target, swapped, 4)['changes']), {15,16})
        changed = snapshot(planes=(15,), changes={15: {'thickness': 0.9}})
        self.assertIn('thickness', check_stackup(target, changed, 4)['changes'][15])

    def test_plane_is_internal_and_active_only(self):
        for key in (1, 2, 361):
            with self.assertRaisesRegex(ValueError, 'unexpected target'):
                check_stackup(snapshot(planes=(key,)), self.live, 4)
        # A valid-looking physical sequence cannot turn a non-copper ID into a plane.
        wrong_id = snapshot(planes=(15,)).replace(b'15', b'999')
        with self.assertRaisesRegex(ValueError, 'target copper ID'):
            check_stackup(wrong_id, archive(wrong_id), 4)
        disabled = snapshot(planes=(15,)).replace(b'"PLANE", "use": true', b'"PLANE", "use": false')
        with self.assertRaisesRegex(ValueError, 'disabled physical copper'):
            check_stackup(disabled, self.live, 4)

    def test_scope_uses_matching_pcb_only(self):
        other = snapshot('other', two=True)
        surface = snapshot(changes={8: {'thickness': 0.0}})
        data = archive(other + surface)
        self.assertEqual(check_stackup(self.live, data, 4, 'target')['status'], 'pass')
        self.assertEqual(check_stackup(other, archive(other), 2)['status'], 'pass')
        with self.assertRaises(ValueError):
            check_stackup(self.live, data, 2)

    def test_export_can_keep_layer_names_but_lose_physical_layers(self):
        saved = snapshot(omit=(15, 16, 362, 363), changes={361: {'thickness': 59.449}})
        result = check_stackup(self.live, archive(saved), 4)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(set(result['missing_physical']), {15, 16, 362, 363})
        self.assertEqual(result['changes'][361]['thickness'], {'target': 3.8, 'saved': 59.449})
        with self.assertRaises(ValueError):
            check_stackup(saved, archive(saved), 4)

    def test_imported_layer_with_only_header_key(self):
        two = snapshot(two=True)
        imported = two.replace(b'"layerId": 1, ', b'')
        self.assertEqual(check_stackup(two, archive(imported), 2)['status'], 'pass')
        with self.assertRaises(ValueError):
            check_stackup(two, two.replace(b'"layerId": 1, ', b'"layerId": 2, '), 2)

    def test_reopen_can_change_fields_without_changing_layer_count(self):
        fields = dict(thickness=4.25, zIndex=4, material='PP', permittivity=4.5, lossTangent=0)
        for key, value in fields.items():
            with self.subTest(field=key):
                result = check_stackup(self.live, snapshot(changes={361: {key: value}}), 4)
                self.assertEqual(result['status'], 'fail')
                self.assertIn(key, result['changes'][361])
                self.assertFalse(result['missing_physical'])

    def test_layer_count_and_unexpected_layer(self):
        two = snapshot(two=True)
        fewer = check_stackup(self.live, two, 4)
        self.assertEqual(fewer['status'], 'fail')
        self.assertIn(15, fewer['missing_layers'])
        more = check_stackup(two, self.live, 2)
        self.assertEqual(more['status'], 'fail')
        self.assertIn(15, more['extra_layers'])

    def test_missing_ambiguous_or_wrong_document(self):
        for bad in (b'', b'not a source', archive(b''), archive(self.live, self.live),
                    archive(snapshot('other')), archive(self.live * 2), snapshot('wrong'),
                    record('DOCHEAD', {'docType': 'PCB', 'uuid': 'target'})):
            with self.subTest(data=bad[:30]), self.assertRaises(ValueError):
                check_stackup(self.live, bad, 4)
        with self.assertRaises(ValueError):
            check_stackup(self.live, self.live, 4, 'other')
        with self.assertRaises(ValueError):
            check_stackup(b'', archive(self.live), 4)

    def test_no_silent_duplicates_or_invalid_layer_parameters(self):
        for kind in ('LAYER', 'LAYER_PHYS'):
            with self.assertRaises(ValueError):
                check_stackup(self.live, self.live + record(kind, {}, 1), 4)
        for key, value in [('thickness', False), ('thickness', -1), ('thickness', float('nan')),
                           ('thickness', 0), ('zIndex', 1), ('lossTangent', float('inf'))]:
            with self.subTest(field=key, value=value), self.assertRaises(ValueError):
                check_stackup(snapshot(changes={15 if key == 'zIndex' else 361: {key: value}}),
                              self.live, 4)


if __name__ == '__main__':
    unittest.main()

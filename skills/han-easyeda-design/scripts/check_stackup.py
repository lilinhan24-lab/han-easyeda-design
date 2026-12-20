"""Compare an approved EasyEDA Pro PCB source snapshot to a reopened PCB or EPRO2.

Read-only comparison of copper and dielectric records in their original units.
No check of plane geometry, finished thickness, impedance or production capability.
"""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

if __package__:
    from .check_schematic import require, text, unique_object
else:
    from check_schematic import require, text, unique_object


INNER = {"SIGNAL", "PLANE"}
COPPER = {"TOP", "BOTTOM"} | INNER
SURFACE = {"TOP_SILK", "BOT_SILK", "TOP_SOLDER_MASK", "BOT_SOLDER_MASK",
           "TOP_PASTE_MASK", "BOT_PASTE_MASK"}


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique_object)


def records(raw, pcb_id=None, *, target=False):
    """Read the live PCB document, or just the matching PCB inside a project."""
    if raw.startswith(b'PK'):
        require(not target, "target must be a single live PCB document source")
        with ZipFile(BytesIO(raw)) as z:
            members = [f for f in z.infolist() if f.filename.lower().endswith('.epru')]
            require(len(members) == 1, "expected one EPRU project member")
            raw = z.read(members[0])
    doc_id = None
    layers, phys = {}, {}
    selected = False
    for line in raw.decode('utf-8-sig').splitlines():
        if not line.strip():
            continue
        header, sep, payload = line.partition('||')
        head = decode(header)
        require(sep and isinstance(head, dict) and text(head.get('type')), "bad record header")
        kind = head['type']
        if kind == 'DOCHEAD':
            doc = decode(payload.removesuffix('|'))
            require(isinstance(doc, dict) and text(doc.get('docType')), "bad DOCHEAD")
            uid = doc.get('uuid')
            selected = doc['docType'] == 'PCB' and (pcb_id is None or pcb_id == uid)
            if target:
                require(selected, "expected target PCB document and UUID")
            if selected:
                require(text(uid) and doc_id is None, "missing or duplicate PCB UUID")
                doc_id = uid
            continue
        if not selected or kind not in ('LAYER', 'LAYER_PHYS'):
            continue
        key = decode(head['id'])
        require(isinstance(key, list) and len(key) == 2 and key[0] == kind
                and type(key[1]) is int and key[1] > 0, "invalid layer key")
        layer = key[1]
        body = decode(payload.removesuffix('|'))
        group = layers if kind == 'LAYER' else phys
        require(isinstance(body, dict) and layer not in group, f"duplicate or bad {kind} {layer}")
        if kind == 'LAYER':
            # Some imported boards identify the layer only through the record key.
            layer_id = body.get('layerId', layer)
            require(type(layer_id) is int and layer_id == layer
                    and text(body.get('layerType')), f"inconsistent layer ID or type {layer}")
        group[layer] = body
    require(doc_id is not None, "no matching PCB UUID")
    require(layers and phys, "empty layer or physical-layer data")
    require(phys.keys() <= layers.keys(), "physical record with no matching logical layer")
    return doc_id, layers, phys


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def stack(layers, phys):
    result = {}
    for number, row in layers.items():
        kind = row['layerType']
        if kind in SURFACE:
            continue
        if kind in COPPER:
            require(type(row.get('use')) is bool, f"unknown copper activation {number}")
            if not row['use']:
                require(number not in phys, f"disabled physical copper {number}")
                continue
        elif kind != 'SUBSTRATE':
            require(number not in phys, f"unsupported physical layer {kind} {number}")
            continue
        # The editor uses use=false for active dielectrics. Do not filter by visibility.
        data = phys.get(number)
        if data is None:
            result[number] = {'type': kind}
            continue
        require(type(data.get('zIndex')) is int, f"bad zIndex {number}")
        require(finite(data.get('thickness')) and data['thickness'] > 0, f"bad thickness {number}")
        require(data.get('material') is None or isinstance(data['material'], str),
                f"bad material {number}")
        values = dict(type=kind, zIndex=data['zIndex'], thickness=data['thickness'],
                      material=data.get('material'))
        if kind == 'SUBSTRATE':
            for field in ('permittivity', 'lossTangent'):
                require(field in data, f"missing {field} {number}")
                value = data[field]
                require(value is None or (finite(value) and value >= 0), f"bad {field} {number}")
                values[field] = value
        result[number] = values
    return result


def check_stackup(target, saved, layers, pcb_id=None):
    require(layers in (2, 4), "expected two or four copper layers")
    uid, logical, physical = records(target, pcb_id, target=True)
    expected = stack(logical, physical)
    require(all('zIndex' in x for x in expected.values()), "incomplete target LAYER_PHYS")
    require(len({x['zIndex'] for x in expected.values()}) == len(expected),
            "duplicate target zIndex")
    order = sorted(expected, key=lambda i: expected[i]['zIndex'])
    # Either internal type occupies one copper position. Preserve the exact type
    # for comparison: changing SIGNAL to PLANE changes the copper interpretation.
    pattern = [{'TOP'}, {'SUBSTRATE'}] + [INNER, {'SUBSTRATE'}] * (layers - 2) + [{'BOTTOM'}]
    require(len(order) == len(pattern) and all(expected[i]['type'] in allowed
            for i, allowed in zip(order, pattern)),
            "unexpected target copper count or dielectric sequence")
    # EPCB_LayerId permits 30 internal IDs. Imported stacks need not use the
    # first two; physical zIndex, not the numeric ID, determines their order.
    require(order[0] == 1 and order[-1] == 2 and all(15 <= i <= 44 for i in order[2:-1:2]),
            "unexpected target copper ID")
    _, logical, physical = records(saved, uid)
    actual = stack(logical, physical)
    missing_layers = sorted(expected.keys() - actual.keys())
    extra_layers = sorted(actual.keys() - expected.keys())
    missing_physical = [i for i in order if i not in physical]
    changes = {}
    for number in order:
        if number not in actual:
            continue
        old, new = expected[number], actual[number]
        fields = {'type'} if number in missing_physical else old.keys() | new.keys()
        delta = {k: {'target': old.get(k), 'saved': new.get(k)}
                 for k in sorted(fields) if old.get(k) != new.get(k)}
        if delta:
            changes[number] = delta
    failed = bool(missing_layers or extra_layers or missing_physical or changes)
    return {'status': 'fail' if failed else 'pass', 'pcb': uid,
            'scope': 'layer types and physical fields in raw source units only',
            'target_plane_layers': sorted(i for i in expected if expected[i]['type'] == 'PLANE'),
            'saved_plane_layers': sorted(i for i in actual if actual[i]['type'] == 'PLANE'),
            'plane_geometry_checked': False,
            'target_sha256': sha256(target).hexdigest(), 'saved_sha256': sha256(saved).hexdigest(),
            'target_order': order, 'missing_layers': missing_layers, 'extra_layers': extra_layers,
            'missing_physical': missing_physical, 'changes': changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', type=Path, required=True, help='approved live .epcb source')
    parser.add_argument('--saved', type=Path, required=True, help='reopened .epcb or exported .epro2')
    parser.add_argument('--layers', type=int, choices=(2, 4), required=True)
    parser.add_argument('--pcb-id', help='expected PCB document UUID')
    args = parser.parse_args()
    try:
        require(not args.target.samefile(args.saved), "target and saved are the same file")
        saved = args.saved.read_bytes()
        if args.saved.suffix.lower() == '.epro2':
            require(saved.startswith(b'PK'), "expected zipped EPRO2")
        report = check_stackup(args.target.read_bytes(), saved, args.layers, args.pcb_id)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError,
            BadZipFile, RuntimeError, ZlibError, EOFError) as error:
        print(json.dumps({'status': 'invalid', 'error': str(error)}))
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report['status'] == 'pass' else 1


if __name__ == '__main__':
    raise SystemExit(main())

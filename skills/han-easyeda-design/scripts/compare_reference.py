"""Compare reference-copper gap reports by path and layer, without summing unrelated gaps."""
import argparse
from collections import Counter
import json
from pathlib import Path

if __package__:
    from .check_reference import name, number, require, unique_object
else:
    from check_reference import name, number, require, unique_object


METRICS = ('gap_mm2', 'centre_gap_mm')


def measure(area, length):
    require(all(number(x) and x >= 0 for x in (area, length)), 'invalid gap area or length')
    return dict(gap_mm2=area, centre_gap_mm=length)


def cam_rows(data, basis):
    """Two-layer CAM. A missing basis or empty path is not a zero-area gap."""
    require(data.get('unit') == 'mm', 'CAM requires mm')
    name(data['pcb'])
    require(isinstance(data['scope'], list) and data['scope'] and all(map(name, data['scope'])),
            'missing CAM measurement scope')
    require(not data.get('differences'), 'unresolved CAM differences')
    layers = {1: 'GTL', 2: 'GBL'}
    references = {layer: set() for layer in layers.values()}
    for pour in data['active_pours']:
        require(type(pour['layer']) is int and pour['layer'] in layers, 'expected two-layer CAM')
        references[layers[pour['layer']]].add(name(pour['net']))
    require(all(len(nets) == 1 for nets in references.values()), 'missing or mixed pour nets')
    if basis == 'gnd_predrill':
        require(all(nets == {'GND'} for nets in references.values()), 'unverified GND reference')
    rows = {}
    for net, trace in data['projection'].items():
        name(net)
        for layer, path in trace['paths'].items():
            ref = name(path['ref'])
            require({layer, ref} == set(references), f'{net}: wrong layer pair')
            key = (net, None, layer, ref, next(iter(references[ref])))
            total, area = path['length_mm'], path['projection_mm2']
            require(all(number(v) and v > 0 for v in (total, area)), f'{net}: invalid trace')
            if basis not in path:
                rows[key] = dict(issue='missing_' + basis)
                continue
            gap = path[basis]
            m = measure(gap['gap_mm2'], gap['centre_gap_mm'])
            for metric, bound in zip(METRICS, (area, total)):
                require(m[metric] <= bound or abs(m[metric] - bound) <= 1e-10,
                        f'{net}: gap exceeds projected geometry')
            rows[key] = dict(m, length_mm=total, projection_mm2=area,
                             centre_gap_fraction=m['centre_gap_mm'] / total)
    return rows, set(data['projection'])


def segment_rows(data):
    """check_reference reports use millimetres and path IDs, not necessarily net names."""
    require(data['scope'] == 'projection_only' and data.get('unit', 'mm') == 'mm',
            'expected check_reference result in mm')
    require(isinstance(data['transitions'], list), 'missing transitions')
    rows, counts = {}, Counter()
    for row in data['segments']:
        rid, i = name(row['id']), row['segment']
        require(type(i) is int and i == counts[rid], f'{rid}: duplicate or out-of-order segment')
        counts[rid] += 1
        layer, ref, net = (name(row[k]) for k in ('layer', 'ref_layer', 'ref_net'))
        require(layer != ref, 'invalid reference layer')
        status = row['status']
        if status == 'projection_gap':
            entry = measure(row['gap_area_mm2'], row['centerline_exposed_mm'])
            require(entry['gap_mm2'] > 0, 'expected a positive gap')
            if row.get('overlaps'):
                entry['issue'] = 'reference_overlap'
        else:
            require(status in ('projection_covered', 'reference_overlap', 'review_island',
                               'missing_reference'), 'unknown segment status')
            require('gap_area_mm2' not in row and 'centerline_exposed_mm' not in row,
                    'contradictory gap data')
            entry = measure(0, 0) if status != 'missing_reference' else {}
            if status != 'projection_covered':
                entry['issue'] = status
        rows[rid, i, layer, ref, net] = entry
    return rows, set(counts)


def compare(before, after, basis=None, expect=()):
    require(isinstance(before, dict) and isinstance(after, dict), 'expected two report objects')
    require(before.get('scope') == after.get('scope'), 'different measurement scopes')
    require(before.get('pcb') == after.get('pcb'), 'different PCB identities')
    cam = 'projection' in before
    require(all(('projection' in d) == cam and ('segments' in d) != cam for d in (before, after)),
            'different or ambiguous report formats')
    if cam:
        basis = basis or 'gnd_predrill'
        require(basis in ('gnd_predrill', 'g36'), 'unsupported CAM basis')
        old, a = cam_rows(before, basis)
        new, b = cam_rows(after, basis)
    else:
        require(basis is None, '--basis only applies to CAM')
        basis = 'projection_only'
        old, a = segment_rows(before)
        new, b = segment_rows(after)
    require(a and b, 'empty report')
    targets = a | b | set(map(name, expect))
    counts = [Counter(k[0] for k in side) for side in (old, new)]
    missing = {label: sorted(targets - set(count)) for label, count in zip(('before', 'after'), counts)}
    changes = []
    for key in sorted(old.keys() | new.keys()):
        target, segment, layer, ref, ground = key
        left, right = old.get(key), new.get(key)
        row = dict(target=target, layer=layer, ref_layer=ref, ref_net=ground,
                   before=left, after=right)
        if not cam:
            row['segment'] = segment
        if left is None or right is None:
            row['reason'] = 'before_only' if left is not None else 'after_only'
        elif not cam and counts[0][target] != counts[1][target]:
            # A changed partition invalidates even a matching prefix of segment indices.
            row['reason'] = 'segment_count_changed'
        elif 'gap_mm2' not in left or 'gap_mm2' not in right:
            row['reason'] = 'missing_evidence'
        if 'reason' in row:
            row['change'] = 'not_compared'
        else:
            delta = {m: right[m] - left[m] for m in METRICS}
            smaller = any(v < 0 for v in delta.values())
            larger = any(v > 0 for v in delta.values())
            row['delta'] = delta
            row['change'] = ('mixed' if smaller and larger else 'worsened' if larger
                             else 'improved' if smaller else 'unchanged')
        changes.append(row)
    gaps = sum(bool(r['after'] and any(r['after'].get(k) for k in METRICS)) for r in changes)
    pending = any(r['change'] == 'not_compared' or r['after'].get('issue') for r in changes)
    transitions = after.get('transitions', [])
    return dict(unit='mm', pcb=before.get('pcb'), basis=basis, missing=missing,
                identity_check='pcb_id_and_net' if cam else 'path_id_only_verify_source_and_partition',
                summary=dict(Counter(r['change'] for r in changes)), rows=changes,
                after_gap_count=gaps, after_transitions=transitions,
                review_required=bool(gaps or pending or any(missing.values()) or transitions))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('--basis', choices=['gnd_predrill', 'g36'], help='CAM only, default gnd_predrill')
    parser.add_argument('--expect', action='append', default=[], help='expected net or path ID, repeatable')
    args = parser.parse_args()
    try:
        data = [json.loads(p.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_object)
                for p in (args.before, args.after)]
        result = compare(*data, basis=args.basis, expect=args.expect)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return int(result['review_required'])
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())

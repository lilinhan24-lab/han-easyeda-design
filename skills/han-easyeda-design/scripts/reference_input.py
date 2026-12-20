"""Convert verified Pro positive artwork and a matched drawing into a projection input."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from zipfile import BadZipFile

from shapely.errors import GEOSException
from shapely.geometry import LineString, MultiLineString

if __package__:
    from .check_build import gerber_files
    from .design_plan import number, reference_policy, require, vector
    from .gerber_regions import MIL, UNIT, _layer_identity, read_regions, read_tracks
else:
    from check_build import gerber_files
    from design_plan import number, reference_policy, require, vector
    from gerber_regions import MIL, UNIT, _layer_identity, read_regions, read_tracks


def _paths(draw, policy, screen, top_tracks):
    pads = defaultdict(list)
    for pad in draw['pads']:
        pads[pad['ref'] + '.' + str(pad['number'])].append(pad)
    nets = set(policy['protect_return'])
    selected = {i: row for i, row in enumerate(draw['routes']) if row['net'] in nets}
    require(selected and {r['net'] for r in selected.values()} == nets,
            'missing protected routes in drawing')
    # screen_paths omits nets with vias or non-top routes. Never export a subset.
    expected = Counter((i, r['net']) for i, r in selected.items())
    require(Counter((p['route'], p['net']) for p in screen['protected_paths']) == expected,
            'protected path set incomplete or different')
    paths = []
    for i, route in selected.items():
        net, width = route['net'], route['width']
        require(route['layer'] == 1 and number(width) and width > 0, f'{net}: unsupported layer or width')
        points, units = [], []
        for p in route['points']:
            if isinstance(p, str):
                require(len(pads[p]) == 1, f'{net}: missing or ambiguous pad {p}')
                pad = pads[p][0]
                require(pad['net'] == net and pad['layer'] in (1, 12), f'{net}: wrong pad {p}')
                p = [pad['x'], pad['y']]
            xy = vector(p, net)
            points.append([v * MIL for v in xy])
            units.append([round(v * 2540) for v in xy])
        require(len(points) >= 2 and all(a != b for a, b in zip(points, points[1:])),
                f'{net}: empty or degenerate route')
        # Check centerlines at native X45 precision, including split/merged tracks.
        traces = top_tracks.get(round(width * 2540))
        require(traces is not None and traces.covers(LineString(units)),
                f'{net}: no matching top track at this width')
        segment = dict(layer='GTL', ref_layer=screen['reference_layer'], ref_net=policy['ground'],
                       width=width * MIL, points=points)
        paths.append(dict(id=f'{net}@{i}', net=net, route=i, segments=[segment]))
    return paths


def _regions(raw, layers, gerber, draw):
    differences, review = [], []
    inventory, files = gerber_files(raw, len(layers), False, differences, review)
    require(not differences and not review and inventory['copper'] == gerber['copper'],
            'Gerber files missing, ambiguous or different')
    screen = gerber['pour_check']
    require(set(screen['layers']) == layers.keys(), 'unverified copper layer set')
    copper, top_tracks, source = [], {}, None
    for ext, layer in layers.items():
        names = [name for name in inventory['copper'] if name.endswith('.' + ext)]
        require(len(names) == 1, f'{ext}: missing or ambiguous positive layer')
        data = files[names[0]]
        labels = [line for line in data.decode('utf-8-sig').splitlines() if line.strip().startswith('G04 Layer:')]
        require(len(labels) == 1 and labels[0].startswith('G04 Layer:'), f'{ext}: ambiguous layer name')
        _layer_identity(data, layer, len(layers) == 4)
        row = screen['layers'][ext]
        nets = sorted({p['net'] for p in draw['pours'] if p['layer'] == layer})
        require(row['layer_id'] == layer and row['planned_nets'] == nets,
                f'{ext}: changed layer or pour nets')
        regions = read_regions(data, allow_no_copper=len(layers) == 4 and not nets)
        boundaries = sum(1 + len(r.interiors) for r in regions)
        require(len(regions) == row['regions'] == row['saved_regions']
                and boundaries == row['boundaries'] == row['saved_boundaries']
                and bool(nets) == bool(regions)
                and (not regions or 0 <= row['max_saved_vertex_distance_mm'] <= UNIT),
                f'{ext}: unverified G36 boundaries')
        tracks = read_tracks(data)
        require(row['track_match'] is True and len(tracks) == row['track_segments'],
                f'{ext}: unverified track geometry')
        if ext == 'GTL':
            by_width = defaultdict(list)
            for width, start, end in tracks:
                by_width[width].append((start, end))
            top_tracks = {w: MultiLineString(lines) for w, lines in by_width.items()}
        if ext == screen['reference_layer']:
            require(len(nets) == 1 and regions, f'{ext}: missing or mixed reference copper')
            source = names[0]
            for region in regions:
                copper.append(dict(layer=ext, net=nets[0],
                                   polygon=[list(p) for p in region.exterior.coords],
                                   holes=[[list(p) for p in ring.coords] for ring in region.interiors]))
    return source, copper, top_tracks


def from_build(folder, report, draw):
    """Use a fresh check_build result. Retain projection warnings, never infer anchors."""
    try:
        require(report['status'] in ('match', 'review') and not report['differences']
                and report['geometry_status'] in ('match', 'review'), 'unmatched build geometry')
        for side in ('draw', 'saved'):
            comparison = report['route_comparison'][side]
            require(comparison['groups'] and all(r['status'] == 'equivalent' for r in comparison['event_deltas']),
                    f'{side}: missing or changed route geometry')
        receipt = sha256(json.dumps(draw, sort_keys=True, allow_nan=False).encode()).hexdigest()
        require(receipt == report['draw_sha256'], 'drawing SHA-256 mismatch')
        policy = report['reference_policy']
        options = reference_policy(policy['options'] or {})
        require(policy['source'] and options, 'missing reference policy')
        count = draw['layers']
        require(count in (2, 4) and report['counts']['layers'] == count, 'expected two or four layers')
        layers = {'GTL': 1, 'G1': 15, 'G2': 16, 'GBL': 2} if count == 4 else {'GTL': 1, 'GBL': 2}
        require(sorted(draw['layerIds']) == sorted(layers.values()) == sorted(report['layerIds']),
                'different active layer IDs')
        reference = 'G1' if count == 4 else 'GBL'
        screen = report['gerber']['pour_check']
        require(screen['reference_check'] in ('screened', 'review') and screen['reference_layer'] == reference
                and screen['layers'][reference]['planned_nets'] == [options['ground']],
                'missing or unverified reference layer/net')
        # A gap is exactly what the downstream check must be able to inspect.
        allowed = tuple(f"{p['net']} route {p['route']}: " for p in screen['protected_paths'])
        require(all(w.startswith(allowed) for w in report['review']), 'unresolved build review')
        raw = (Path(folder) / 'gerber.zip').read_bytes()
        require(sha256(raw).hexdigest() == report['sha256']['gerber.zip'], 'Gerber SHA-256 mismatch')
        source, copper, tracks = _regions(raw, layers, report['gerber'], draw)
        paths = _paths(draw, options, screen, tracks)
        provenance = dict(pcb=report['pcb'], sha256=dict(report['sha256']), draw_sha256=receipt,
                          build_status=report['status'], geometry_status=report['geometry_status'],
                          manual_checks=list(report['manual_checks']), review=list(report['review']),
                          reference_policy=dict(source=policy['source'], options=options),
                          reference_layer=reference, reference_file=source,
                          return_margin_applied=False, terminal_relief_applied=False,
                          scope='Positive G36 only. Actual trace width, no return margin, no terminal '
                                'cutout exemptions. No electrical anchors or stack verification.')
        return dict(unit='mm', filled=True, layers=list(layers), copper=copper,
                    paths=paths, provenance=provenance)
    except (KeyError, IndexError, TypeError, AttributeError, OSError, BadZipFile, OverflowError,
            RuntimeError, RecursionError, GEOSException) as exc:
        raise ValueError(f'invalid reference evidence: {exc}') from exc

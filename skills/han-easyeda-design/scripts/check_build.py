"""Read-only comparison of an EasyEDA Pro 4.1.128 CLI drawing and its saved export."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
import zipfile

if __package__:
    from .design_plan import reference_policy
    from .gerber_regions import screen
    from .check_silk import screen_layers
else:
    from design_plan import reference_policy
    from gerber_regions import screen
    from check_silk import screen_layers


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), 'duplicate JSON key')
        return result
    return json.loads(raw, object_pairs_hook=unique)


def numeric(x):
    require(type(x) in (int, float) and math.isfinite(x), f'invalid number: {x!r}')
    return round(x, 4)


def point(p):
    require(isinstance(p, (tuple, list)) and len(p) == 2, 'expected XY pair')
    return tuple(map(numeric, p))


def ring(points):
    """Canonical start and winding. The editor can reverse a closed outline."""
    pts = [point(p) for p in points]
    if pts and pts[-1] == pts[0]:
        pts.pop()
    require(len(pts) >= 3 and len(set(pts)) == len(pts), 'invalid polygon vertices')
    def rotate(items):
        i = items.index(min(items))
        return items[i:] + items[:i]
    return min(rotate(pts), rotate(pts[::-1]))


def saved_ring(path):
    rect = path[0] if len(path) == 1 and isinstance(path[0], list) else path
    if rect and rect[0] == 'R':
        if len(rect) != 7 or rect[-2:] != [0,0]:
            return None
        x, y, w, h = map(numeric,rect[1:5])
        require(w > 0 and h > 0, 'invalid rectangle')
        return ring([[x,y],[x+w,y],[x+w,y-h],[x,y-h]])
    if len(path) != 1 and 'L' not in path:
        return None
    raw = path[0] if isinstance(path[0], list) else path
    if not all(type(x) in (int, float) or x == 'L' for x in raw):
        return None
    values = [x for x in raw if x != 'L']
    require(len(values) >= 8 and len(values) % 2 == 0, 'invalid polygon path')
    coords = list(zip(values[::2], values[1::2]))
    return ring(coords) if coords[0] == coords[-1] else []


def segment_events(lines):
    """Compare collinear interval multiplicity, independent of order, splits and direction."""
    events = Counter()
    for net, layer, width, a, b in lines:
        x, y, end_x, end_y = [round(numeric(v)*10000) for v in (*a, *b)]
        dx, dy = end_x-x, end_y-y
        divisor = math.gcd(dx, dy)
        require(divisor and numeric(width) > 0, 'degenerate track')
        dx, dy = dx//divisor, dy//divisor
        if (dx, dy) < (0, 0):
            x, y, end_x, end_y = end_x, end_y, x, y
            dx, dy = -dx, -dy
        key = net, layer, numeric(width), dx, dy
        events[key, x, y] += 1
        events[key, end_x, end_y] -= 1
    return {k: v for k, v in events.items() if v}


def _route_nodes(lines):
    """Keep plan precision. Distinct endpoints must not be joined by grid rounding."""
    nodes = {}
    for *_, a, b in lines:
        for xy in (a, b):
            previous = nodes.setdefault(point(xy), tuple(xy))
            if math.dist(previous, xy) > 1e-9:
                return None
    return nodes


def _split_point(xy, planned):
    """Locate one editor-only node on a straight plan segment, within its rounding cell."""
    match = None
    for *_, a, b in planned:
        dx, dy = b[0]-a[0], b[1]-a[1]
        # Signed minimum L-infinity distance to the unrounded line. A coordinate
        # stored with four decimals can move by at most half a tick on each axis.
        delta = ((xy[0]-a[0])*dy - (xy[1]-a[1])*dx) / (abs(dx)+abs(dy))
        if abs(delta) >= .00005-1e-9:  # A half-cell tie has no unique inverse.
            continue
        x = xy[0] - (math.copysign(1, dy)*delta if dy else 0)
        y = xy[1] + (math.copysign(1, dx)*delta if dx else 0)
        if point((x, y)) != xy or not 0 < (x-a[0])*dx + (y-a[1])*dy < dx*dx + dy*dy:
            continue
        if match is not None and math.dist(match, (x, y)) > 1e-9:
            return None  # Two possible supporting paths, do not guess.
        match = x, y
    return match


def _atomic_edges(lines, nodes):
    """Split on shared vertices only. Never buffer, grow, or bridge a free end."""
    counts = Counter()
    for *_, a, b in lines:
        u, v = point(a), point(b)
        x, y = nodes[u]
        dx, dy = nodes[v][0]-x, nodes[v][1]-y
        length = math.hypot(dx, dy)
        require(length > 0, 'collapsed route edge')
        interior = []
        for key, (px, py) in nodes.items():
            if key in (u, v):
                continue
            along = (px-x)*dx + (py-y)*dy
            if 0 < along < length*length and abs((px-x)*dy - (py-y)*dx) <= 1e-9*length:
                interior.append((along, key))
        chain = [u, *(k for _, k in sorted(interior)), v]
        counts.update(tuple(sorted(pair)) for pair in zip(chain, chain[1:]))
    return counts


def compare_routes(planned, observed, source, differences):
    """Strict event check first. Explain split/merge and removed overlap per group."""
    def by_group(lines):
        groups = defaultdict(list)
        for row in lines:
            groups[row[0], row[1], numeric(row[2])].append(row)
        return groups

    left, right = by_group(planned), by_group(observed)
    keys = left.keys() | right.keys()
    deltas = []
    for key in sorted(keys):
        a, b = left[key], right[key]
        ea, eb = segment_events(a), segment_events(b)
        nodes, seen = _route_nodes(a), _route_nodes(b)
        if ea == eb and nodes is not None and seen is not None:
            continue
        changed = [k for k in ea.keys() | eb.keys() if ea.get(k) != eb.get(k)]
        net, layer, width = key
        meta = dict(net=net, layer=layer, width_mil=width, changed_events=len(changed),
                    planned_length_mil=math.fsum(math.dist(x, y) for *_, x, y in a),
                    observed_length_mil=math.fsum(math.dist(x, y) for *_, x, y in b),
                    status='different')
        deltas.append(meta)
        if changed:
            (_, _, _, dx, dy), x, y = k = min(changed)
            meta['first_delta'] = dict(x_mil=x/10000, y_mil=y/10000, direction=[dx,dy],
                                       planned=ea.get(k, 0), observed=eb.get(k, 0))
        if nodes and seen:
            for xy in sorted(seen.keys()-nodes.keys()):
                projected = _split_point(xy, a)
                if projected is None:
                    break
                nodes[xy] = projected
            else:
                before, after = _atomic_edges(a, nodes), _atomic_edges(b, nodes)
                # Every span must still exist. The editor may remove overlapping
                # copies from the plan, but never authorize newly drawn copies.
                if before.keys() == after.keys() and after <= before:
                    # Lengths here are on the common plan geometry, before export rounding.
                    def overlap(edges):
                        return math.fsum((count-1)*math.dist(nodes[u], nodes[v])
                                         for (u, v), count in edges.items() if count > 1)
                    original, retained = overlap(before), overlap(after)
                    meta.update(status='equivalent', planned_overlap_mil=original,
                                retained_overlap_mil=retained, removed_overlap_mil=original-retained)
                    continue
        near = f' near ({x/10000:g}, {y/10000:g}) mil' if changed else ' (ambiguous rounded endpoints)'
        differences.append(f'{source} route geometry/net/layer/width: {net} layer {layer}, {width} mil'+near)
    return dict(groups=len(keys), event_deltas=deltas)


def documents(raw, ids):
    targets = {'PCB': ids['pcb'], 'SCH_PAGE': ids['page'], 'SCH': ids['schematic'], 'BOARD': ids['board']}
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        members = [x for x in archive.infolist() if x.filename.lower().endswith('.epru')]
        require(len(members) == 1, 'expected one EPRU source')
        lines = archive.read(members[0]).decode('utf-8-sig').splitlines()
    docs, footprints = {}, {}
    kind = target = None
    for line in lines:
        if not line.strip():
            continue
        header, sep, payload = line.partition('||')
        require(sep, 'malformed EPRU row')
        payload = payload.removesuffix('|')
        head = parse(header)
        typ = head['type']
        if typ == 'DOCHEAD':
            body = parse(payload)
            kind, uid = body['docType'], body['uuid']
            target = None
            if kind == 'FOOTPRINT':
                require(uid not in footprints, 'duplicate footprint UUID')
                target = footprints[uid] = defaultdict(dict)
            elif kind in targets and targets[kind] == uid:
                require(kind not in docs, 'duplicate target DOCHEAD: '+kind)
                target = docs[kind] = defaultdict(dict)
                target['DOCHEAD']['source'] = body
            continue
        if target is None or (kind == 'FOOTPRINT' and typ not in ('PAD', 'HOLE')) or (
                kind not in ('FOOTPRINT', 'PCB') and typ != 'META'):
            continue
        if not payload:  # Empty NET / RULE_SELECTOR and tombstones carry no geometry.
            continue
        key = head['id']
        require(key not in target[typ], f'duplicate {kind} {typ} {key}')
        target[typ][key] = parse(payload)
    return docs, footprints


def gerber_files(raw, layers, needs_drill, differences, review):
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        files = {}
        for item in archive.infolist():
            if item.is_dir():
                continue
            name = Path(item.filename).name.upper()
            require(name not in files, 'duplicate Gerber basename')
            files[name] = archive.read(item)
    copper = [n for n in files if re.search(r'\.(?:GTL|GBL|G(?:P|L)?\d+)$', n)]
    outline = [n for n in files if n.endswith('.GKO')]
    drills = [n for n in files if n.endswith('.DRL')]
    exts = {Path(n).suffix for n in copper}
    inner = sorted(int(re.search(r'\d+$', x)[0]) for x in exts if x not in ('.GTL', '.GBL'))
    if (len(copper) != layers or len(exts) != layers or not {'.GTL', '.GBL'} <= exts
            or inner != list(range(1, layers-1))):
        differences.append('Gerber copper set: '+repr(copper))
    if len(outline) != 1:
        differences.append('Gerber board outline (.GKO) missing or ambiguous')
    if needs_drill and not drills:
        differences.append('missing .DRL for vias or through pads')
    for name in copper + outline:
        data = files[name]
        if b'M02*' not in data or not data.strip():
            differences.append('empty or truncated Gerber: '+name)
        elif not re.search(rb'D0?[13]\*', data):
            review.append('no drawing or flash found in '+name)
    for name in drills:
        data = files[name]
        if b'M48' not in data or b'M30' not in data or not re.search(rb'X[-+.\d]+Y[-+.\d]+', data):
            differences.append('incomplete drill file: '+name)
    return dict(copper=sorted(copper), outline=outline, drills=sorted(drills)), files


def fill_ring(path):
    """Reject placeholders and open boundaries; actual area is checked on Gerber separately."""
    if not isinstance(path,list) or len(path) < 8:
        return False
    if any(type(v) not in (float,int) and v not in ('L','ARC') for v in path):
        return False
    if any(not math.isfinite(v) for v in path if not isinstance(v,str)):
        return False
    # An ARC can close at 35.18165 after starting at 35.181650000000005.
    # Comparing separately rounded numbers rejects this valid EasyEDA output.
    if any(isinstance(v,str) for v in path[:2]+path[-2:]) or math.dist(path[:2],path[-2:])>1e-8:
        return False
    xy, i = [tuple(path[:2])], 2
    while i < len(path):
        if path[i]=='ARC':
            if i+3>=len(path) or isinstance(path[i+1],str) or not path[i+1]:
                return False
            i+=2
        elif path[i]=='L':
            i+=1
        if i+1>=len(path) or any(isinstance(v,str) for v in path[i:i+2]):
            return False
        xy.append(tuple(path[i:i+2]))
        i+=2
    if 'ARC' in path:
        return len(set(xy))>1
    return abs(sum(x*v-y*u for (x,y),(u,v) in zip(xy,xy[1:])))>0


def inspect_pcb(pcb, footprints, layout, draw, result):
    differences, review, counts = result['differences'], result['review'], result['counts']

    def expect(ok, message):
        if not ok:
            differences.append(message)

    def compare_ring(source, expected, label):
        actual = saved_ring(source)
        if actual is None:
            review.append('unsupported polygon commands: '+label)
        else:
            expect(actual == ring(expected), label+' geometry')

    layers = layout['layers']
    require(layers in (2, 4), 'expected two or four layers')
    expected = [1, 2] if layers == 2 else [1, 2, 15, 16]
    active = sorted(v['layerId'] for v in pcb['LAYER'].values()
                    if v['use'] is True and (v['layerId'] in (1, 2) or 15 <= v['layerId'] <= 44))
    result['layerIds'] = active
    expect(active == expected == sorted(draw['layerIds']) and draw['layers'] == layers, 'active copper layers')
    borders = {i: p for i, p in pcb['POLY'].items() if p['layerId'] == 11}
    expect(set(borders) == {draw['outlineId']}, 'outline ID/count')
    for p in borders.values():
        compare_ring(p['path'], layout['outline'], 'outline')
        if 'outlineWidth' in layout:
            expect(numeric(p['width']) == numeric(layout['outlineWidth']), 'outline width')
    compare_ring(draw['outlineSource'], layout['outline'], 'draw outline')
    result['additional_geometry'] = []
    for typ in ('ARC', 'POLY', 'FILL', 'PAD', 'REGION', 'HOLE'):
        objects = [dict(kind=typ,id=key,layer=obj.get('layerId')) for key,obj in pcb[typ].items()
                   if typ=='HOLE' or obj.get('layerId') in (*active,12)
                   or (typ!='POLY' and obj.get('layerId')==11)]
        if objects:
            review.append('additional geometry to inspect: '+typ)
            result['additional_geometry'].extend(objects)

    attrs = defaultdict(dict)
    for p in pcb['ATTR'].values():
        if p['key'] in ('Designator', 'Footprint'):
            att = attrs[p['parentId']]
            require(p['key'] not in att, 'duplicate component attribute')
            att[p['key']] = p['value']
    refs = {key: attrs[key]['Designator'] for key in pcb['COMPONENT']}
    require(len(set(refs.values())) == len(refs), 'ambiguous designators')
    expect(set(refs.values()) == set(layout['placements']) == set(draw['placements']), 'placement set')
    for key, ref in refs.items():
        part = pcb['COMPONENT'][key]
        if ref in layout['placements'] and ref in draw['placements']:
            for src in (layout, draw):
                x, y, angle = src['placements'][ref]
                expect(point([x, y]) == point([part['x'], part['y']]) and
                       numeric(part['angle']-angle) % 360 == 0, 'placement '+ref)
        if part['layerId'] != 1:
            review.append('bottom placement transform not checked: '+ref)
    pads = {p['id']: p for p in draw['pads']}
    require(len(pads) == len(draw['pads']), 'ambiguous draw pad IDs')
    saved_pads = set()
    terminal_sizes = {}
    for key, body in pcb['PAD_NET'].items():
        _, comp, number, local = parse(key)
        ident = comp+local
        require(ident not in saved_pads, 'ambiguous PAD_NET ID')
        saved_pads.add(ident)
        pin = pads.get(ident)
        if not pin or comp not in refs:
            differences.append('unmatched saved pad '+ident)
            continue
        ref = refs[comp]
        label = f'{ref}.{number}'
        expect((ref, str(number), body['padNet']) == (pin['ref'], pin['number'], pin['net']), 'pad net '+label)
        part = pcb['COMPONENT'][comp]
        fp = footprints.get(attrs[comp].get('Footprint'))
        pad = fp['PAD'].get(local) if fp else None
        if not pad:
            review.append('no footprint pad geometry: '+label)
        elif part['layerId'] == 1:
            theta = math.radians(part['angle'])
            c, s = math.cos(theta), math.sin(theta)
            u, v = pad['centerX'], pad['centerY']
            x, y = part['x'] + c*u-s*v, part['y'] + s*u+c*v
            # getAllPinsByPrimitiveId in this build can round a pad center to 0.1 mil.
            expect(str(pad['num']) == pin['number'] and pad['layerId'] == pin['layer'] and
                   max(abs(x-pin['x']), abs(y-pin['y'])) <= .05001, 'pad position or layer '+label)
            land = pad.get('defaultPad', {})
            angle = part['angle'] + pad.get('padAngle',0)
            if (pad['layerId']==12 and pad.get('plated') is True and not pad.get('specialPad')
                    and not pad.get('padOffsetX') and not pad.get('padOffsetY') and angle%90==0
                    and land.get('padType') in ('RECT','ELLIPSE')):
                dims = numeric(land['width']), numeric(land['height'])
                require(min(dims)>0,'invalid terminal size '+label)
                terminal_sizes[ident] = dims if angle%180==0 else dims[::-1]
    expect(set(pads) == saved_pads, 'pad ID set')
    named = {parse(k)[1] for k in pcb['NET']} - {''}
    expected_nets = {p['net'] for p in draw['pads']} - {''}
    expect(named == expected_nets, 'declared net set')
    by_pin = defaultdict(list)
    for p in draw['pads']:
        by_pin[p['ref']+'.'+p['number']].append(p)

    def tracks(routes):
        for r in routes:
            net, layer = r['net'], r['layer']
            expect(layer in active and net in named, 'track net or layer '+net)
            pts = []
            for p in r['points']:
                if isinstance(p, str):
                    require(len(by_pin[p]) == 1, 'missing or ambiguous pad '+p)
                    pin = by_pin[p][0]
                    expect(pin['net'] == net and pin['layer'] in (12, layer), 'track endpoint '+p)
                    p = [pin['x'], pin['y']]
                point(p)  # Validate without throwing away the pre-export coordinate.
                pts.append(tuple(p))
            require(len(pts) >= 2, 'empty path')
            for a, b in zip(pts, pts[1:]):
                yield net, layer, r['width'], a, b
    lines = [(p['netName'], p['layerId'], p['width'], (p['startX'], p['startY']), (p['endX'], p['endY']))
             for p in pcb['LINE'].values() if p['layerId'] in expected or p.get('netName')]
    intended = list(tracks(layout.get('routes', [])))
    result['route_comparison'] = dict(
        draw=compare_routes(intended, tracks(draw['routes']), 'draw', differences),
        saved=compare_routes(intended, lines, 'saved', differences))

    vias = layout.get('vias', [])
    expect(set(draw['vias']) == set(pcb['VIA']) and len(vias) == len(draw['vias']) == len(pcb['VIA']),
           'via IDs/count')
    for vid, spec in zip(draw['vias'], vias):
        v = pcb['VIA'].get(vid)
        if v:
            expect(v['netName'] == spec['net'] and v['netName'] in named and v['viaType'] == 'NORMAL' and
                   [numeric(v[k]) for k in ('centerX','centerY','holeDiameter','viaDiameter')] ==
                   [numeric(spec[k]) for k in ('x','y','hole','diameter')], 'via '+vid)

    pours = layout.get('pours', [])
    # 4.1.128 can preserve an empty POURED row for a removed POUR.
    # A missing fill for a current POUR still fails, as does an unowned nonempty fill.
    all_fills = {}
    for key, row in pcb['POURED'].items():
        kind, uid = parse(key)
        require(kind=='POURED' and uid not in all_fills, 'invalid or duplicate POURED identity')
        require(isinstance(row['pourFill'],list), 'invalid pourFill')
        all_fills[uid] = row['pourFill']
    filled = {k:v for k,v in all_fills.items() if k in pcb['POUR'] or v}
    result['obsolete_empty_fill_ids'] = sorted(set(all_fills) - set(filled))
    areas, rings = Counter(), defaultdict(list)
    by_pour = Counter()
    for pid,pour in pcb['POUR'].items():
        for item in filled.get(pid,[]):
            if item['fill'] is False:
                continue
            path = item['path']
            if item['fill'] is not True or not isinstance(path,list) or not path or not all(map(fill_ring,path)):
                differences.append('invalid filled boundary '+pid)
                continue
            by_pour[pid] += 1
            areas[pour['layerId']] += 1
            rings[pour['layerId']].extend(path)
    sides = sorted(areas)
    result['filled_layers'] = sides
    if layers == 2:
        expect(sides == [1,2], 'two-layer board needs actual filled areas on both layers')
    expect({p['id'] for p in draw['pours']} == set(pcb['POUR']) == set(filled) and
           len(pours) == len(draw['pours']) == len(pcb['POUR']), 'pour and fill IDs/count')
    for spec, read in zip(pours, draw['pours']):
        pid = read['id']
        p = pcb['POUR'].get(pid)
        if not p:
            continue
        expect(p['netName'] == spec['net'] == read['net'] and p['layerId'] == spec['layer'] == read['layer']
               and p['netName'] in named and p['layerId'] in active and p['pourType']['pourType'] == 'SOLID'
               and p['keepIsland'] is False and p['order'] == read['priority']
               and numeric(p['width']) == numeric(read['lineWidth']), 'pour '+pid)
        compare_ring(p['path'], spec['polygon'], 'pour '+pid)
        items = filled.get(pid, [])
        expect(by_pour[pid]>0, 'missing filled copper '+pid)
        if len(items) != read['fillCount']:
            review.append('fill count changed after rebuild '+pid)
    if 'designators' in layout:
        ds = layout['designators']
        expect(set(ds) == set(refs.values()), 'reference set')
        for ref, spec in ds.items():
            items = [(uid, row) for uid, row in pcb['ATTR'].items()
                     if row.get('key') == 'Designator' and row.get('value') == ref]
            expect(len(items) == 1, 'missing or duplicate designator '+ref)
            for uid, row in items:
                expect(refs.get(row['parentId']) == ref and row['layerId'] == 3 and row['valueVisible']
                       and not row['keyVisible'] and not row['mirror'] and row['origin'] == 'CENTER_MIDDLE'
                       and numeric(row['angle']) % 360 == 0 and
                       [numeric(row[k]) for k in ('x','y','fontSize','strokeWidth')] ==
                       [numeric(spec[k]) for k in ('x','y','size','stroke')], 'designator style or position '+ref)
                if 'designators' in draw:
                    expect(draw['designators'].get(ref) == uid, 'designator ID '+ref)
        counts['designators'] = len(ds)
    labels = layout.get('labels', [])
    actual = Counter((p['layerId'], p['text'], numeric(p['x']), numeric(p['y']), numeric(p['fontSize']),
                      numeric(p['strokeWidth'])) for p in pcb['STRING'].values())
    wanted = Counter((3, p['text'], numeric(p['x']), numeric(p['y']), numeric(p['size']),
                      numeric(p['stroke'])) for p in labels)
    expect(actual == wanted, 'silkscreen text/position/size')
    for row in pcb['STRING'].values():
        expect(row.get('origin')=='CENTER_MIDDLE' and row.get('mirror') is False and
               row.get('reverse') is False and numeric(row['angle'])%360==0,
               'silkscreen orientation or alignment '+row['text'])
    if 'labels' in draw:
        expect(set(draw['labels']) == set(pcb['STRING']), 'silkscreen IDs')
    counts.update(components=len(refs), pads=len(saved_pads), nets=len(named), lines=len(lines),
                  layers=len(active), vias=len(pcb['VIA']), pours=len(pcb['POUR']),
                  fills=sum(map(len, filled.values())), labels=sum(actual.values()), outlines=len(borders))
    return areas, terminal_sizes, lines, rings


def check_archive(folder, result, project_file):
    """Use existing local digests to detect mixed exports, without trusting manifest paths."""
    result['archive_checks'] = {}
    for name in ('SHA256.json','manifest.json'):
        path=folder/name
        if not path.is_file():
            continue
        parsed=parse(path.read_bytes())
        mapping=parsed.get('sha256',{}) if name=='manifest.json' else parsed
        checked=[]
        for key,digest in result['sha256'].items():
            if key=='board.epro2' and project_file and Path(project_file).resolve()!=(folder/key).resolve():
                continue
            if key not in mapping:
                result['review'].append(f'{name}: missing hash for {key}')
            elif mapping[key]!=digest:
                result['differences'].append(f'{name}: changed export {key}')
            else:
                checked.append(key)
        result['archive_checks'][name]=checked


def check_build(folder, ids, layout, draw, *, project_file=None, routing_config=None):
    """Return scoped evidence only, never a manufacturing or electrical release."""
    try:
        folder = Path(folder)
        require(all(isinstance(ids[k], str) and ids[k].strip() for k in
                    ('project', 'pcb', 'page', 'board', 'schematic')), 'incomplete IDs')
        require(isinstance(layout, dict) and isinstance(draw, dict), 'expected plan and drawing objects')
        source = 'plan' if 'reference_check' in layout else None
        if 'reference_check' in layout:
            policy=reference_policy(layout['reference_check'])
            require(policy,'empty protected-net list')
            layout=dict(layout,reference_check=policy)
        if routing_config is None and source is None:
            # Older deliveries kept the profile beside the intent. Do not quietly skip it.
            profiles=[f for f in folder.glob('*-config.json')
                      if f.with_name(f.name[:-len('-config.json')]+'-intent.json').is_file()]
            require(len(profiles)<=1,'ambiguous legacy profiles; supply --routing-config')
            if profiles:
                legacy=parse(profiles[0].read_bytes())
                if reference_policy(legacy['routing']):
                    source=profiles[0].name
                    routing_config=legacy
        if routing_config is not None:
            policy=reference_policy(routing_config['routing'])
            require(policy and layout.get('reference_check',policy)==policy,
                    'missing or conflicting reference projection settings')
            layout=dict(layout,reference_check=policy)
            if source in (None,'plan'):
                source='explicit config'
        differences, review = [], []
        result = dict(pcb=ids['pcb'], differences=differences, review=review, counts={}, gerber={},
                      scope='selected EPRU geometry, fill records, DRC export, Gerber inventory and positive two/four-layer G36 and Track checks',
                      excluded=['Gerber geometry equivalence', 'return path', 'rule adequacy', 'manufacturing release'],
                      sha256={})
        result['draw_sha256'] = sha256(json.dumps(draw,sort_keys=True,allow_nan=False).encode()).hexdigest()
        result['reference_policy'] = dict(source=source,options=layout.get('reference_check'))
        raw, areas, terminal_sizes, saved_tracks, rings, types = {}, {}, {}, None, None, {}
        for name in ('board.epro2', 'gerber.zip', 'pcb-drc.json'):
            path = Path(project_file) if name == 'board.epro2' and project_file else folder/name
            if not path.is_file():
                review.append('missing export: '+name)
                continue
            raw[name] = path.read_bytes()
            result['sha256'][name] = sha256(raw[name]).hexdigest()
        check_archive(folder,result,project_file)
        if 'board.epro2' in raw:
            docs, footprints = documents(raw['board.epro2'], ids)
            for key in ('PCB', 'BOARD', 'SCH', 'SCH_PAGE'):
                if key not in docs:
                    differences.append('missing target DOCHEAD '+key)
            for key, field in [('PCB','board'), ('SCH','board'), ('SCH_PAGE','schematic')]:
                if key in docs and docs[key]['META']['META'][field] != ids[field]:
                    differences.append('different parent of '+key)
            if 'PCB' in docs:
                types = {o['layerId']:o.get('layerType') for o in docs['PCB']['LAYER'].values() if o.get('use')}
                areas, terminal_sizes, saved_tracks, rings = inspect_pcb(docs['PCB'], footprints, layout, draw, result)
        if 'gerber.zip' in raw:
            needs_drill = bool(layout.get('vias')) or any(p['layer'] == 12 for p in draw['pads'])
            result['gerber'], files = gerber_files(raw['gerber.zip'], layout['layers'], needs_drill, differences, review)
            silk = result['gerber']['silk_check'] = screen_layers(files)
            if silk['status'] != 'clear':
                review.append('check silk and mask artwork: ' + ', '.join(
                    side+'='+row['status'] for side,row in silk['sides'].items()))
            if (layout.get('labels') or layout.get('designators')) and silk['sides']['top']['status']=='no_ink':
                review.append('planned top labels but no top ink')
            result['gerber']['pour_check'] = screen(files,layout,draw,areas,terminal_sizes,differences,review,
                                                    saved_tracks=saved_tracks,events=segment_events,
                                                    saved_rings=rings,layer_types=types)
        if 'pcb-drc.json' in raw:
            data = parse(raw['pcb-drc.json'])
            if any(data.get(k) != ids[k] for k in ('project', 'pcb')):
                differences.append('DRC project/PCB identity')
            drc, rats = data.get('drc') or {}, data.get('ratlines') or {}
            result['drc'] = dict(state=drc.get('state'), total=drc.get('totalCount'),
                                 failed=drc.get('failedItems'), ratlines=rats.get('total'))
            zero = lambda n: type(n) is int and n == 0
            if not (drc.get('state') == 'passed' and zero(drc.get('totalCount')) and zero(drc.get('failedItems'))
                    and drc.get('violations') == [] and drc.get('groups')
                    and all(zero(g.get('count')) for g in drc['groups']) and data.get('issues') == []):
                review.append('DRC reports issues or incomplete evidence')
            if not (zero(rats.get('total')) and rats.get('hasMore') is False and rats.get('items') == []):
                review.append('ratlines or incomplete evidence')
        result['geometry_status'] = 'different' if differences else 'review' if review else 'match'
        result['manual_checks'] = []
        if layout['layers']==4 and layout.get('reference_check'):
            result['manual_checks'].append('confirm_physical_stack_and_return_path')
        result['status'] = 'review' if result['manual_checks'] and result['geometry_status']=='match' else result['geometry_status']
        return result
    except (KeyError, IndexError, TypeError, AttributeError, OSError, zipfile.BadZipFile, OverflowError,
            RecursionError, RuntimeError) as error:
        raise ValueError(f'invalid build evidence: {error}') from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--project-file', type=Path, help='Use a shared final EPRO2 for multiple boards')
    parser.add_argument('--reference-input', type=Path,
                        help='Write a new check_reference.py input for matched positive protected paths')
    parser.add_argument('--routing-config', type=Path, help='Supply protected paths for a legacy plan')
    for key in ('ids', 'layout', 'draw'):
        parser.add_argument('--'+key, required=True, type=Path)
    args = parser.parse_args()
    try:
        ids, layout, draw = (parse(path.read_bytes()) for path in (args.ids, args.layout, args.draw))
        report = check_build(args.folder, ids.get('ids', ids), layout.get('pcb', layout), draw.get('value', draw),
                             project_file=args.project_file,
                             routing_config=parse(args.routing_config.read_bytes()) if args.routing_config else None)
        if args.reference_input:
            if __package__:
                from .reference_input import from_build
            else:
                from reference_input import from_build
            ref_input = from_build(args.folder,report,draw.get('value',draw))
            payload = json.dumps(ref_input,ensure_ascii=False,allow_nan=False)
            with args.reference_input.open('x',encoding='utf8') as stream:
                stream.write(payload)
            report['reference_input'] = str(args.reference_input)
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return int(report['status'] != 'match')
    except (OSError, ValueError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())


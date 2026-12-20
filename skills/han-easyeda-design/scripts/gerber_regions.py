"""Read EasyEDA Pro positive, absolute metric G36 regions; no full CAM simulation."""
from collections import Counter
import math
import re

import shapely as sh
from shapely.errors import GEOSException
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box

MIL = 0.0254
UNIT = 1e-5  # One coordinate count in the supported X45Y45 exports.


def require(ok, message):
    if not ok:
        raise ValueError(message)


def _contour(points):
    require(len(points) >= 4 and points[0] == points[-1], "open or incomplete G36 contour")
    # The exporter makes holes by going out and back over the exact same cut-in.
    # Remove only paired, oppositely directed edges. Never repair arbitrary crossings.
    edges = Counter((a,b) for a,b in zip(points,points[1:]) if a != b)
    sides = [e for e in edges if e[::-1] not in edges]
    require(sides and max(edges.values()) == 1, "ambiguous/repeated G36 edges")
    require(Counter(a for a,b in sides) == Counter(b for a,b in sides)
            and len({a for a,b in sides}) == len(sides), "non-simple G36 contour")
    lines = MultiLineString(sides)
    require(lines.is_simple, "crossing G36 edges")
    shape = sh.build_area(lines)
    require(shape.geom_type == 'Polygon' and shape.area > 0 and shape.is_valid
            and math.isclose(shape.length, lines.length), "unsupported contour or cut-in")
    return shape


def read_regions(raw, *, allow_no_copper=False):
    """Accept only the observed exporter subset. Other cases require independent CAM review."""
    text = raw.decode("utf-8-sig")
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    params = [s for s in lines if '%' in s and not s.startswith("G04 ")]
    require(params.count('%FSLAX45Y45*%') == params.count('%MOMM*%') == 1 and
            all(s in ('%FSLAX45Y45*%', '%MOMM*%', '%LPD*%') or
                re.fullmatch(r'%ADD\d+[CROP],[0-9.X+-]+\*%', s) for s in params),
            "unsupported Gerber units, coordinates, polarity, aperture or transformation")
    start, end = 'G04 Copper Start*', 'G04 Copper End*'
    if allow_no_copper and start not in lines and end not in lines:
        require(lines[-1] == 'M02*' and lines.count('M02*') == 1 and
                not any(re.search(r'G(?:36|37|91)\*', s) for s in lines),
                "unsupported Gerber ordering, region or coordinate mode")
        return []
    require(lines.count(start) == lines.count(end) == 1, "missing or ambiguous Copper section")
    a,b = lines.index(start), lines.index(end)
    require(max(lines.index('%MOMM*%'),lines.index('%FSLAX45Y45*%')) < a < b and
            lines[-1] == 'M02*' and lines.count('M02*') == 1 and
            not any(re.search(r'G(?:36|37|91)\*', s) for s in lines[:a]+lines[b:]),
            "unsupported region ordering or coordinate mode")
    areas = []
    contour = None
    for s in lines[a+1:b]:
        if s == 'G36*':
            require(contour is None, 'nested G36')
            contour = []
        elif s == 'G37*':
            require(contour, 'empty or unmatched G37')
            areas.append(_contour(contour))
            contour = None
        elif contour is not None:
            m = re.fullmatch(r'G01X([+-]?\d{1,9})Y([+-]?\d{1,9})D0([12])\*', s)
            require(m, 'unsupported G36 command')
            x,y,draw = m.groups()
            if draw == '2' and contour:
                areas.append(_contour(contour))
                contour = []
            require(contour or draw == '2', 'G36 missing initial D02')
            contour.append((int(x)/100000, int(y)/100000))
        else:
            # Outlines, spokes and other linework are never counted as filled area.
            require(re.fullmatch(r'G54D\d+\*|G0[123]X[+-]?\d+Y[+-]?\d+(?:I[+-]?\d+J[+-]?\d+)?D0[12]\*', s),
                    'unknown command in Copper section')
    require(contour is None, 'unterminated G36')
    return areas


def read_tracks(raw):
    """Track section only, in integer X45 units. Ignore drawings in other sections."""
    lines = [s.strip() for s in raw.decode('utf-8-sig').splitlines() if s.strip()]
    start,end = 'G04 Track Start*','G04 Track End*'
    if start not in lines and end not in lines:
        return []
    require(lines.count(start)==lines.count(end)==1 and lines.index(start)<lines.index(end),
            'ambiguous Track section')
    apertures={}
    for s in lines[:lines.index(start)]:
        m=re.fullmatch(r'%ADD(\d+)C,(\d+(?:\.\d+)?)\*%',s)
        if m:
            require(m[1] not in apertures,'duplicate circular aperture')
            apertures[m[1]]=round(float(m[2])/UNIT)
    result=[]
    width=last=None
    for s in lines[lines.index(start)+1:lines.index(end)]:
        ap=re.fullmatch(r'G54D(\d+)\*',s)
        if ap:
            width=apertures.get(ap[1])
            require(width and width>0, 'unsupported track aperture')
            continue
        m=re.fullmatch(r'G01X([+-]?\d{1,9})Y([+-]?\d{1,9})D0([12])\*',s)
        require(m and width,'unsupported track command')
        point=(int(m[1]),int(m[2]))
        if m[3]=='1':
            require(last is not None and last!=point,'missing or degenerate track start')
            result.append((width,last,point))
        last=point
    return result


def _mm(xy):
    return tuple(x*MIL for x in xy)


def _terminal_holes(plane, pads, via_pts, net, endpoints, sizes, relief):
    """Only a bounded, enclosed clearance for this path's actual PTH terminal may be set aside."""
    if not relief:
        return [], []
    excluded, names = [], []
    for ring in plane.interiors:
        hole = Polygon(ring)
        inside = [(pin,pt) for pin,pt in pads if hole.covers(pt)]
        if len(inside) != 1 or any(hole.covers(pt) for pt in via_pts):
            continue
        pin, point = inside[0]
        size = sizes.get(pin.get('id'))
        if pin['net'] != net or pin['layer'] != 12 or not size:
            continue
        w,h = (s*MIL/2 for s in size)
        bounds = box(point.x-w,point.y-h,point.x+w,point.y+h)
        if not any(bounds.covers(q) and hole.contains(q) for q in endpoints):
            continue
        if not bounds.buffer(relief*MIL+UNIT,join_style="mitre").covers(hole):
            continue
        excluded.append(hole)
        names.append(pin['ref']+'.'+str(pin['number']))
    return excluded, names


def screen_paths(plane, policy, draw, sizes, vias, review):
    pads = [(pin,Point(_mm([pin['x'],pin['y']]))) for pin in draw['pads'] if pin['layer'] == 12]
    via_pts = [Point(_mm([v['x'],v['y']])) for v in vias]
    anchors = [p for p,v in zip(via_pts,vias) if v['net'] == policy['ground']]
    anchors.extend(pt for pin,pt in pads if pin['net'] == policy['ground'] and pin.get('id') in sizes)
    plated = [(pin,pt) for pin,pt in pads if pin.get('id') in sizes]
    parts = list(sh.get_parts(plane))
    by_pin = {pin['ref']+'.'+str(pin['number']):_mm([pin['x'],pin['y']]) for pin in draw['pads']}
    rows = []
    for net in policy['protect_return']:
        routes = [(i,t) for i,t in enumerate(draw['routes']) if t['net']==net]
        if not routes or any(t['layer']!=1 for _,t in routes) or any(v['net']==net for v in vias):
            review.append(f'{net}: no complete top-only protected path')
            continue
        for i,t in routes:
            xy = [by_pin[p] if isinstance(p,str) else _mm(p) for p in t['points']]
            band = LineString(xy).buffer((t['width']/2+policy['return_margin'])*MIL,quad_segs=32)
            gap = band.difference(plane)
            near = [p for p in parts if p.intersects(band)]
            exclusions,names = [],[]
            if len(near)!=1 or not any(near[0].contains(pt) for pt in anchors):
                review.append(f'{net} route {i}: no unique via/PTH-anchored reference region')
            if len(near)==1 and not gap.is_empty:
                exclusions,names = _terminal_holes(near[0],pads,via_pts,net,
                    (Point(xy[0]),Point(xy[-1])),sizes,policy['terminal_relief_mil'])
            rest = gap.difference(sh.union_all(exclusions))
            issues = []
            for q in sh.get_parts(rest):
                if q.area<=0:
                    continue
                issue = dict(area_mm2=q.area,bounds_mm=list(q.bounds))
                if via_pts:
                    j = min(range(len(vias)),key=lambda j:q.distance(via_pts[j]))
                    issue['nearest_via'] = dict(index=j,net=vias[j]['net'],center_mm=list(via_pts[j].coords[0]),
                                                center_to_gap_mm=q.distance(via_pts[j]))
                if plated:
                    pin,pt = min(plated,key=lambda item:q.distance(item[1]))
                    issue['nearest_pth'] = dict(pin=pin['ref']+'.'+str(pin['number']),net=pin['net'],
                                                center_to_gap_mm=q.distance(pt))
                issues.append(issue)
            if issues:
                review.append(f'{net} route {i}: {len(issues)} residual reference gap(s)')
            rows.append(dict(route=i,net=net,raw_gap_mm2=gap.area,terminal_cutouts=names,
                             residual_mm2=rest.area,gaps=issues))
    return rows


def _vertices(rings):
    # EPRU POURED uses 10 mil units. Arc endpoints are exact, intermediate
    # samples in a faceted Gerber arc are not assumed to be EPRU vertices.
    for ring in rings:
        i = 0
        while i < len(ring):
            if ring[i] == 'L':
                i += 1
            elif ring[i] == 'ARC':
                i += 2
            yield (ring[i]*MIL*10, ring[i+1]*MIL*10)
            i += 2


def _check_boundaries(ext, regions, rings, row, differences):
    num = sum(1+len(p.interiors) for p in regions)
    row.update(boundaries=num, saved_boundaries=len(rings))
    if num != len(rings):
        differences.append(ext+' boundary/hole count differs from saved fills')
    if not regions or not rings:
        return
    # Compare against individual outlines, not a merged plane that erases internal edges.
    boundaries = sh.union_all([p.boundary for p in regions])
    maximum = float(sh.distance(sh.points(list(_vertices(rings))), boundaries).max())
    row['max_saved_vertex_distance_mm'] = maximum
    if not maximum <= UNIT:
        differences.append(ext+' saved fill vertices missing on exported boundaries')
    if not any('ARC' in ring for ring in rings):
        # A notch can be added between two preserved corners. Compare in both
        # directions for all-straight source layers, including inner holes.
        source = MultiLineString([list(_vertices([ring])) for ring in rings])
        row['linear_boundary_match'] = bool(source.buffer(UNIT).covers(boundaries)
                                             and boundaries.buffer(UNIT).covers(source))
        if not row['linear_boundary_match']:
            differences.append(ext+' linear fill edges differ from saved boundaries')


def _layer_identity(raw, layer, four):
    labels = {1:'TopLayer',2:'BottomLayer',15:'InnerLayer1',16:'InnerLayer2'}
    order = ['1','15','16','2'] if four else ['1','2']
    for line in raw.decode('utf-8-sig').splitlines():
        if line.startswith('G04 Layer:'):
            require(line.strip() == 'G04 Layer: '+labels[layer]+'*', 'unexpected layer name')
        if line.startswith('G04 Layer Configs:'):
            actual = line.split(':',1)[1].strip().rstrip('*').split(',')
            require(actual[:len(order)] == order, 'unverified copper layer sequence')


def screen(files, layout, draw, expected, sizes, differences, review, *, saved_tracks=None, events=None,
           saved_rings=None, layer_types=None):
    """Compare positive copper layers. A projection cannot certify physical stack or return current."""
    policy = layout.get('reference_check')
    four = layout['layers'] == 4
    result = dict(scope='positive G36 contours and Track geometry, excluding strokes, flashes, spokes and drill',
                  layers={},protected_paths=[],stack_review_required=four,reference_check="not_requested")
    reference = 'G1' if four else 'GBL'
    if policy:
        result.update(reference_check='manual' if four else 'unverified', reference_layer=reference)
    outline = Polygon([_mm(x) for x in layout['outline']])
    sequence = [(1,'GTL'),(15,'G1'),(16,'G2'),(2,'GBL')] if four else [(1,'GTL'),(2,'GBL')]
    before = len(review), len(differences)
    candidate = None
    for layer,ext in sequence:
        sources = [v for k,v in files.items() if k.endswith('.'+ext)]
        if len(sources)!=1:
            if layer in (15,16) and any(k.endswith(('.GL'+ext[1:],'.GP'+ext[1:])) for k in files):
                review.append(ext+' unsupported layer naming/polarity')
            else:
                differences.append(ext+' missing or ambiguous copper file')
            continue
        try:
            raw = sources[0]
            if layer in (15,16):
                require((layer_types or {}).get(layer)=='SIGNAL',
                        'inner layer is not confirmed SIGNAL, review plane polarity and artwork')
            _layer_identity(raw,layer,four)
            planned = [p for p in layout['pours'] if p['layer']==layer]
            required = bool(not four or planned or expected.get(layer))
            regions = read_regions(raw,allow_no_copper=not required)
            if required and not regions:
                differences.append(ext+' no filled copper regions')
            plane = sh.union_all(regions)
            nets = {p['net'] for p in planned}
            bounds = [Polygon([_mm(x) for x in p['polygon']]).intersection(outline) for p in planned]
            if regions and (not bounds or not sh.union_all(bounds).buffer(UNIT).covers(plane)):
                differences.append(ext+' region outside planned copper or board')
            if any(plane.intersection(b).area <= 0 for b in bounds):
                differences.append(ext+' missing fill within planned copper')
            if len(regions) != expected.get(layer,0):
                review.append(ext+' G36 contour count differs from saved area fills')
            vias = [Point(_mm((v['x'],v['y']))) for v in layout.get('vias',[]) if v['net'] in nets]
            row = result['layers'][ext] = dict(layer_id=layer,regions=len(regions),area_mm2=plane.area,
                saved_regions=expected.get(layer,0),planned_nets=sorted(nets),
                via_centers_inside=sum(plane.contains(pt) for pt in vias),via_candidates=len(vias))
            if saved_rings is not None:
                _check_boundaries(ext,regions,saved_rings.get(layer,[]),row,differences)
            if saved_tracks is not None:
                tracks=read_tracks(raw)
                actual=events(('',layer,w,u,v) for w,u,v in tracks)
                def units(pt):
                    return tuple(round(k*2540) for k in pt)
                intended=events(('',layer,round(w*2540),units(u),units(v))
                                for _,side,w,u,v in saved_tracks if layer==side)
                row.update(track_segments=len(tracks),track_match=actual==intended)
                if actual!=intended:
                    differences.append(ext+' Track geometry/width differs from saved copper')
                if not tracks and not regions:
                    require(re.search(rb'(?m)^G01X[+-]?\d+Y[+-]?\d+D03\*\s*$',raw),
                            'no interpretable positive artwork')
            if ext == reference and policy:
                require(nets == {policy['ground']} and regions, 'missing, mixed or wrong reference net')
                candidate = plane
        except (ValueError,GEOSException) as exc:
            review.append(f'{ext} copper region review: {exc}')
    if policy:
        if candidate is None:
            review.append(reference+' reference plane unavailable for protected paths')
        else:
            clean = before == (len(review),len(differences))
            start = len(review)
            result['protected_paths'] = screen_paths(candidate,policy,draw,sizes,layout.get('vias',[]),review)
            result['reference_check'] = 'review' if len(review)>start else 'screened' if clean else 'unverified'
    return result

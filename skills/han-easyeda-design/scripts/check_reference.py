"""Screen trace projections against supplied filled copper, never electrical sign-off."""
import argparse
import json
import math
from pathlib import Path

from shapely import STRtree
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f'duplicate JSON key: {key!r}')
        obj[key] = value
    return obj


def name(x):
    require(isinstance(x, str) and x and x == x.strip(), 'expected nonempty name')
    return x


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def points(seq, minimum):
    require(isinstance(seq, list) and len(seq) >= minimum and
            all(isinstance(p, list) and len(p) == 2 and all(map(number, p)) for p in seq),
            'expected finite XY pairs')
    return seq


class ReferenceIndex:
    """Index connected polygon components, without inferring links via other layers."""
    def __init__(self, planes, anchors):
        self.parts = []
        self.count = {}
        for (layer, net), shape in planes.items():
            regions = getattr(shape, 'geoms', (shape,))
            self.count[layer, net] = len(regions)
            self.parts.extend((layer, net, poly) for poly in regions)
        self.tree = STRtree([poly for _, _, poly in self.parts])
        self.anchor_indices = {}
        self.anchored_planes = set()
        require(isinstance(anchors, list), 'anchors must be a list')
        for index, anchor in enumerate(anchors):
            layer, net = name(anchor['layer']), name(anchor['net'])
            p = Point(points([anchor['point']], 1)[0])
            hits = list(self.hits(layer, p))
            require(len(hits) == 1 and hits[0][1] == net and hits[0][2].contains(p),
                    f'anchor {index}: point must lie strictly inside unambiguous {layer}/{net} copper')
            self.anchor_indices.setdefault(hits[0][0], []).append(index)
            self.anchored_planes.add((layer, net))

    def hits(self, layer, geometry):
        for index in self.tree.query(geometry, predicate='intersects'):
            item_layer, net, region = self.parts[index]
            if item_layer == layer:
                yield index, net, region

    def annotate(self, row, trace, plane):
        layer, net = row['ref_layer'], row['ref_net']
        covered = row['status'] == 'projection_covered'
        footprint = trace if covered else trace.intersection(plane)
        overlaps = []
        component = None
        for index, other, region in self.hits(layer, footprint):
            if other == net:
                if covered and region.covers(trace):
                    component = index
                continue
            overlap = footprint.intersection(region)
            if overlap.area > 0:
                overlaps.append(dict(net=other, area_mm2=overlap.area, bounds_mm=overlap.bounds))
        if covered:
            count = self.count[layer, net]
            matches = self.anchor_indices.get(component, [])
            evidence = 'not_supplied'
            if (layer, net) in self.anchored_planes:
                evidence = 'same_component' if matches else 'different_component'
            row.update(component_count=count, same_layer_anchor=evidence, anchor_indices=matches)
            if count > 1 and not matches:
                row['status'] = 'review_island'
        if overlaps:
            row['overlaps'] = sorted(overlaps, key=lambda item: (item['net'], item['bounds_mm']))
            if covered:
                row['status'] = 'reference_overlap'


def check(data):
    require(data['unit'] == 'mm' and data['filled'] is True, 'require filled copper, mm')
    layers = data['layers']
    require(isinstance(layers, list) and len(layers) in (2, 4) and
            len(set(map(name, layers))) == len(layers), 'require two or four distinct layers')
    for key in ('copper', 'paths'):
        require(isinstance(data[key], list) and data[key], 'missing ' + key)
    copper = {}
    for p in data['copper']:
        layer, net = name(p['layer']), name(p['net'])
        require(layer in layers and isinstance(p['holes'], list), 'invalid copper layer or holes')
        shape = Polygon(points(p['polygon'], 3), [points(r, 3) for r in p['holes']])
        require(shape.is_valid and number(shape.area) and shape.area > 0, 'invalid polygon or holes')
        copper.setdefault((layer, net), []).append(shape)
    planes = {key: unary_union(polys) for key, polys in copper.items()}
    references = ReferenceIndex(planes, data.get('anchors', []))
    rows, changes, seen = [], [], set()
    for route in data['paths']:
        rid = name(route['id'])
        require(rid not in seen, 'duplicate path id')
        seen.add(rid)
        segments = route['segments']
        require(isinstance(segments, list) and segments, 'empty path')
        previous = None
        for index, s in enumerate(segments):
            layer, ref, net = (name(s[k]) for k in ('layer', 'ref_layer', 'ref_net'))
            require(layer in layers and ref in layers and layer != ref, 'invalid layer pair')
            xy, width = points(s['points'], 2), s['width']
            line = LineString(xy)
            require(number(line.length) and line.length > 0 and number(width) and width > 0,
                    'invalid trace')
            key = (layer, ref, net)
            if previous:
                require(previous[1] == xy[0], 'noncontiguous path')
                if previous[0] != key:
                    changes.append(dict(id=rid, at=xy[0], before=previous[0], after=key,
                                        status='review_return'))
            previous = key, xy[-1]
            row = dict(id=rid, segment=index, layer=layer, ref_layer=ref, ref_net=net)
            rows.append(row)
            plane = planes.get((ref, net))
            if plane is None:
                row['status'] = 'missing_reference'
                continue
            trace = line.buffer(width / 2, quad_segs=32)
            require(trace.is_valid and number(trace.area) and trace.area > 0,
                    'degenerate trace buffer')
            if plane.covers(trace):
                row['status'] = 'projection_covered'
            else:
                gap = trace.difference(plane)
                row.update(status='projection_gap', gap_area_mm2=gap.area,
                           gap_bounds_mm=gap.bounds, centerline_exposed_mm=line.difference(plane).length)
            references.annotate(row, trace, plane)
    return dict(segments=rows, transitions=changes, scope='projection_only',
                review_required=bool(changes) or any(r['status'] != 'projection_covered' for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    args = parser.parse_args()
    try:
        result = check(json.loads(args.input.read_text(encoding='utf-8-sig'),
                                  object_pairs_hook=unique_object))
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return int(result['review_required'])
    except (ValueError, KeyError, TypeError, OverflowError, OSError, GEOSException, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    raise SystemExit(main())

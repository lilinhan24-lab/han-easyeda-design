"""Generate orders, protect routed corridors and screen two-layer PCB trials.

Input lengths are mil. See references/route-trials.md for scope and JSON format.
No file writes, native library loading, execution of candidate code or EDA access.
"""
from collections import defaultdict
from math import isfinite
from pathlib import Path
import argparse
import json
import shapely as sh

if __package__:
    from .check_schematic import read_json
else:
    from check_schematic import read_json

MM = .0254


def _need(ok, message):
    if not ok:
        raise ValueError(message)


def _num(v, positive=False):
    _need(type(v) in (int, float) and isfinite(v) and (not positive or v > 0),
          f"invalid dimension {v!r}")
    return v


def _names(items):
    _need(isinstance(items, (tuple, list)) and
          all(isinstance(n, str) and n.strip() for n in items) and
          len(items) == len(set(items)), "expected unique nonempty names")
    return list(items)


def order_by_endpoints(tasks, expected, ordered):
    """Return [(net, source_id, destination_id)] in trial order, preserving directed pad IDs."""
    def keys(records):
        out = []
        for row in records:
            _need(isinstance(row,(list,tuple)) and len(row)==3 and
                  all(isinstance(v,str) and v.strip() for v in row) and row[1]!=row[2],
                  "need net and two distinct physical pin IDs")
            out.append(tuple(row))
        _need(out and len(set(out))==len(out), "empty or duplicate connection task")
        return out
    assigned, wanted, trial = map(keys,(tasks,expected,ordered))
    _need(set(assigned)==set(wanted)==set(trial), "missing or unexpected endpoint task")
    return trial


def trial_orders(names, critical=(), limit=8, *, failed=()):
    """Deduplicate prefix-preserving, failure-first, reverse and rotated trials."""
    names, head, failed = map(_names, (names, critical, failed))
    _need(names and type(limit) is int and limit > 0, "need names and positive integer limit")
    _need(set(head + failed) <= set(names), "unknown critical or failed net")
    tail = [n for n in names if n not in head]
    retry = [n for n in failed if n not in head] + [n for n in tail if n not in failed]
    out = []
    for k in range(max(1, len(tail))):
        for order in (retry, tail, retry[::-1], tail[::-1]):
            attempt = head + order[k:] + order[:k]
            if attempt not in out:
                out.append(attempt)
                if len(out) == limit:
                    return out
    return out


def _trace(row):
    net, layer, w, pts = row
    _need(isinstance(net, str) and net.strip() and type(layer) is int and layer in (1, 2),
          "invalid trace net or layer")
    _num(w, True)
    _need(len(pts) > 1, "trace needs at least two points")
    pairs = [(_num(x), _num(y)) for x, y in pts]
    _need(all(a != b for a, b in zip(pairs, pairs[1:])), "zero length segment")
    return net, layer, w, pairs


def corridors(routes, critical, *, wire_width, gap, via_diameter, margin=0):
    """Yield line obstacles (x1,y1,x2,y2,radius,mask,1) for an external grid solver."""
    wanted = set(_names(critical))
    wire, via = _num(wire_width, True), _num(via_diameter, True)
    _need(_num(gap) >= 0 and _num(margin) >= 0, "negative gap or margin")
    for row in routes:
        n, layer, w, pts = _trace(row)
        if n not in wanted:
            continue
        radius = w/2 + gap + margin
        for a, b in zip(pts, pts[1:]):
            yield (*a, *b, radius + wire/2, 3-layer, 1)
            yield (*a, *b, radius + via/2, 4, 1)


def _pads(pads):
    for id_, net, x, y, w, h, layer, kind in pads:
        _need(isinstance(id_, str) and id_.strip() and isinstance(net, str)
              and (not net or net.strip()) and type(layer) is int and layer in (1, 2, 12),
              "invalid pad or layer")
        _num(x), _num(y), _num(w, True), _num(h, True)
        if kind == "RECT":
            area = sh.box(x-w/2, y-h/2, x+w/2, y+h/2)
        else:
            _need(kind == "OVAL" or (kind == "ELLIPSE" and w == h), "unsupported pad shape")
            dx, dy = max(0, w-h)/2, max(0, h-w)/2
            core = sh.Point(x,y) if w == h else sh.LineString([(x-dx,y-dy), (x+dx,y+dy)])
            area = core.buffer(min(w,h)/2, quad_segs=32)
        yield (id_, net, 3 if layer == 12 else layer, area)


def _track_zones(zones):
    """Explicit flat polygons, not raw editor regions. No inference from no-pour rules."""
    _need(isinstance(zones,(list,tuple)), "expected track keepout list")
    seen = set()
    parsed = []
    for z in zones:
        _need(isinstance(z,dict) and set(z)=={"id","layer","points","margin"},
              "expected id, layer, points and margin for a track keepout")
        name, layer = z["id"], z["layer"]
        _need(_names([name]) and name not in seen, "duplicate keepout ID")
        seen.add(name)
        _need(type(layer) is int and layer in (1,2) and _num(z["margin"])>=0,
              "invalid keepout layer or margin")
        _need(isinstance(z["points"],(list,tuple)) and len(z["points"])>=3,
              "need polygon vertices")
        shape = sh.Polygon([(_num(x),_num(y)) for x,y in z["points"]])
        _need(shape.is_valid and shape.area>0,"invalid keepout polygon")
        parsed.append((name,layer,shape,z["margin"]))
    return parsed


def _screen(name, candidate, pads, reference, critical, gap, widths, zones):
    routes, vias = candidate["R"], candidate["V"]
    for key in ("R", "V", "issues", "fails"):
        _need(isinstance(candidate[key], (tuple, list)), "missing list "+key)
    nets = {p[1] for p in pads if p[1]}
    objects = list(pads)
    critical_traces = defaultdict(list)
    narrow = set()
    hits = []
    length = bottom = 0
    bends = 0
    for i, row in enumerate(routes):
        n, layer, w, pts = _trace(row)
        _need(n in nets, "trace on unknown net "+n)
        if w < widths.get(n, 0):
            narrow.add(n)
        line = sh.LineString(pts)
        for tag,side,shape,margin in zones:
            if layer == side and line.distance(shape) <= w/2+margin+1e-8:
                hits.append(dict(region=tag,net=n,layer=layer,trace=i))
        area = line.buffer(w/2, quad_segs=32)
        objects.append((f"trace[{i}]",n,layer,area))
        length += line.length
        if layer == 2:
            bottom += line.length
        for (a,b),(x,y),(u,v) in zip(pts,pts[1:],pts[2:]):
            if abs((x-a)*(v-y)-(y-b)*(u-x)) > 1e-7 or (x-a)*(u-x)+(y-b)*(v-y)<0:
                bends += 1
        if n in critical:
            critical_traces[n, layer].append(area)
    for i, (n,x,y,d,h) in enumerate(vias):
        _need(n in nets and _num(d, True) > _num(h, True), "invalid via or unknown net")
        objects.append((f"via[{i}]",n,3,sh.Point(_num(x),_num(y)).buffer(d/2,quad_segs=32)))

    # Each through pad or via joins both layers. Repeated pad numbers are distinct objects.
    geom = [o[3] for o in objects]
    tree = sh.STRtree(geom)
    parent = list(range(len(objects)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    clearances = []
    indices = tree.query(geom, predicate="dwithin", distance=gap)
    for i,j in zip(*indices.tolist()):
        if i <= j:
            continue
        a,n,l,ga = objects[i]
        b,m,k,gb = objects[j]
        if not (l & k):
            continue
        if n and m == n:
            if ga.intersects(gb) and ga.intersection(gb).area > 0:
                parent[find(i)] = find(j)
        else:
            distance = ga.distance(gb)
            # Existing pad-to-pad clearance differs for fine pitch packages.
            if distance == 0 or (i >= len(pads) and distance < gap-1e-7):
                clearances.append([a,b,round(distance,5)])
    groups = defaultdict(lambda:defaultdict(list))
    for i,(pin,n,_,_) in enumerate(objects):
        if n and n != reference:
            group = groups[n][find(i)]
            if i < len(pads):
                group.append(pin)
    opens = {n:list(parts.values()) for n,parts in groups.items() if len(parts)>1}

    # Predict overlap with voids on the opposing plane, including the trace's
    # own antipads. No assumptions about actual poured islands or reliefs.
    risks = dict.fromkeys(critical,0.0)
    for (n,layer), copper in critical_traces.items():
        path = sh.union_all(copper)
        ob = [geom[i] for i in tree.query(path,predicate="dwithin",distance=gap)
              if objects[i][1]!=reference and objects[i][2] & (3-layer)]
        if ob:
            holes = sh.union_all(sh.buffer(ob,gap,quad_segs=16))
            risks[n] += path.intersection(holes).area * MM**2
    missing = sorted(set(critical) - {n for n,l in critical_traces})
    eligible = not (hits or opens or narrow or clearances or missing or candidate["fails"] or candidate["issues"])
    return dict(name=name,eligible=eligible,track_keepout_hits=hits,opens=opens,narrow=sorted(narrow),missing=missing,
                issues=len(candidate["issues"]),fails=len(candidate["fails"]),clearance_errors=clearances,
                critical_mm2=risks,critical_vias=sum(v[0] in critical for v in vias),
                signal_vias=sum(v[0]!=reference for v in vias),total_vias=len(vias),
                length_mm=length*MM,bottom_mm=bottom*MM,bends=bends)


def rank(pads, candidates, *, critical=(), reference="GND", gap, min_widths=None,
         track_keepouts=(), visual_nets=None):
    """Choose an offline trial using explicit constraints before geometric preferences."""
    _need(isinstance(candidates,dict) and candidates and _num(gap)>=0,"invalid candidates or gap")
    _names(list(candidates))
    raw_pads = list(pads)
    pads = list(_pads(raw_pads))
    nets = {n for _,n,_,_ in pads if n}
    critical = _names(critical)
    widths = {} if min_widths is None else min_widths
    _need(isinstance(widths,dict) and set(widths)<=nets and all(_num(w,True) for w in widths.values()),
          "invalid minimum widths")
    _need(reference in nets and set(critical)<=nets-{reference}, "unknown or conflicting reference or critical net")
    zones = _track_zones(track_keepouts)
    rows = [_screen(k,v,pads,reference,critical,gap,widths,zones) for k,v in candidates.items()]
    if visual_nets is not None:
        if __package__:
            from .route_alignment import visual_key
            from .route_style import analyze
        else:
            from route_alignment import visual_key
            from route_style import analyze
        order=visual_key(visual_nets)
        _need(set(visual_nets)<=nets-{reference},"unknown or reference visual net")
        for row in rows:
            if row["eligible"]:
                board=candidates[row["name"]]
                row["visual_order"]=order(board,analyze(board,raw_pads)["total"])
    def key(row):
        if visual_nets is not None:
            # Stable sort preserves the input order of visually tied candidates.
            return (not row["eligible"],round(sum(row["critical_mm2"].values()),6),
                    row.get("visual_order",()))
        return (not row['eligible'], round(sum(row["critical_mm2"].values()),6),
                row["critical_vias"], row["signal_vias"], row["bottom_mm"],
                row["length_mm"], row["bends"], row["name"])
    rows.sort(key=key)
    return dict(best=rows[0]["name"] if rows[0]["eligible"] else None, rows=rows,
                reference_deferred=reference,gap_mil=gap,min_widths_mil=widths,
                track_keepout_ids=[z[0] for z in zones],
                scope="two-layer geometry candidates only; reference connectivity, drills, rules and DRC deferred")



def _compact(points):
    """Remove redundant points, rejecting turns sharper than 45 degrees."""
    result, last = [], None
    for pt in points:
        if result and result[-1] == pt:
            continue
        if result:
            dx,dy = pt[0]-result[-1][0],pt[1]-result[-1][1]
            if min(abs(dx),abs(dy),abs(abs(dx)-abs(dy)))>1e-7:
                return
            vec = tuple(0 if abs(x)<1e-7 else 1 if x>0 else -1 for x in (dx,dy))
            if last:
                if sum(a*b for a,b in zip(last,vec)) <= 0:
                    return
                if vec == last:
                    result.pop()
            last = vec
        result.append(pt)
    return result if len(result)>=2 else None


def _shortcuts(pts):
    """Replace a subpath by a straight segment or either 45-degree dogleg."""
    length = sh.LineString(pts).length
    proposals = {}
    for start in range(len(pts)-2):
        for end in range(start+2,len(pts)):
            a,b = pts[start],pts[end]
            dx,dy = b[0]-a[0],b[1]-a[1]
            run = min(abs(dx),abs(dy))
            u,v = run if dx>0 else -run, run if dy>0 else -run
            for corner in [(a[0]+u,a[1]+v),(b[0]-u,b[1]-v)]:
                path = _compact(pts[:start+1]+[corner]+pts[end:])
                if path and len(path)<=len(pts):
                    geom = sh.LineString(path)
                    if (geom.length < length-1e-6 or (len(path)<len(pts) and geom.length<=length+1e-7)) and geom.is_simple:
                        proposals[tuple(path)] = geom.length
    return sorted(proposals,key=lambda p:(proposals[p],len(p),p))


def tighten(pads, candidate, *, editable, critical, reference="GND", gap,
            min_widths=None, keepouts, holes, outline, edge, track_keepouts=()):
    """Shorten eligible point-to-point traces. Return a new candidate or the original copy.

    Never changes layers, widths, endpoints, pads, vias or any unlisted net.
    Rectangular keepouts and circular no-copper zones apply to both sides.
    """
    from copy import deepcopy
    editable = _names(editable)
    options = dict(critical=critical,reference=reference,gap=gap,min_widths=min_widths,
                   track_keepouts=track_keepouts)
    before = rank(pads,{"trial":candidate},**options)["rows"][0]
    _need(before["eligible"], "resolve hard violations and opens before shortening")
    _need(set(editable) <= {p[1] for p in pads} - {reference, *critical}, "critical, reference or unknown edit")
    border = sh.Polygon([(_num(x),_num(y)) for x,y in outline])
    _need(border.is_valid and border.area>0 and _num(edge)>=0, "invalid board or edge")
    allowed = border.buffer(-edge)
    _need(not allowed.is_empty, "empty usable board")
    zones = []
    for x,y,u,v in keepouts:
        _need(_num(x)<_num(u) and _num(y)<_num(v), "invalid rectangular keepout")
        zones.append(sh.box(x,y,u,v))
    circles = [(sh.Point(_num(x),_num(y)),_num(r,True)) for x,y,r in holes]
    new = deepcopy(candidate)
    routes = new["R"] = list(new["R"])
    objects = list(_pads(pads))
    layers = []
    for i,r in enumerate(routes):
        net,l,w,pts = _trace(r)
        line = sh.LineString(pts)
        objects.append((i,net,l,line.buffer(w/2,quad_segs=32)))
        layers.append((net,l,w,pts,line))
    for n,x,y,d,h in new["V"]:
        objects.append((None,n,3,sh.Point(x,y).buffer(d/2,quad_segs=32)))
    protected = {l:sh.union_all([g for _,n,k,g in objects if n in critical and k == 3-l])
                 for l in (1,2)}
    changes = []
    for i,(n,l,w,pts,line) in enumerate(layers):
        if n not in editable or not line.is_simple or len(pts)<3 or sum(p[1]==n for p in pads)!=2:
            continue
        old = objects[len(pads)+i][3]
        ends = (sh.Point(pts[0]),sh.Point(pts[-1]))
        # Reject T branches. For joined stubs only allow shared endpoints, keeping
        # the local tangent. This also avoids creating acute angles across rows.
        contacts, others, blocked = [], [], False
        for key,m,k,g in objects:
            if key == i:
                continue
            if not (k & l):
                continue
            if m != n or not old.intersects(g):
                others.append(g)
                continue
            which = [j for j,p in enumerate(ends) if g.covers(p)]
            if len(which)!=1:
                blocked=True
                break
            j=which[0]
            if type(key) is int:
                other = layers[key][3]
                if (pts[-j] not in (other[0],other[-1]) or
                    not line.intersection(layers[key][4]).equals(ends[j])):
                    blocked=True
                    break
                radius = (w+layers[key][2])*2
                if not ends[j].buffer(radius).covers(g.intersection(old)):
                    blocked=True
                    break
            contacts.append((j,g,key))
        if blocked or {j for j,g,key in contacts}!={0,1}:
            continue
        tree = sh.STRtree(others)
        for path in _shortcuts(pts):
            # Retain pad/trace approach directions, even for two-pin nets.
            locked = {j for j,_,key in contacts if key is not None}
            if any(abs((path[k][0]-a[0])*(pts[k][1]-a[1])-(path[k][1]-a[1])*(pts[k][0]-a[0]))>1e-6
                   or sum((x-z)*(y-z) for x,y,z in zip(path[k],pts[k],a))<=0
                   for j,(k,a) in enumerate(((1,pts[0]),(-2,pts[-1]))) if j in locked):
                continue
            center = sh.LineString(path)
            geom = center.buffer(w/2,quad_segs=32)
            if not allowed.covers(geom) or any(geom.intersects(z) for z in zones):
                continue
            if any(center.distance(p)<=r+w/2 for p,r in circles):
                continue
            if len(tree.query(geom,predicate="dwithin",distance=gap)):
                continue
            if any(type(key) is int and
                   (not center.intersection(layers[key][4]).equals(ends[j]) or
                    not ends[j].buffer((w+layers[key][2])*2).covers(g.intersection(geom)))
                   for j,g,key in contacts):
                continue
            if (not protected[l].is_empty and
                geom.buffer(gap).difference(old.buffer(gap)).intersection(protected[l]).area>1e-7):
                continue
            routes[i] = [n,l,w,[list(p) for p in path]]
            layers[i] = (n,l,w,list(path),center)
            objects[len(pads)+i] = (i,n,l,geom)
            changes.append(dict(index=i,net=n,saved_mm=round((line.length-center.length)*MM,9),
                                fewer_bends=len(pts)-len(path)))
            break
    after = rank(pads,{"trial":new},**options)["rows"][0]
    accepted = bool(changes) and after["eligible"] and (after["length_mm"]<before["length_mm"]-1e-9 or
               (after["length_mm"]<=before["length_mm"]+1e-9 and after["bends"]<before["bends"])) and all(
        after["critical_mm2"][n] <= before["critical_mm2"][n]+1e-8 for n in critical)
    return dict(candidate=new if accepted else deepcopy(candidate),accepted=accepted,before=before,
                after=after if accepted else before,changes=changes if accepted else [],
                rejected_trial=after if changes and not accepted else None)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('pads',type=Path)
    p.add_argument('trials',type=Path,nargs='+')
    p.add_argument('--gap',type=float,required=True,help="mil")
    p.add_argument('--reference',default='GND')
    p.add_argument('--critical',action='append',default=[])
    p.add_argument('--visual-net',action='append',help="repeat for a compatible group of ordinary signals")
    p.add_argument('--widths',type=Path,help="JSON object of minimum mil widths per net")
    p.add_argument("--track-keepouts",type=Path,help="layer-specific forbidden track polygons in mil")
    args=p.parse_args()
    try:
        files, hashes = {}, {}
        for path in [args.pads,*args.trials]+[v for v in (args.widths,args.track_keepouts) if v]:
            _need(path.name not in files, "duplicate filename "+path.name)
            files[path.name],hashes[path.name] = read_json(path)
        result = rank(files[args.pads.name],{t.name:files[t.name] for t in args.trials},
                      critical=args.critical,reference=args.reference,gap=args.gap,
                      visual_nets=args.visual_net,
                      track_keepouts=files[args.track_keepouts.name] if args.track_keepouts else (),
                      min_widths=files[args.widths.name] if args.widths else None)
        result['input_sha256']=hashes
        print(json.dumps(result,allow_nan=False,ensure_ascii=False,indent=2))
        return 0 if result["best"] is not None else 1
    except (OSError,ValueError,OverflowError,KeyError,TypeError,sh.errors.GEOSException) as exc:
        print(json.dumps(dict(status="invalid",reason=str(exc)),ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

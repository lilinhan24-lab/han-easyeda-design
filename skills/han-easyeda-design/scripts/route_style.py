"""Read-only PCB centerline style comparison. Mil inputs. See route-style.md."""
import argparse
from collections import Counter, defaultdict
from math import atan2, degrees, dist, hypot, isfinite, sqrt
import json
from pathlib import Path
import sys

import shapely as sh
from shapely.affinity import rotate

if __package__:
    from .check_schematic import read_json, require
else:
    from check_schematic import read_json, require

MM = .0254
EPS = 1e-6


def number(n):
    require(type(n) in (int, float) and isfinite(n), f"invalid number {n!r}")
    return n


def positive(n):
    require(number(n) > 0, f"positive dimension required: {n!r}")
    return n


def name(n):
    require(isinstance(n, str) and n.strip(), "missing net")
    return n


def xy(x, y):
    return round(number(x), 6), round(number(y), 6)


def items(v):
    require(isinstance(v, (list, tuple)), "expected a list")
    return v


def parse(doc, pads):
    require(isinstance(doc, dict), "document must be an object")
    routes, vias, anchors = defaultdict(list), defaultdict(list), defaultdict(list)
    nets = set()
    through = 0
    live = "lines" in doc
    require(live != ("R" in doc), "expected either lines/vs or R/V")
    if live:
        require(isinstance(doc["pins"], dict) and doc["pins"], "need PCB pin readback")
        rawpads = []
        for p in doc["pins"].values():
            _, n, x, y, l, a, spec = p[:7]
            kind, w, h = spec[:3]
            rawpads.append((n,x,y,l,a,kind,w,h))
        rows = ((n,l,w,[(x,y),(u,v)]) for n,l,x,y,u,v,w,_ in items(doc["lines"]))
        holes = ((n,x,y,d,h) for n,x,y,d,h,_ in items(doc["vs"]))
    else:
        require(items(pads), "supply candidate pad geometry with --pads")
        rawpads = [(n,x,y,l,0,k,w,h) for _,n,x,y,w,h,l,k in pads]
        rows, holes = items(doc["R"]), items(doc["V"])
    for n,x,y,l,angle,kind,w,h in rawpads:
        require(type(l) is int and l in (1,2,12), "unsupported pad layer")
        require(kind in ("RECT","OVAL","ELLIPSE"), "unknown pad shape")
        positive(w),positive(h),number(angle)
        x,y = xy(x,y)
        if n in (None,""):
            continue
        name(n)
        # Some editor through-pad tuples mix units. Mask a conservative area.
        if live and l == 12:
            w = h = max(w,h)
            through += 1
        mask = rotate(sh.box(x-w/2,y-h/2,x+w/2,y+h/2), angle, origin=(x,y))
        for layer in ((1,2) if l == 12 else (l,)):
            anchors[n,layer].append((mask, "pad", (x,y), None))
        nets.add(n)
    for i,(n,x,y,d,h) in enumerate(holes):
        require(name(n) in nets and positive(d)>positive(h), "unknown net or invalid via")
        c = xy(x,y)
        vias[n].append(c)
        mask = sh.Point(c).buffer(d/2)
        for l in (1,2):
            anchors[n,l].append((mask, "via", c, i))
    for n,l,w,pts in rows:
        require(name(n) in nets and type(l) is int and l in (1,2), "unknown net or layer")
        require(len(items(pts))>=2, "missing line")
        coords = [xy(*p) for p in pts]
        for a,b in zip(coords,coords[1:]):
            require(a != b, "zero length segment")
            routes[n,l].append((sh.LineString((a,b)),positive(w)))
    require(routes, "no tracks")
    return routes, vias, anchors, through


def layer_graph(rows, anchors):
    """Node centerline crossings. Protect pads, vias, width changes and offset joins."""
    lines = [g for g,w in rows]
    source = sh.STRtree(lines)
    amask = sh.STRtree([m[0] for m in anchors])
    links, stops = defaultdict(dict), defaultdict(set)
    # Offset endpoint into thick same-net line, including a T without an exact node.
    ends = defaultdict(int)
    for g,w in rows:
        for v in g.coords:
            ends[v] += 1
    terminals = [sh.Point(v) for v, degree in ends.items() if degree == 1]
    termtree = sh.STRtree(terminals)
    for part in sh.get_parts(sh.union_all(lines)):
        pts = list(part.coords)
        for a,b in zip(pts, pts[1:]):
            g = sh.LineString([a,b])
            mid = g.interpolate(.5, normalized=True)
            w = max(rows[i][1] for i in source.query(mid,predicate="dwithin",distance=EPS))
            a,b = xy(*a), xy(*b)
            if a == b:
                continue
            nodes = {a,b}
            def project(pt):
                return xy(*g.interpolate(g.project(pt)).coords[0])
            for i in amask.query(g,predicate="dwithin",distance=w/2+EPS):
                mask,kind,center,idx = anchors[i]
                p = project(sh.Point(center))
                nodes.add(p)
                stops[p].add((kind,idx))
                for q in (a,b):
                    if mask.distance(sh.Point(q)) <= EPS:
                        stops[q].add((kind,idx))
            for i in termtree.query(g,predicate="dwithin",distance=w/2+EPS):
                p = project(terminals[i])
                if dist(p,terminals[i].coords[0]) > EPS:
                    nodes.add(p)
                    stops[p].add(("offset",None))
            run = sorted(nodes, key=lambda p:dist(a,p))
            for p,q in zip(run,run[1:]):
                links[p][q] = links[q][p] = w
    for p,adj in links.items():
        if len(adj)!=2 or len(set(adj.values()))!=1:
            stops[p].add(("boundary",None))
    return links,stops


def bend(a,b,c):
    x,y,u,v = b[0]-a[0],b[1]-a[1],c[0]-b[0],c[1]-b[1]
    return degrees(atan2(x*v-y*u,x*u+y*v))


def paths(links,stops):
    # Deterministic traversal. A pure ring is reported separately.
    seen = set()
    for start in sorted(links,key=lambda p:(not stops[p],p)):
        for q in sorted(links[start]):
            if (start,q) in seen:
                continue
            chain = [start]
            while True:
                prev = chain[-1]
                seen.update(((prev,q),(q,prev)))
                chain.append(q)
                if stops[q] or q == start:
                    break
                q, = (v for v in links[q] if v != prev)
            yield chain


def analyze(doc, pads=None, *, short_mil=10, hop_mil=100, detour_ratio=1.4):
    positive(short_mil),positive(hop_mil)
    require(number(detour_ratio)>1, "detour_ratio must exceed 1")
    routes, vias, anchors, masked = parse(doc,pads)
    stats, flags, exits, hops = {}, [], Counter(), []
    pairs = defaultdict(set)
    for n in sorted(set(vias)|{n for n,l in routes}):
        stats[n] = dict(length_mm=0.,vias=len(vias[n]),turns=0,sharp_turns=0,
                        short_links=0,short_zigzags=0,short_hops=0,parallel_via_pairs=0,detours=0,closed_chains=0)
    for (n,l),rows in sorted(routes.items()):
        s = stats[n]
        s["length_mm"] += sum(g.length for g,w in rows)*MM
        links,stops = layer_graph(rows,anchors[n,l])
        for p,markers in stops.items():
            for kind,idx in markers:
                if kind=="via":
                    exits[idx,l] += sum((kind,idx) not in stops.get(q,()) for q in links[p])
        def onevia(p):
            ids = [i for key,i in stops[p] if key=="via"]
            return ids[0] if len(ids)==1 and not any(key in ("pad","offset") for key,i in stops[p]) else None
        for chain in paths(links,stops):
            a,b = chain[0],chain[-1]
            if a==b:
                s["closed_chains"] += 1
                flags.append(dict(net=n,layer=l,kind="closed_chain",at=a))
                continue
            turns = [(p,angle) for x,p,y in zip(chain,chain[1:],chain[2:])
                     if abs(angle:=bend(x,p,y))>1e-4]
            s["turns"] += len(turns)
            for p,angle in turns:
                if abs(angle)>45.0001:
                    s["sharp_turns"] += 1
                    flags.append(dict(net=n,layer=l,kind="over_45",at=p,degrees=round(abs(angle),4)))
            for (p,u),(q,v) in zip(turns,turns[1:]):
                d = dist(p,q)
                if d<=short_mil+EPS:
                    s["short_links"] += 1
                    s["short_zigzags"] += int(u*v<0)
                    flags.append(dict(net=n,layer=l,kind="short_link",start=p,end=q,
                                      length_mil=round(d,4),opposite=u*v<0))
            length = sum(dist(p,q) for p,q in zip(chain,chain[1:]))
            dx,dy = sorted((abs(b[0]-a[0]),abs(b[1]-a[1])))
            ideal = dy+(sqrt(2)-1)*dx
            if length >= ideal*detour_ratio:
                s["detours"] += 1
                flags.append(dict(net=n,layer=l,kind="detour",start=a,end=b,
                                  ratio=round(length/ideal,4),excess_mm=round((length-ideal)*MM,5)))
            i,j = onevia(a),onevia(b)
            if i is not None and j is not None and i!=j:
                pairs[tuple(sorted((i,j)))].add(l)
                if length<=hop_mil+EPS:
                    hops.append((n,l,a,b,i,j,length))
    noted=set()
    for n,l,a,b,i,j,length in hops:
        key=tuple(sorted((i,j)))
        if len(pairs[key])==2:
            # Parallel power/ground transfer can deliberately duplicate both paths.
            if key not in noted:
                stats[n]["parallel_via_pairs"] += 1
                flags.append(dict(net=n,kind="parallel_vias",start=a,end=b))
                noted.add(key)
        elif all(exits[k,side]==1 for k in key for side in (1,2)):
            stats[n]["short_hops"] += 1
            flags.append(dict(net=n,layer=l,kind="via_pair",start=a,end=b,length_mil=round(length,4)))
    totals = {k:sum(s[k] for s in stats.values()) for k in next(iter(stats.values()))}
    for s in [totals,*stats.values()]:
        s["length_mm"] = round(s["length_mm"],6)
    return dict(total=totals,nets=stats,flags=flags,conservative_through_masks=masked)


def compare(before,after):
    def diff(a,b):
        return {k:round(b[k]-a[k],6) for k in a}
    a,b = before["nets"],after["nets"]
    return dict(total=diff(before["total"],after["total"]),
                added=sorted(b.keys()-a.keys()),removed=sorted(a.keys()-b.keys()),
                nets={n:diff(a[n],b[n]) for n in sorted(a.keys()&b.keys())})


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("before",type=Path)
    p.add_argument("after",type=Path,nargs="?")
    p.add_argument("--pads",type=Path,help="candidate pads in board coordinates, shared for R/V")
    p.add_argument("--after-pads",type=Path,help="alternative candidate pads for the second input")
    p.add_argument("--short-mil",type=float,default=10)
    p.add_argument("--hop-mil",type=float,default=100)
    p.add_argument("--detour-ratio",type=float,default=1.4)
    a=p.parse_args(argv)
    thresholds=dict(short_mil=a.short_mil,hop_mil=a.hop_mil,detour_ratio=a.detour_ratio)
    out=dict(screen_only=True,coordinates="mil",thresholds=thresholds)
    try:
        for key,path,padpath in (("before",a.before,a.pads),("after",a.after,a.after_pads or a.pads)):
            if path is None:
                continue
            doc,digest=read_json(path)
            pads,phash=read_json(padpath) if padpath and "R" in doc else (None,None)
            out[key]=analyze(doc,pads,**thresholds)
            out[key].update(sha256=digest,pads_sha256=phash)
        if a.after:
            out["delta"]=compare(out["before"],out["after"])
        print(json.dumps(out,ensure_ascii=False,allow_nan=False,indent=2))
        return 0
    except (OSError,ValueError,TypeError,KeyError,IndexError,sh.errors.GEOSException) as exc:
        print(f"route_style: {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())


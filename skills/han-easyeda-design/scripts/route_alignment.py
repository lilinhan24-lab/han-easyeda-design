"""2-layer centerline alignment screen, mil in, mm out. See route-alignment.md."""
import argparse
from collections import defaultdict
from itertools import groupby
import json
from math import gcd, hypot
from pathlib import Path
from statistics import median

if __package__:
    from .check_schematic import read_json, require
    from .route_style import MM, items, name, positive, xy
else:
    from check_schematic import read_json, require
    from route_style import MM, items, name, positive, xy


SCALE = 10**6


def _grid(p):
    return tuple(round(t*SCALE) for t in xy(*p))


def _union(intervals):
    """Union unordered intervals, including touching or reversed runs after normalization."""
    end = None
    for a,b in sorted(intervals):
        if end is None or a > end:
            if end is not None:
                yield start,end
            start,end = a,b
        elif b > end:
            end = b
    if end is not None:
        yield start,end


def _runs(data):
    """Merge collinear centerlines. No pad subtraction or clipping to copper width."""
    require(isinstance(data,dict) and (("R" in data) != ("lines" in data)),
            "supply one R or lines array")
    if "lines" in data:
        rows = ((n,l,w,[(x,y),(u,v)]) for n,l,x,y,u,v,w,_ in items(data["lines"]))
    else:
        rows = items(data["R"])
    keys = defaultdict(list)
    for n,l,w,pts in rows:
        require(type(l) is int and l in (1,2), "unsupported track layer")
        name(n),positive(w)
        require(len(items(pts))>=2, "missing line")
        points = [_grid(p) for p in pts]
        for p,q in zip(points,points[1:]):
            (x,y),(u,v)=sorted((p,q))
            dx,dy=u-x,v-y
            scale=gcd(dx,dy)
            require(scale,"zero length segment")
            a,b=dx//scale,dy//scale
            # Canonical direction (a,b), line constant a*y-b*x, project onto x or y.
            keys[n,l,a,b,a*y-b*x].append((x,u) if a else (y,v))
    require(keys,"no tracks")
    for (n,l,a,b,c),spans in sorted(keys.items()):
        for s,t in _union(spans):
            if a:
                y,z=(c+b*s)//a,(c+b*t)//a
                p,q=(s,y),(t,z)
                kind="H" if not b else "D" if a==abs(b) else "other"
            else:
                p,q=(-c,s),(-c,t)
                kind="V"
            yield n,l,kind,c,s,t,hypot(q[0]-p[0],q[1]-p[1])/SCALE,p,q


def _measure(rows, long_mil, pitch_mil, overlap_mil):
    lengths=defaultdict(float)
    lanes=[]
    long=[]
    setbacks=[]
    for n,l,k,c,s,t,size,p,q in rows:
        lengths[k]+=size
        if k=="D":
            setbacks.append((t-s)/SCALE)
        if k=="D" and size>=long_mil:
            long.append(dict(net=n,layer=l,start_mil=[v/SCALE for v in p],
                             end_mil=[v/SCALE for v in q],length_mm=round(size*MM,6)))
        elif k in ("H","V"):
            lanes.append((l,k,c,s,t,n))
    long.sort(key=lambda d:-d["length_mm"])
    covered=0
    # A central trace with neighbors on both sides contributes once on each
    # covered interval, irrespective of their count. Do not count same-net peers.
    for _,batch in groupby(sorted(lanes),lambda x:x[:2]):
        batch=list(batch)
        spans=[[] for row in batch]
        for i,(_,_,c,s,t,n) in enumerate(batch):
            for j in range(i+1,len(batch)):
                _,_,d,a,b,m=batch[j]
                if d-c>pitch_mil*SCALE:
                    break
                if c==d or m==n:
                    continue
                lo,hi=max(s,a),min(t,b)
                if hi-lo>=overlap_mil*SCALE:
                    spans[i].append((lo,hi))
                    spans[j].append((lo,hi))
        covered+=sum(b-a for coverage in spans for a,b in _union(coverage))
    total=sum(lengths.values())
    axis=lengths["H"]+lengths["V"]
    parallel=covered/SCALE
    mm=lambda value:round(value*MM,6)
    center=median(setbacks) if setbacks else None
    spread=median(abs(s-center) for s in setbacks) if setbacks else None
    return dict(length_mm=mm(total),horizontal_mm=mm(lengths["H"]),
                vertical_mm=mm(lengths["V"]),axis_mm=mm(axis),
                axis_pct=round(100*axis/total,4) if total else None,
                diag_mm=mm(lengths["D"]),other_mm=mm(lengths["other"]),
                median_setback_mil=round(center,6) if setbacks else None,
                setback_mad_mil=round(spread,6) if setbacks else None,
                long_diag_count=len(long),
                long_diag_mm=mm(sum(r[6] for r in rows if r[2]=="D" and r[6]>=long_mil)),
                parallel_mm=mm(parallel),
                parallel_axis_pct=round(100*parallel/axis,4) if axis else None),long


def analyze(data, groups=None, *, long_mil=100, pitch_mil=40, overlap_mil=100):
    """Screen R or editor lines. Groups map labels to distinct routed net names."""
    return _report(list(_runs(data)),groups,long_mil,pitch_mil,overlap_mil)


def _report(rows,groups,long_mil,pitch_mil,overlap_mil):
    thresholds=tuple(positive(v) for v in (long_mil,pitch_mil,overlap_mil))
    total,long=_measure(rows,*thresholds)
    nets={r[0] for r in rows}
    if groups is None:
        groups={}
    require(isinstance(groups,dict),"groups must map labels to net lists")
    def metrics(subset):
        return _measure(list(subset),*thresholds)[0]
    stats={}
    for label,members in groups.items():
        name(label)
        selected={name(n) for n in items(members)}
        require(len(selected)==len(members)>=2 and selected<=nets,
                f"{label}: expected two or more distinct routed nets, missing {sorted(selected-nets)}")
        stats[label]=dict(nets=sorted(selected),**metrics(r for r in rows if r[0] in selected))
    return dict(screen_only=True,
                thresholds_mil=dict(long=long_mil,pitch=pitch_mil,overlap=overlap_mil),
                total=total,layers={str(l):metrics(r for r in rows if r[1]==l)
                                    for l in sorted({r[1] for r in rows})},
                groups=stats,long_diagonals=long)


def compare(before, after, groups=None, *, long_mil=100, pitch_mil=40, overlap_mil=100):
    """Compare two routed snapshots. A matching net set does not prove connectivity."""
    a,b=list(_runs(before)),list(_runs(after))
    old,new=({r[0] for r in rows} for rows in (a,b))
    require(old==new, f"routed nets changed: missing {sorted(old-new)}, added {sorted(new-old)}")
    left,right=(_report(rows,groups,long_mil,pitch_mil,overlap_mil) for rows in (a,b))

    def diff(x,y):
        if x is None or y is None:
            return None
        return {k.replace("_pct","_pp"): (None if v is None or y[k] is None
                                         else round(y[k]-v,6))
                for k,v in x.items() if k!="nets"}

    delta={"total":diff(left["total"],right["total"])}
    for field in ("layers","groups"):
        previous,current=left[field],right[field]
        delta[field]={k:diff(previous.get(k),current.get(k))
                      for k in sorted(previous.keys() | current.keys())}
    return dict(screen_only=True, routed_net_count=len(old), before=left, after=right, delta=delta)


def visual_key(nets, *, long_mil=100, pitch_mil=40, overlap_mil=100):
    """Rank visual features of an approved signal or lane group, lower first.

    Whole-board sharp turns and short reversals guard against new kinks.
    Total length, turns, via counts and detour estimates never break ties.
    The caller checks electrical constraints separately before selection.
    """
    members=tuple(name(n) for n in items(nets))
    selected=set(members)
    require(len(selected)==len(members)>=1,"need distinct routed nets for one group")
    thresholds=tuple(positive(v) for v in (long_mil,pitch_mil,overlap_mil))

    def order(state,metrics):
        rows=[r for r in _runs(state) if r[0] in selected]
        require({r[0] for r in rows}==selected,"incomplete routed group")
        m=_measure(rows,*thresholds)[0]
        return (metrics["sharp_turns"],metrics["short_zigzags"],m["other_mm"]>0,
                m["long_diag_count"],-(m["parallel_axis_pct"] or 0),-m["axis_pct"],
                m["setback_mad_mil"] or 0,m["median_setback_mil"] or 0)
    return order


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("data",type=Path)
    cli.add_argument("--before",type=Path,help="prior snapshot of the same routed board")
    cli.add_argument("--groups",type=Path)
    cli.add_argument("--long-mil",type=float,default=100)
    cli.add_argument("--pitch-mil",type=float,default=40)
    cli.add_argument("--overlap-mil",type=float,default=100)
    args=cli.parse_args()
    data,digest=read_json(args.data)
    groups=read_json(args.groups)[0] if args.groups else None
    options=dict(groups=groups,long_mil=args.long_mil,pitch_mil=args.pitch_mil,
                 overlap_mil=args.overlap_mil)
    if args.before:
        before,prior_digest=read_json(args.before)
        result=compare(before,data,**options)
        result["before_sha256"]=prior_digest
    else:
        result=analyze(data,**options)
    result["input_sha256"]=digest
    print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))


if __name__=="__main__":
    main()

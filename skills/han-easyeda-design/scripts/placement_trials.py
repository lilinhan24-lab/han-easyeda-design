"""Rank top-side layout alternatives before actual routing. Units: mil. No editor calls."""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path

import numpy as np
import shapely as sh


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _numbers(row, n, key):
    _require(isinstance(row, (list, tuple)) and len(row)==n and
             all(type(v) in (float, int) and math.isfinite(v) for v in row), f"invalid {key}")
    return tuple(row)


def _pose(row):
    x,y,a = _numbers(row,3,"pose")
    # CLI can return e.g. -90.00000000000001. Do not round a real tilted placement.
    near = 90 * round(a / 90)
    _require(abs(a - near) <= 1e-9, "expected orthogonal rotation")
    return x,y,near % 360


def _rect(row, key):
    l,b,r,t = _numbers(row,4,key)
    _require(l<r and b<t, f"invalid bounds for {key}")
    return l,b,r,t


def _rotate(x,y,a):
    return ((x,y),(-y,x),(-x,-y),(y,-x))[a//90]


def _conflict(a,b,gap):
    dx = max(a[0]-b[2], b[0]-a[2])
    dy = max(a[1]-b[3], b[1]-a[3])
    return (dx<0 and dy<0) or math.hypot(max(dx,0),max(dy,0)) < gap


def shifts(seed, refs, offsets):
    """Translate a rigid group using a set of absolute offsets relative to the seed."""
    keys = list(refs)
    _require(keys and len(keys)==len(set(keys)) and set(keys)<=seed.keys(), "invalid movable group")
    poses = {ref:_pose(seed[ref]) for ref in keys}
    return [{ref:[x+dx,y+dy,a] for ref,(x,y,a) in poses.items()}
            for dx,dy in (_numbers(row,2,"offset") for row in offsets)]


def neighborhood(seed, refs, step, *, turns=(0,), rings=1):
    """Generate translations and quarter-turns of a rigid cluster about its first anchor.

    Pass only mechanically approved orientations. First patch keeps the seed.
    """
    _require(_numbers([step],1,"step")[0]>0 and type(rings) is int and rings>0, "invalid grid")
    refs = list(refs)
    _require(refs and len(refs)==len(set(refs)) and set(refs)<=seed.keys(), "invalid movable group")
    origin = {k:_pose(seed[k]) for k in refs}
    x,y,_ = origin[refs[0]]
    angles = list(dict.fromkeys(_pose([0,0,a])[2] for a in turns))
    _require(0 in angles, "include initial orientation")
    offsets=range(-rings,rings+1)
    patches=[{}]
    for angle in angles:
        for i in offsets:
            for j in offsets:
                if i==j==angle==0:
                    continue
                patch={}
                for k,(u,v,a) in origin.items():
                    dx,dy=_rotate(u-x,v-y,angle)
                    patch[k]=[x+dx+i*step,y+dy+j*step,(a+angle)%360]
                patches.append(patch)
    return patches


def search(seed, local, bodies, outline, groups, *, pairs=(), ignore_nets=(), weights=None,
           keepouts=(), edge=0, gap=0, overhang=(), beam=4, limit=4, fixed=(), tile=200,
           congestion_weight=.1, diagnostics=None):
    """Beam search over disjoint sets of absolute pose patches. See placement-trials.md.

    Positions are relative to footprint origins, not body centres. Body boxes are in
    unrotated local coordinates. Pin rows start with name, net, dx, dy, width, height.
    """
    _require(isinstance(seed,dict) and seed and seed.keys()==local.keys()==bodies.keys(),
             "seed, local pad and body reference sets must agree")
    _require(all(type(v) is int and v>0 for v in (beam,limit)), "invalid beam or limit")
    _numbers([gap,edge,tile,congestion_weight],4,"margins, tile or congestion")
    _require(min(gap,edge,congestion_weight)>=0 and tile>0, "negative margin/weight or invalid tile")
    refs = sorted(seed)
    fixed, overhang = set(fixed), set(overhang)
    _require(fixed | overhang <= seed.keys(), "unknown fixed part or overhang")
    base = {k:_pose(seed[k]) for k in refs}
    boxes = {k:_rect(bodies[k],k) for k in refs}
    zones = [_rect(k,"keepout") for k in keepouts]
    board = sh.Polygon([_numbers(p,2,"outline") for p in outline])
    _require(board.is_valid and board.area>0, "invalid outline")
    usable = board.buffer(-edge) if edge else board
    _require(not usable.is_empty, "edge allowance consumes board")
    sh.prepare(usable)
    sh.prepare(board)

    owners, alternatives = {}, []
    for i, options in enumerate(groups):
        if isinstance(options,dict):
            options=neighborhood(base,**options)
        _require(isinstance(options,(list,tuple)) and options, f"empty group {i}")
        choices = []
        for patch in options:
            _require(isinstance(patch,dict) and patch.keys()<=seed.keys(), f"unknown part in group {i}")
            choice = {k:_pose(p) for k,p in patch.items()}
            for k,p in choice.items():
                _require(owners.setdefault(k,i)==i, f"repeated group ownership {k}")
                _require(k not in fixed or p==base[k], f"fixed part moved: {k}")
            choices.append(choice)
        alternatives.append(choices)

    nets, pins, counts = defaultdict(list), {}, Counter()
    for k in refs:
        pins[k] = []
        for j,row in enumerate(local[k]):
            name,net = row[:2]
            _require(isinstance(name,str) and name.startswith(k+".") and isinstance(net,str),
                     f"invalid pin {k}.{j}")
            x,y,w,h = _numbers(row[2:6],4,name)
            _require(w>0 and h>0, f"invalid size: {name}")
            # A pad may protrude beyond the supplied package body (e.g. tabs).
            l,b,r,t=boxes[k]
            boxes[k]=(min(l,x-w/2),min(b,y-h/2),max(r,x+w/2),max(t,y+h/2))
            pins[k].append((name,x,y,w,h))
            counts[name]+=1
            if net:
                nets[net].append((k,j))
    ignore = set(ignore_nets)
    weights = {} if weights is None else weights
    _require(isinstance(weights,dict) and weights.keys()<=nets.keys() and
             not weights.keys() & ignore, "unknown or ignored weighted net")
    _require(all(_numbers([w],1,"weight")[0]>0 for w in weights.values()), "nonpositive net weight")
    pulls = []
    for a,b,w in pairs:
        _require(a!=b and counts[a]==counts[b]==1, f"unknown or ambiguous pair: {a}, {b}")
        _require(_numbers([w],1,"pair weight")[0]>0, "nonpositive pair weight")
        pulls.append((a,b,w))
    active = [(n,ps) for n,ps in sorted(nets.items()) if len(ps)>1 and n not in ignore]
    _require(active or pulls, "no active objective")
    left,bottom,right,top = board.bounds
    nx,ny = math.ceil((right-left)/tile),math.ceil((top-bottom)/tile)
    _require(nx*ny<=1000000, "too many routing demand tiles")

    @lru_cache(maxsize=50000)
    def geometry(k,pose):
        x,y,a = pose
        l,b = _rotate(*boxes[k][:2],a)
        r,t = _rotate(*boxes[k][2:],a)
        bounds = (x+min(l,r),y+min(b,t),x+max(l,r),y+max(b,t))
        reason = None
        if not board.covers(sh.Point(x,y)) or (k not in overhang and not usable.covers(sh.box(*bounds))):
            reason = f"edge {k}"
        if any(_conflict(bounds,z,gap) for z in zones):
            reason = f"reserved area {k}"
        points = []
        for name,dx,dy,w,h in pins[k]:
            u,v = _rotate(dx,dy,a)
            u+=x
            v+=y
            if a%180:
                w,h=h,w
            pad = u-w/2,v-h/2,u+w/2,v+h/2
            if not board.covers(sh.box(*pad)):
                reason = f"pad outside outline {name}"
            if any(_conflict(pad,z,0) for z in zones):
                reason = f"pad in reserved area {name}"
            points.append((u,v))
        return bounds,points,reason

    rejected = Counter()
    def evaluate(poses, stage):
        placed, points, anchors = {}, {}, {}
        for k in refs:
            bounds, ps, reason = geometry(k,poses[k])
            # Future patches may still move these parts. Do not prune a repairable conflict.
            if owners.get(k,-1)<=stage:
                if reason:
                    rejected[reason]+=1
                    return None
                for other,area in placed.items():
                    if _conflict(bounds,area,gap):
                        rejected[f"body {k} vs {other}"]+=1
                        return None
                placed[k] = bounds
            points[k]=ps
            if pulls:
                for row,point in zip(pins[k],ps):
                    anchors[row[0]]=point
        hpwl = weighted = direct = 0.0
        demand = np.zeros((ny,nx))
        for net,indices in active:
            xs,ys=zip(*(points[k][i] for k,i in indices))
            x0,x1,y0,y1=min(xs),max(xs),min(ys),max(ys)
            length=x1-x0+y1-y0
            hpwl+=length
            weighted+=length*weights.get(net,1)
            # Spread estimated travel over the cells touched by the net bounding box.
            # The sum of squared demands penalizes concentrated traffic.
            x0,x1=[max(0,min(nx-1,int((x-left)/tile))) for x in (x0,x1)]
            y0,y1=[max(0,min(ny-1,int((y-bottom)/tile))) for y in (y0,y1)]
            demand[y0:y1+1,x0:x1+1]+=length/(tile*(1+x1-x0)*(1+y1-y0))
        links=[]
        for a,b,w in pulls:
            length=math.dist(anchors[a],anchors[b])
            direct+=length*w
            links.append({"a":a,"b":b,"mil":length,"weight":w})
        congestion=tile*float(np.sum(demand*demand))
        return dict(score=weighted+direct+congestion_weight*congestion,
                    hpwl_mil=hpwl,weighted_hpwl=weighted,pair_cost=direct,pairs=links,
                    congestion=congestion,peak_demand=float(demand.max()),nets=len(active))

    frontier = [(base,[])]
    seen_count = 0
    for stage,options in enumerate(alternatives or [[{}]]):
        ranked,seen=[],set()
        for current,path in frontier:
            for j,patch in enumerate(options):
                candidate=current|patch
                key=tuple(candidate[k] for k in refs)
                if key in seen:
                    continue
                seen.add(key)
                seen_count+=1
                report=evaluate(candidate,stage)
                if report is not None:
                    ranked.append(dict(report,poses=candidate,choice=path+[j] if alternatives else []))
        ranked.sort(key=lambda d:(d["score"],d["choice"]))
        if not ranked:
            break
        kept = ranked[:beam]
        if stage+1 < len(alternatives) and len(ranked)>beam:
            # Retain one feasible completion if a greedy choice crowds later groups.
            # A partial option may leave a member at its initial pose.
            def can_finish(row):
                boxes = {}
                for k,pose in row["poses"].items():
                    b,_,reason = geometry(k,pose)
                    if reason or any(_conflict(b,prior,gap) for prior in boxes.values()):
                        return False
                    boxes[k] = b
                return True
            if not any(map(can_finish,kept)):
                spare = next((row for row in ranked[beam:] if can_finish(row)),None)
                if spare is not None:
                    kept[-1] = spare
        frontier=[(d["poses"],d["choice"]) for d in kept]
    if diagnostics is not None:
        diagnostics.update(evaluations=seen_count,rejected=dict(rejected),completed=bool(ranked))
    return ranked[:limit]


def _open_box(free):
    """Largest continuous empty rectangle on boundary coordinates, or a safe lower bound."""
    if free.is_empty or not free.area:
        return {"area_mil2":0.0,"bounds_mil":None,"exact":True}
    xy=sh.get_coordinates(free)
    x,y=(np.unique(axis) for axis in xy.T)
    # Only fully covered cells count. Limit memory on detailed imported outlines.
    coarse=len(x)*len(y)>90000
    if coarse:
        x=np.linspace(x[0],x[-1],201)
        y=np.linspace(y[0],y[-1],201)
    rectangular=not coarse and all(
        np.all(np.any(np.diff(np.asarray(r.coords),axis=0)==0,axis=1))
        for p in sh.get_parts(free) if p.geom_type=="Polygon"
        for r in [p.exterior,*p.interiors])
    sh.prepare(free)
    if rectangular:
        mask=sh.contains_xy(free,(x[1:]+x[:-1])[None,:]/2,(y[1:]+y[:-1])[:,None]/2)
    else:
        cells=sh.box(x[:-1][None,:],y[:-1,None],x[1:][None,:],y[1:,None])
        mask=sh.covers(free,cells)
    # Monotone stack with physical widths. Roots hold row indices so that the
    # reported boundaries are input coordinates even on nonuniform cells.
    roots=np.zeros(len(x)-1,dtype=int)
    best=0.0
    bounds=None
    for j,row in enumerate(mask):
        roots[~row]=j+1
        stack=[]
        for i in range(len(x)):
            base=int(roots[i]) if i<len(roots) else j+1
            start=i
            while stack and stack[-1][1]<base:
                start,lo=stack.pop()
                area=(x[i]-x[start])*(y[j+1]-y[lo])
                if area>best:
                    best=float(area)
                    bounds=list(map(float,(x[start],y[lo],x[i],y[j+1])))
            if base<=j and (not stack or stack[-1][1]>base):
                stack.append((start,base))
    if bounds is not None:
        _require(free.covers(sh.box(*bounds)), "empty rectangle could not be verified")
    return {"area_mil2":best,"bounds_mil":bounds,"exact":rectangular}


def space_review(poses,bodies,outline,*,local=None,keepouts=(),clusters=None,edge=0,axis="x"):
    """Review usable-area balance separately from routing cost. See placement-trials.md."""
    _require(poses and poses.keys()==bodies.keys() and
             (local is None or local.keys()==poses.keys()),"inconsistent reference sets")
    _require(axis in ("x","y") and _numbers([edge],1,"edge")[0]>=0,"invalid axis or edge")
    board=sh.Polygon([_numbers(p,2,"outline") for p in outline])
    _require(board.is_valid and board.area>0,"invalid outline")
    inset=board.buffer(-edge) if edge else board
    blocked=sh.union_all([sh.box(*_rect(k,"keepout")) for k in keepouts])
    usable=inset.difference(blocked)
    _require(usable.area>0,"no available area")
    parts={}
    for ref,pose in poses.items():
        x,y,a=_pose(pose)
        l,b,r,t=_rect(bodies[ref],ref)
        if local is not None:
            for pin in local[ref]:
                u,v,w,h=_numbers(pin[2:6],4,ref)
                _require(w>0 and h>0, f"invalid pad size {ref}")
                l,b,r,t=min(l,u-w/2),min(b,v-h/2),max(r,u+w/2),max(t,v+h/2)
        u,v=_rotate(l,b,a)
        w,h=_rotate(r,t,a)
        parts[ref]=sh.box(x+min(u,w),y+min(v,h),x+max(u,w),y+max(v,h))
    taken=sh.union_all(list(parts.values()))
    free=usable.difference(taken)
    l,b,r,t=board.bounds
    x,y=(l+r)/2,(b+t)/2
    windows=({"left":sh.box(l,b,x,t),"right":sh.box(x,b,r,t)} if axis=="x"
             else {"bottom":sh.box(l,b,r,y),"top":sh.box(l,y,r,t)})
    sides={}
    for name,half in windows.items():
        side=usable.intersection(half)
        vacant=free.intersection(half)
        sides[name]=dict(usable_mil2=side.area,occupied_mil2=side.area-vacant.area,
                         occupied_fraction=1-vacant.area/side.area if side.area else None,
                         empty_mil2=vacant.area,largest_empty=_open_box(vacant))
    f,g=(s["occupied_fraction"] for s in sides.values())
    groups={}
    for name,refs in (clusters or {}).items():
        _require(isinstance(refs,(list,tuple)) and refs and len(set(refs))==len(refs)
                 and set(refs)<=poses.keys(), f"bad cluster {name}")
        group=sh.union_all([parts[k] for k in refs])
        gl,gb,gr,gt=group.bounds
        groups[name]=dict(bounds_mil=list(group.bounds),center_mil=[(gl+gr)/2,(gb+gt)/2],
                          box_edge_offsets_mil=dict(left=gl-l,bottom=gb-b,right=r-gr,top=t-gt),
                          covered_usable_mil2=group.intersection(usable).area)
    return dict(axis=axis,sides=sides,usable_mil2=usable.area,excluded_mil2=board.area-usable.area,
                imbalance_pp=100*abs(f-g) if f is not None and g is not None else None,
                largest_empty=_open_box(free),clusters=groups)


def prefer_spacing(trials,bodies,outline,*,max_extra_score=0,**review_options):
    """Optional ordering hint for comparable feasible results of one search, never for signoff.

    Keep original leader unless a close trial does not increase any declared pin distance,
    HPWL, peak demand, occupied-fraction imbalance or largest detected open rectangle.
    """
    _require(trials and _numbers([max_extra_score],1,"max_extra_score")[0]>=0,
             "empty candidates or negative allowance")
    base=trials[0]
    _require(all(t["score"]>=base["score"] for t in trials),"start with lowest score")
    def key(pairs):
        return [(p["a"],p["b"],p["weight"]) for p in pairs]
    def review(item):
        return space_review(item["poses"],bodies,outline,**review_options)
    def metrics(s):
        return s["imbalance_pp"],s["largest_empty"]["area_mil2"]
    best=0
    imbalance,area=metrics(review(base))
    if imbalance is None:
        return 0
    for i,row in enumerate(trials[1:],1):
        _require(key(row["pairs"])==key(base["pairs"]) and row["nets"]==base["nets"],
                 "incompatible placement trials")
        if row["score"]>base["score"]+max_extra_score:
            continue
        if any(row[k]>base[k] for k in ("hpwl_mil","weighted_hpwl","peak_demand")):
            continue
        if any(a["mil"]>b["mil"] for a,b in zip(row["pairs"],base["pairs"])):
            continue
        gap,empty=metrics(review(row))
        if gap is not None and gap<=imbalance and empty<=area and (gap,empty)!=(imbalance,area):
            best,imbalance,area=i,gap,empty
    return best


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("input",type=Path)
    args=p.parse_args()
    try:
        def unique(items):
            obj=dict(items)
            _require(len(obj)==len(items),"duplicate JSON key")
            return obj
        cfg=json.loads(args.input.read_text(encoding="utf-8-sig"),object_pairs_hook=unique)
        _require(isinstance(cfg,dict),"expected JSON object")
        details={}
        results=search(**cfg,diagnostics=details)
        print(json.dumps(dict(trials=results,**details),ensure_ascii=False,allow_nan=False))
        return 0 if results else 1
    except (ValueError,OSError,KeyError,TypeError,IndexError,OverflowError,sh.errors.GEOSException) as exc:
        print(json.dumps({"error":str(exc)},ensure_ascii=False))
        return 2


if __name__=="__main__":
    raise SystemExit(main())

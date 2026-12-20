"""Offline two-layer PCB placement/rerouting trials. No direct EDA or file writes.

    seed = dict(pose=poses, pads=physical_pads, R=routes, V=vias)
    trial = dict(patch={"U1":[850,420,90]}, R=next_routes, V=next_vias)
    result = improve(seed, [trial], outline=boundary, locked=connectors_and_holes,
                     bodies=local_boxes, gap=clearance, critical=clock_nets,
                     validator=compare_returns)
"""
from collections import Counter, defaultdict
from math import gcd, hypot
from copy import deepcopy
import shapely as sh

if __package__:
    from .check_schematic import require
    from .placement_trials import _pose, _rotate, _rect
    from .route_trials import rank, _num, _pads
    from .route_style import analyze
else:
    from check_schematic import require
    from placement_trials import _pose, _rotate, _rect
    from route_trials import rank, _num, _pads
    from route_style import analyze

PREF = ("length_mm","turns","vias","short_links")


def _poses(poses):
    require(isinstance(poses,dict) and poses,"empty pose")
    out={}
    for key,row in poses.items():
        require(isinstance(key,str) and key and len(row) in (3,4),"expected reference and [x,y,a,id?]")
        out[key]=list(_pose(row[:3]))
    return out


def local_pin_specs(receipt):
    """Recover footprint-relative geometry for same-ID CLI receipts, in mil and degrees."""
    poses=_poses(receipt["pose"])
    ids={}
    for ref,row in receipt["pose"].items():
        require(len(row)==4 and isinstance(row[3],str) and row[3] and row[3] not in ids,
                "missing or duplicate component ID")
        ids[row[3]]=ref
    pins=receipt["pins"]
    require(isinstance(pins,dict) and pins,"missing pin map")
    out={}
    for uid,row in pins.items():
        require(isinstance(uid,str) and isinstance(row,(list,tuple)) and len(row)>=8,
                "expected CLI pin row with pad and hole")
        matches=[r for key,r in ids.items() if uid.startswith(key)]
        require(len(matches)==1 and (len(row)==8 or row[8]==uid),"ambiguous pin ID")
        ref=matches[0]
        px,py,a=poses[ref]
        num,net,x,y,layer,angle,pad,hole=row[:8]
        u,v=_rotate(_num(x)-px,_num(y)-py,(-a)%360)
        # Compare decoded values, never JSON text (e.g. 180 and 180.0).
        out[uid]=(ref,num,net,layer,pad,hole,round(_num(angle)-a,9)%360,
                  round(u,9),round(v,9))
    return out


def project(pads, poses, patch):
    """Return full poses, pads and affected nets. Pin rows retain physical order."""
    poses=_poses(poses)
    require(isinstance(patch,dict) and patch.keys()<=poses.keys(),"unknown part in patch")
    nxt=poses.copy()
    nxt.update({k:list(_pose(v)) for k,v in patch.items()})
    out=[];affected=set()
    for pin,n,x,y,w,h,l,kind in pads:
        k=pin.rsplit(".",1)[0]
        require(k in poses and "." in pin,"expected reference.pin: "+pin)
        a,b,r=poses[k];u,v,t=nxt[k]
        if (a,b,r)!=(u,v,t):
            angle=(t-r)%360
            dx,dy=_rotate(x-a,y-b,angle)
            x,y=u+dx,v+dy
            if angle%180:w,h=h,w
            if n:affected.add(n)
        out.append([pin,n,x,y,w,h,l,kind])
    return nxt,out,sorted(affected)


def neighborhood(poses, refs, offsets, turns=(0,), *, pivot=None, anchors=None):
    """Absolute patches around a single seed. Caller selects permitted translations and rotations.
    Positive angles rotate CCW. A group rotates rigidly about one pivot; optionally test a
    different anchor placement, e.g. a passives row snapped to the connected pin pitch.
    """
    poses=_poses(poses)
    require(isinstance(refs,(tuple,list)) and refs and len(set(refs))==len(refs)
            and set(refs)<=poses.keys(),"unknown or repeated ref")
    src={k:poses[k] for k in refs}
    if anchors is not None:
        require(set(anchors)==set(src),"need a complete anchor group")
        src=_poses(anchors)
    if pivot is None:
        pivot=src[refs[0]][:2]
    px,py=(_num(t) for t in pivot)
    rotations=[_pose([0,0,r])[2] for r in turns]
    require(rotations,"missing permitted rotation")
    seen=set()
    for dx,dy in offsets:
        _num(dx); _num(dy)
        for a in rotations:
            patch={}
            for k,(x,y,r) in src.items():
                u,v=_rotate(x-px,y-py,a)
                patch[k]=[round(px+dx+u,6),round(py+dy+v,6),(r+a)%360]
            key=tuple(tuple(patch[k]) for k in refs)
            if key in seen or all(patch[k]==poses[k] for k in refs):
                continue
            seen.add(key)
            yield dict(patch=patch)


def _verified(actual,expected,tol):
    require(len(actual)==len(expected),"pad count changed")
    # CLI order varies with insertion history. A repeated number is still a separate physical land.
    # Require an unambiguous bijection. Never match different roles just because XY coincides.
    buckets=defaultdict(list)
    def key(p):
        require(len(p)==8,"expected 8 pad fields")
        return tuple(p[:2])+tuple(p[4:])
    for p in actual:
        buckets[key(p)].append(p)
    for q in expected:
        rows=buckets[key(q)]
        require(rows,"pin, net, shape or layer changed: "+q[0])
        match=[i for i,p in enumerate(rows) if all(abs(_num(p[j])-q[j])<=tol for j in (2,3))]
        require(len(match)==1,"pad projection mismatch: "+q[0])
        rows.pop(match[0])


def _place(poses,pads,bodies,area,overhang,body_gap,blocks,circles):
    refs=set()
    for pin,n,l,shape in _pads(pads):
        refs.add(pin.rsplit(".",1)[0])
        require(area.covers(shape),"pad beyond board allowance: "+pin)
    require(refs==poses.keys(),"pad owners/pose mismatch")
    placed={}
    for k,(x,y,a) in poses.items():
        r=circles.get(k,0)
        if r:
            # Exact clearance to the center avoids inscribed polygon corner errors.
            core=sh.Point(x,y)
        else:
            x1,y1,x2,y2=_rect(bodies[k],k)
            corners=[_rotate(u,v,a) for u,v in ((x1,y1),(x2,y1),(x2,y2),(x1,y2))]
            core=sh.Polygon([(x+u,y+v) for u,v in corners])
        require(k in overhang or (area.covers(core) and
                (not r or core.distance(area.boundary)>=r-1e-8)),"body beyond outline: "+k)
        require(not any(core.distance(g)<=r for g in blocks),"body keepout: "+k)
        placed[k]=core
    shapes=list(placed.values());keys=list(placed)
    limit=body_gap+2*max(circles.values(),default=0)
    for i,j in sh.STRtree(shapes).query(shapes,predicate="dwithin",distance=limit).T:
        if i<j:
            a,b=shapes[i],shapes[j]
            radius=circles.get(keys[i],0)+circles.get(keys[j],0)
            require(a.distance(b)>=body_gap+radius-1e-8 and
                    (radius>0 or a.intersection(b).area==0),
                    "body conflict: "+keys[i]+"/"+keys[j])


def _duplicates(state):
    """Check via disk overlap and collinear track intervals, independent of direction."""
    holes=defaultdict(list)
    for n,x,y,d,h in state["V"]:
        for u,v,other in holes[n]:
            require(hypot(x-u,y-v)>=(d+other)/2-1e-8 and (x,y)!=(u,v),
                    f"overlapping same-net vias: {n} at {(x,y)} and {(u,v)}")
        holes[n].append((x,y,d))
    spans=defaultdict(list)
    for n,l,w,p in state["R"]:
        # Same 1e-6 mil coordinate resolution as route_style, only for this screen.
        points=[(round(x*1e6),round(y*1e6)) for x,y in p]
        for a,b in zip(points,points[1:]):
            (x,y),(u,v)=sorted((a,b))
            scale=gcd(u-x,v-y)
            require(scale>0,"degenerate trace segment")
            dx,dy=(u-x)//scale,(v-y)//scale
            line=(n,l,w,dx,dy,dx*y-dy*x)
            spans[line].append((x,u) if dx else (y,v))
    for (n,l,w,*_),parts in spans.items():
        end=None
        for a,b in sorted(parts):
            require(end is None or a>=end,f"duplicate same-net track: {n} layer {l} width {w}")
            end=b


def _unchanged(board,allow):
    lines=Counter((n,l,w,tuple(map(tuple,pts))) for n,l,w,pts in board["R"] if n not in allow)
    holes=Counter(tuple(v) for v in board["V"] if v[0] not in allow)
    return lines,holes


def improve(base, trials, *, outline, locked, bodies, gap, route=None, validator=None,
            critical=(), reference="GND", min_widths=None, track_keepouts=(),
            overhang=(), body_gap=0, edge=0, body_keepouts=(), copper_keepouts=(),
            pad_tolerance=1e-6, short_mil=10, key=None, independent=False,
            circular_bodies=None, board_key=None):
    """Sequential absolute patches, committing only accepted states to best.

    base holds pose, pads, R, V. Pose rows are [x,y,degrees] with optional
    readback ID (normalized to triples). Use board coordinates and mil.
    bodies maps references to unrotated local [xmin,ymin,xmax,ymax].
    circular_bodies maps selected references to radii around the pose origin.
    These radii override any rectangular body for edge, gap and keepout checks.
    With independent=True each trial, router and validator starts from the
    original baseline. Only one winner is accepted. The default chooses the
    smallest (length_mm,turns,vias,short_links) among Pareto improvements over
    the baseline. Equal scores keep the earliest trial. When no trial qualifies,
    selected_index is None and best is the baseline.
    Supply all fixed interfaces/holes in locked. Body overhang is only for
    explicitly locked parts. Outline and keepouts are polygon vertices.
    Edge allowance applies to bodies, pads, tracks and outer via diameters.

    Trial = dict(patch={ref:[x,y,degrees]}, extra_nets=[...], ...).
    route(copy_of_new_state_with_old_routes, affected_nets, trial) returns
    {R,V,pads?,issues?,fails?}. Without route, put these keys in the trial.
    Supply complete R/V and retain each physical pad. Edits outside
    affected_nets are rejected. If supplied, validator(previous, candidate)
    must return True only after verifying actual GND connectivity, critical
    return paths and other constraints. It replaces the per-net predicted
    void filter, never rank or placement checks. Without it reference
    connectivity is deferred. Default objective is Pareto improvement on
    length, turns, total vias and short links. Optional key(total) returns
    a lower-is-better order. Alternatively use board_key(state,total) to
    rank actual trace geometry after screening. Both arguments are copies.
    Exceptions reject one trial. Invalid baselines raise. Callbacks are
    offline only. No manufacturing sign-off.
    """
    require(board_key is None or (callable(board_key) and key is None),
            "use either key or board_key, not both")
    def polygon(vertices):
        s=sh.Polygon(vertices)
        require(s.is_valid and s.area>0,"invalid polygon")
        return s
    require(min(_num(body_gap),_num(edge),_num(pad_tolerance))>=0,"negative margin")
    area=polygon(outline).buffer(-edge)
    require(not area.is_empty,"empty usable board")
    block=[polygon(p) for p in body_keepouts]
    forbidden=[polygon(p) for p in copper_keepouts]
    current=deepcopy({k:base[k] for k in ("pose","pads","R","V")})
    current["pose"]=_poses(current["pose"])
    current.update({k:deepcopy(base.get(k,[])) for k in ("issues","fails")})
    fixed=set(locked);overhang=set(overhang)
    require(overhang<=fixed<=current["pose"].keys(),"unknown lock or movable overhang")
    require(type(independent) is bool,"independent must be bool")
    circles={} if circular_bodies is None else dict(circular_bodies)
    require(all(_num(r,True)>0 for r in circles.values()),"invalid circular radius")
    require((bodies.keys()|circles.keys())==current["pose"].keys(),"body/pose mismatch")
    nets={p[1] for p in current["pads"] if p[1]}
    widths={} if min_widths is None else dict(min_widths)
    for n,l,w,p in current["R"]:
        if not min_widths or n not in min_widths:
            widths[n]=min(w,widths.get(n,w))

    def screen(state):
        row=rank(state["pads"],{"current":state},gap=gap,reference=reference,
                 min_widths=widths,critical=critical,track_keepouts=track_keepouts)["rows"][0]
        if not row["eligible"]:
            bad={k:row[k] for k in ("opens","narrow","missing","track_keepout_hits",
                                    "issues","fails","clearance_errors") if row[k]}
            raise ValueError("routing: "+str(bad)[:350])
        _duplicates(state)
        for g,r in [(sh.LineString(p),w/2) for n,l,w,p in state["R"]]+[
                (sh.Point(x,y),d/2) for n,x,y,d,h in state["V"]]:
            require(area.covers(g) and g.distance(area.boundary)>=r-1e-7,"copper beyond outline")
            require(all(g.distance(z)>r for z in forbidden),"copper keepout")
        return analyze(state,state["pads"],short_mil=short_mil)["total"],row["critical_mm2"]
    _place(current["pose"],current["pads"],bodies,area,overhang,body_gap,block,circles)
    before,risk=screen(current)
    score=before
    history=[]
    winner=None
    winner_index=None
    def order(state,m):
        if board_key is not None:
            return board_key(deepcopy(state),deepcopy(m))
        return key(m.copy()) if key is not None else tuple(m[k] for k in PREF)
    baseline_order=order(current,score) if board_key is not None else None
    for i,raw in enumerate(trials):
        rec=dict(index=i,accepted=False,selected=False)
        history.append(rec)
        try:
            trial=deepcopy(raw)
            require(isinstance(trial,dict) and "outline" not in trial,"fixed outline only")
            patch=trial["patch"]
            pose,pads,affected=project(current["pads"],current["pose"],patch)
            moved=[k for k in patch if pose[k]!=current["pose"][k]]
            require(not fixed.intersection(moved),"locked part moved")
            extra=trial.get("extra_nets",[])
            require(isinstance(extra,(list,tuple,set)) and set(extra)<=nets,"unknown extra net")
            allow=set(affected)|set(extra)
            require(allow,"no affected nets")
            rec.update(moved=moved,affected=sorted(allow))
            _place(pose,pads,bodies,area,overhang,body_gap,block,circles)
            work=deepcopy(current);work.update(pose=pose,pads=pads)
            if "pads" in trial:
                _verified(trial["pads"],pads,pad_tolerance)
                work["pads"]=deepcopy(trial["pads"])
            out=route(deepcopy(work),sorted(allow),deepcopy(trial)) if route else trial
            require(isinstance(out,dict) and "outline" not in out,"router did not provide routes")
            if "pose" in out:require(_poses(out["pose"])==pose,"router changed placement")
            q=out.get("pads",work["pads"])
            _verified(q,pads,pad_tolerance)
            _place(pose,q,bodies,area,overhang,body_gap,block,circles)
            candidate=deepcopy(dict(pose=pose,pads=q,R=out["R"],V=out["V"],
                                    issues=out.get("issues",[]),fails=out.get("fails",[])))
            require(_unchanged(candidate,allow)==_unchanged(current,allow),"unapproved net edits")
            new,r=screen(candidate)
            rec.update(metrics=new,critical_mm2=r,
                       delta={k:round(new[k]-score[k],6) for k in score})
            if validator is None:
                require(all(r[n]<=risk[n]+1e-8 for n in risk),"projected return worsened")
            else:
                require(validator(deepcopy(current),deepcopy(candidate)) is True,"return validator rejected")
            merit=order(candidate,new)
            if board_key is not None:
                better=merit<baseline_order
            elif key is not None:
                better=merit<order(current,score)
            else:
                better=all(new[k]<=score[k] for k in PREF) and any(new[k]<score[k] for k in PREF)
            require(better,"no objective improvement")
            if independent:
                if winner is None or merit<winner[0]:
                    winner=(merit,candidate,new,r)
                    winner_index=i
            else:
                current,score,risk=candidate,new,r
                if board_key is not None:
                    baseline_order=merit
                rec["accepted"]=True
                winner_index=i
        except Exception as exc:
            rec["reason"]=f"{type(exc).__name__}: {exc}"
    if winner is not None:
        _,current,score,risk=winner
        for rec in history:
            if rec["index"]!=winner_index and "reason" not in rec:
                rec["reason"]="eligible but not selected"
    if winner_index is not None:
        history[winner_index].update(accepted=True,selected=True)
    return dict(best=current,history=history,before=before,after=score,
                selected_index=winner_index,independent=independent,
                critical_mm2=risk,return_mode="callback" if validator else "projection_only",
                delta={k:round(score[k]-before[k],6) for k in score})


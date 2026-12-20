"""Generate bounded 45-degree shortcuts across collinear editor fragments.

Requires a project-specific feasibility callback. Does not read or write EDA.
"""
from collections import defaultdict
from copy import deepcopy
import shapely as sh
if __package__:
    from .route_style import parse, xy, bend, positive, require, EPS
else:
    from route_style import parse, xy, bend, positive, require, EPS


def elbows(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    r = min(abs(dx), abs(dy))
    if not r or abs(dx) == abs(dy):
        yield [a, b]
        return
    u, v = r if dx > 0 else -r, r if dy > 0 else -r
    yield [a, xy(a[0]+u, a[1]+v), b]
    yield [a, xy(b[0]-u, b[1]-v), b]


def _chains(rows, mask):
    """Keep actual vertices. Never traverse a node, tap, width change or land."""
    adj = defaultdict(list)
    for i, (w, a, b) in rows.items():
        adj[a].append(i)
        adj[b].append(i)
    stop = {p for p, ids in adj.items() if len(ids) != 2 or
            rows[ids[0]][0] != rows[ids[1]][0] or
            any(m.distance(sh.Point(p)) <= EPS for m in mask)}
    seen = set()
    for start in sorted(stop):
        for edge in adj[start]:
            if edge in seen:
                continue
            ids, pts = [], [start]
            while edge not in seen:
                seen.add(edge)
                ids.append(edge)
                _, a, b = rows[edge]
                q = a if b == pts[-1] else b
                pts.append(q)
                if q in stop:
                    break
                edge, = (i for i in adj[q] if i != edge)
            if pts[-1] != start:
                yield ids, pts


def _turns(p):
    return [abs(bend(a,b,c)) for a,b,c in zip(p,p[1:],p[2:])
            if abs(bend(a,b,c)) > 1e-4]


def proposals(doc, pads, nets, *, corridor, window=8):
    """Return independent patches, indexed against this input only (mil)."""
    positive(corridor)
    require(type(window) is int and window >= 2, "invalid window")
    require("R" in doc and "V" in doc and not doc.get("fails") and
            not doc.get("issues"), "need a clean R/V candidate")
    _, _, anchors, _ = parse(doc, pads)
    require(isinstance(nets, (set, frozenset, list, tuple)) and nets, "select nets explicitly")
    require(set(nets) <= {r[0] for r in doc["R"]}, "unknown net")
    flat, groups = [], defaultdict(dict)
    for n,l,w,p in doc["R"]:
        if n not in nets:
            flat.append((n,l,w,p))
            continue
        for a,b in zip(p,p[1:]):
            groups[n,l][len(flat)] = w, xy(*a), xy(*b)
            flat.append((n,l,w,[a,b]))
    options = []
    for (n,l), rows in groups.items():
        mask = [m[0] for m in anchors[n,l]]
        lines = {i:sh.LineString([a,b]) for i,(_,a,b) in rows.items()}
        for ids, pts in _chains(rows, mask):
            w = rows[ids[0]][0]
            for s in range(len(ids)-1):
                for t in range(s+2, min(s+window,len(ids))+1):
                    old = pts[s:t+1]
                    taken = set(ids[s:t])
                    g = sh.LineString(old)
                    ends = [sh.Point(p) for p in (old[0],old[-1])]
                    # Exclude hidden T joints and offset branches even without exact shared nodes.
                    if any(g.distance(m) <= w/2+EPS and all(e.distance(m)>EPS for e in ends)
                           for m in mask):
                        continue
                    near = [(other, (w+rows[i][0])/2+EPS) for i,other in lines.items()
                            if i not in taken and all(e.distance(other)>EPS for e in ends)]
                    if any(g.distance(o) <= d for o,d in near):
                        continue
                    def context(path):
                        return pts[max(0,s-1):s]+path+pts[t+1:t+2]
                    before = _turns(context(old))
                    for new in elbows(old[0],old[-1]):
                        if len(set(new)) != len(new):
                            continue
                        after = _turns(context(new))
                        if len(after) >= len(before) or max(after,default=0) > 45.001:
                            continue
                        h = sh.LineString(new)
                        if h.length > g.length+EPS or sh.hausdorff_distance(g,h,densify=.25)>corridor:
                            continue
                        if any(h.distance(o) <= d for o,d in near):
                            continue
                        # Preserve launch direction and the actual extent of clearance out of lands.
                        if any(abs(abs(bend(x,y,z))-180) > 1e-4 or
                               (z != x and sh.Point(z).distance(m)<=w/2)
                               for e,x,y,z in ((ends[0],old[1],old[0],new[1]),
                                               (ends[1],old[-2],old[-1],new[-2]))
                               for m in mask if e.distance(m)<=EPS):
                            continue
                        gain = len(before)-len(after)
                        options.append((gain,g.length-h.length,n,l,w,ids[s:t],old,new))
    for gain,save,n,l,w,ids,old,new in sorted(options,key=lambda o:(-o[0],-round(o[1],6),-len(o[5]))):
        # Rebuild only the selected net. IDs are never reused on a different revision.
        out = deepcopy(doc)
        out["R"] = [r for r in out["R"] if r[0]!=n]
        out["R"].extend(deepcopy(r) for i,r in enumerate(flat) if r[0]==n and i not in ids)
        out["R"].append([n,l,w,new])
        yield out, dict(net=n,layer=l,width=w,before=old,after=new,
                        removed_turns=gain,saved_mm=round(save*.0254,6))


def polish(doc, pads, nets, *, feasible, corridor, max_edits=50, window=8):
    """First valid improvement, then rebuild the graph. A validator must return True explicitly."""
    require(callable(feasible), "need a board-specific validator")
    require(type(max_edits) is int and max_edits > 0, "invalid edit budget")
    cur, history = deepcopy(doc), []
    for _ in range(max_edits):
        for candidate, change in proposals(cur,pads,nets,corridor=corridor,window=window):
            if feasible(candidate,change) is True:
                history.append(change)
                cur = candidate
                break
        else:
            break
    return cur, history


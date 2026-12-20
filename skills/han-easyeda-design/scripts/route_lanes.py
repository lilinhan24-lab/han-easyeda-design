"""Build and adjust orthogonal PCB routes. Coordinates, widths and setbacks in mil.
Pure geometry only. Revalidate each full candidate before committing in the editor.
"""
from copy import deepcopy
from collections import defaultdict
from math import dist
import shapely as sh

if __package__:
    from .route_style import xy, positive, number, name, require, items
    from .route_trials import _trace, _pads, _track_zones
else:
    from route_style import xy, positive, number, name, require, items
    from route_trials import _trace, _pads, _track_zones


def _dir(a,b):
    x,y=xy(b[0]-a[0],b[1]-a[1])
    require(bool(x)!=bool(y),"expected a nonzero orthogonal leg")
    return ((x>0)-(x<0),(y>0)-(y<0))


def _step(a,d,k):
    return xy(a[0]+d[0]*k,a[1]+d[1]*k)


def bundle(spine,lanes,*,layer,gap,min_run):
    """Shift one axis-aligned backbone to the left of travel by each signed offset.
    lanes are (net,width,offset,setback) rows. Return R rows, not routed fanouts.
    The two endpoints of each lane must be tied to their own terminals by the caller.
    """
    require(type(layer) is int and layer in (1,2) and number(gap)>=0,"invalid layer or gap")
    positive(min_run)
    pts=[xy(*p) for p in items(spine)]
    require(len(pts)>=2 and items(lanes),"need spine and lanes")
    ds=[_dir(a,b) for a,b in zip(pts,pts[1:])]
    require(all(d[0]*e[0]+d[1]*e[1]==0 for d,e in zip(ds,ds[1:])),"redundant vertex or reversal")
    paths=[]; shapes=[]; nets=set()
    normals=[(-dy,dx) for dx,dy in ds]
    for n,w,off,cut in lanes:
        require(name(n) not in nets,"duplicate lane net")
        nets.add(n);positive(w);number(off);positive(cut)
        path=[_step(pts[0],normals[0],off)]
        for i,(p,d,e) in enumerate(zip(pts[1:-1],ds,ds[1:])):
            c=_step(_step(p,normals[i],off),normals[i+1],off)
            path.extend((_step(c,d,-cut),_step(c,e,cut)))
        path.append(_step(pts[-1],normals[-1],off))
        for d,a,b in zip(ds,path[::2],path[1::2]):
            require(dist(a,b)>=min_run-1e-7 and _dir(a,b)==d,"lane has no room to turn")
        line=sh.LineString(path)
        require(line.is_simple,"lane self-intersection")
        for a,u in shapes:
            require(line.distance(a)+1e-7>=gap+(w+u)/2,"lane clearance including bends")
        shapes.append((line,w))
        paths.append([n,layer,w,[list(p) for p in path]])
    return paths


def trim_corners(board,*,editable,gap,outline,setback,track_keepouts=(),edge=0):
    """Propose local H/45/V trims. Maintains end directions, width and number of segments.
    setback may be a callable (net,layer,width)->mil. Same-net land and branch
    contacts near moved corners are conservatively skipped. No prediction of pours.
    """
    board=deepcopy(board)
    require(number(gap)>=0 and number(edge)>=0,"invalid clearance")
    nets={name(k) for k in editable}
    require(nets,"missing editable nets")
    poly=sh.Polygon(outline)
    require(poly.is_valid and poly.area>0,"invalid outline")
    obstacles=list(_pads(board["pads"]))
    for n,x,y,d,h in board["V"]:
        require(positive(d)>positive(h),"invalid via")
        obstacles.append(("via",name(n),3,sh.Point(xy(x,y)).buffer(d/2,quad_segs=32)))
    routes=[]
    for row in board["R"]:
        n,l,w,p=_trace(row)
        for a,b in zip(p,p[1:]):
            a,b=xy(*a),xy(*b)
            require(a!=b,"collapsed trace")
            routes.append([n,l,w,[a,b]])
    require(nets<={r[0] for r in routes},"unrouted or unknown editable net")
    zones=_track_zones(track_keepouts)
    links=defaultdict(list)
    for j,(n,l,w,(a,b)) in enumerate(routes):
        links[n,l,a].append((j,0));links[n,l,b].append((j,1))
    logs=[]
    def copper(w,a,b):
        return sh.LineString([a,b]).buffer(w/2,quad_segs=24)
    copper_rows=[copper(w,*p) for n,l,w,p in routes]
    for i,(n,l,w,pts) in enumerate(routes):
        if n not in nets:continue
        a,b=pts; dx,dy=xy(b[0]-a[0],b[1]-a[1])
        if abs(dx)!=abs(dy):continue
        k=positive(setback(n,l,w) if callable(setback) else setback)
        if k>=abs(dx)-1e-6:continue
        near=[]
        for v in (a,b):
            links_here=links[n,l,v]
            if len(links_here)!=2:break
            j,side=next(pair for pair in links_here if pair[0]!=i)
            _,_,width,p=routes[j]
            if width!=w or (p[0][0]!=p[1][0] and p[0][1]!=p[1][1]):break
            near.append((j,side,p[1-side]))
        if len(near)!=2:continue
        (j,r,p),(m,t,q)=near
        u=_dir(p,a);v=_dir(b,q)
        if xy(*(abs(dx)*(x+y) for x,y in zip(u,v)))!=(dx,dy):continue
        A=_step(a,u,abs(dx)-k);B=_step(b,v,k-abs(dx))
        if A==B:continue
        new=copper(w,A,B).union(copper(w,a,A)).union(copper(w,B,b))
        old=copper_rows[i]
        sweep=sh.union_all([old,new])
        if not poly.covers(new) or new.distance(poly.boundary)<edge-1e-7:continue
        if any(l==layer and new.distance(shape)<=margin+1e-7 for _,layer,shape,margin in zones):continue
        # Keep contacts to pads/vias on the old diagonal. Do not create same-net shortcuts.
        def blocked(n1,l1,shape):
            if not l1&l:return False
            if n1==n:return sweep.intersects(shape)
            return new.intersects(shape) or new.distance(shape)<gap-1e-7
        if any(blocked(k1,l1,geom) for _,k1,l1,geom in obstacles):continue
        if any(blocked(n1,l1,copper_rows[e]) for e,(n1,l1,_,_) in enumerate(routes) if e not in (i,j,m)):continue
        routes[j][3][r]=A;routes[m][3][t]=B;routes[i][3]=[A,B]
        for e in (i,j,m):copper_rows[e]=copper(w,*routes[e][3])
        logs.append(dict(net=n,layer=l,old=[a,b],new=[A,B]))
    board['R']=[[n,l,w,[list(a),list(b)]]for n,l,w,(a,b) in routes]
    return board,logs


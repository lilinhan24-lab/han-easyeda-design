"""Small-board 45° router for measured EasyEDA Pro pads. No editor writes.

route(plan, layout, config) returns routes and vias in PCB mil. Layout is the
post-placement CLI receipt. Supply the actual trace width, copper clearance,
board-edge setback and drill/land sizes; no fab profile is implied. Give each
pad board-aligned w/h (or pad_sizes by ref.pin/ref), or footprints[ref or
footprint]['pads'][pin] = [dx,dy,w,h] at 0 degrees. Rectangular pad envelopes
are conservative. Only straight top/bottom traces, through vias and rectangular
all-layer keepouts [xmin,ymin,xmax,ymax] are generated/handled. A configured
ground net needs a full positive bottom or inner plane already in the plan.

Configuration keys (distances in mil):
  width, clearance, edge, hole, diameter are required. Optional widths maps
  individual net names to widths. grid=5 controls search resolution; use e.g.
  2.5 if the actual pitch needs a finer grid. priority and top_only are lists
  of net names, ground defaults to GND (null routes it as traces instead).
  allow_bottom, via_cost, bottom_cost, bend_cost adjust the search. attempts=3
  and optimize=True allow choosing the lowest cost among multiple trials.
  max_ground_length optionally limits the length of a GND escape.
  protect_return lists top-only signals to route first over the reference
  polygon, clear of foreign copper on that layer and foreign through vias.
  return_margin reserves extra space to its edge and estimated cutouts.
  Ground connectivity and return coverage exclude the board-edge setback
  even if a planned pour polygon extends beyond the outline.
  through_pad_gap sets a minimum edge-to-edge gap to foreign non-GND PTHs.
  direct_first=True rechecks an aligned single-layer path against continuous
  geometry, eliminating raster-only bends without changing the clearance.
  seed_pairs maps a multi-terminal net to two unique pin names, e.g.
  {"VDD": ["U1.1", "U1.16"]}; route that connection before its branches.
  fanout_order="long_first" sorts two-pad IC-to-header branches by
  decreasing projected span after the listed priority nets.
  fanout_reserve maps early nets to a mil reserve: when routing these
  traces leave the package-side escapes of foreign elongated pads free.
  retry_grids may specify finer grids for a failed first set of trials.
  ripup_trials=0 disables local retry. A positive budget per blocked net
  tries removing nearby whole ordinary nets (ripup_group=2 maximum),
  rerouting the blocked net first and reconnecting every displaced net.
  Protect additional completed nets with ripup_locked. Plane ground and
  protect_return entries are always excluded from local removal.
  Only for auto_place.project previews: supply pad_layers by ref or ref.pin
  (top 1, bottom 2, PTH 12). Recompute with the measured layout before drawing.

This is a geometric trial, not electrical sign-off: check actual editor rules,
pours/reliefs, reference continuity, assembly and signal constraints separately.
"""
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from math import ceil, floor, hypot, isfinite, sqrt

import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point, Polygon, box


def require(ok, why):
    if not ok:
        raise ValueError(why)


def positive(x, label):
    require(type(x) in (int, float) and isfinite(x) and x > 0, f"Expected positive {label} in mil")
    return x


def pad_dimensions(p, layout, cfg, parts):
    ref, number = p["ref"], str(p["number"])
    key = ref + "." + number
    sizes = cfg.get("pad_sizes", {})
    dim = sizes.get(key, sizes.get(ref))
    if "w" in p and "h" in p:
        dim = p["w"], p["h"]
    elif "width" in p and "height" in p:
        dim = p["width"], p["height"]
    if dim is None:
        lib = cfg.get("footprints", {})
        fp = lib.get(ref, lib.get(parts.get(ref), {}))
        local = fp.get("pads", {}).get(number, [])
        if len(local) == 2 and "pad_size" in fp:
            local = [*local,*fp["pad_size"]]
        require(len(local) == 4, "Missing rotated pad size or footprint dimensions for " + key)
        angle = layout["placements"][ref][2]
        require(angle % 90 == 0, "Provide rotated pad envelope for " + key)
        dim = local[2:4] if angle % 180 == 0 else local[2:4][::-1]
    require(len(dim) == 2, "Expected [width,height] for " + key)
    return positive(dim[0], key), positive(dim[1], key)


@dataclass
class Copper:
    net: str
    layer: int
    geom: object
    radius: float
    kind: str


class NoPath(ValueError):
    def __init__(self, net, msg):
        self.net = net
        super().__init__(f"{net}: {msg}")


class Board:
    def __init__(self, plan, layout, cfg):
        self.cfg = cfg
        pcb = plan["pcb"]
        predicted = layout.get("predicted") is True
        layers = layout.get("layers",pcb["layers"] if predicted else None)
        require(pcb["layers"] in (2, 4) and layers == pcb["layers"], "Copper stack mismatch")
        require(not pcb.get("routes") and not pcb.get("vias"), "Only route a fresh placement")
        self.step = positive(cfg.get("grid", 5), "grid")
        self.gap = positive(cfg.get("clearance"), "clearance")
        self.edge = positive(cfg.get("edge"), "edge")
        self.width = positive(cfg.get("width"), "width")
        self.hole = positive(cfg.get("hole"), "hole")
        self.dia = positive(cfg.get("diameter"), "diameter")
        require(self.dia > self.hole, "Via diameter must exceed drill")
        self.bottom = cfg.get("allow_bottom", True)
        require(type(self.bottom) is bool, "Expected allow_bottom boolean")
        self.gnd = cfg.get("ground", "GND")
        self.vcost = positive(cfg.get("via_cost", 135), "via cost")
        self.bcost = positive(cfg.get("bottom_cost", 1.75), "bottom cost")
        require(self.bcost >= 1, "bottom_cost must be at least one")
        self.border = Polygon(pcb["outline"])
        require(self.border.is_valid and self.border.area > 0, "Invalid board outline")
        usable = self.border.buffer(-self.edge)
        effective = {}
        for spec in pcb.get("pours", []):
            boundary = Polygon(spec["polygon"])
            require(boundary.is_valid, "Invalid pour polygon")
            key = (spec["net"],spec["layer"])
            effective[key] = effective.get(key,False) or boundary.intersection(usable).area > 0
        for (net,layer), present in effective.items():
            require(present, f"pour {net} layer {layer}: no area inside board-edge setback")
        a,b,c,d = self.border.bounds
        # Padding permits fast flat-index 8-neighbour lookup at all legal nodes.
        s = self.step
        self.x0, self.y0 = floor(a/s)-1, floor(b/s)-1
        self.nx, self.ny = ceil(c/s)-self.x0+2, ceil(d/s)-self.y0+2
        self.area = self.nx * self.ny
        require(self.area <= cfg.get("max_cells", 1500000), "Routing grid too large")
        self.xvals = (np.arange(self.nx)+self.x0)*s
        self.yvals = (np.arange(self.ny)+self.y0)*s
        self.base = []
        self.pins = defaultdict(list)
        self.static = {}
        self.shadows = []
        self.fanout = cfg.get("fanout_reserve",{})
        self.extensions = defaultdict(list)
        envelopes = defaultdict(list)
        parts = {p["ref"]:p.get("footprint") for p in plan.get("parts", [])}
        hints = cfg.get("pad_layers",{})
        exclusions = []
        for coords in cfg.get("keepouts", []):
            xs,ys,xe,ye = coords
            require(all(type(v) in (int,float) and isfinite(v) for v in coords)
                    and xs<xe and ys<ye, "Invalid keepout")
            exclusions.append(box(xs,ys,xe,ye))
        for p in layout["pads"]:
            w,h = pad_dimensions(p,layout,cfg,parts)
            x,y = p["x"], p["y"]
            shape = box(x-w/2,y-h/2,x+w/2,y+h/2)
            key = p["ref"]+"."+str(p["number"])
            layer = p.get("layer")
            if layer is None and predicted:
                layer = hints.get(key,hints.get(p["ref"]))
            require(layer in (1,2,12), f"Missing or unsupported pad layer {key}")
            require(self.border.covers(shape), f"Pad outside outline: {key}")
            for i, region in enumerate(exclusions):
                require(not shape.intersects(region),
                        f"Pad envelope {key} intersects all-layer keepout {i}")
            require(shape.distance(self.border.boundary)>=self.edge-1e-6,
                    f"Pad envelope within edge setback: {key}")
            obj = Copper(p["net"],layer,shape,0,"pad")
            for previous in self.base:
                if previous.layer!=layer and 12 not in (previous.layer,layer):continue
                if obj.net and previous.net==obj.net:continue
                require(shape.distance(previous.geom)>=self.gap-1e-6,
                        f"Pad envelope clearance at {key} to {previous.net or 'NC'}")
            self.base.append(obj)
            if layer == 1:
                envelopes[p["ref"]].append(obj)
            if obj.net:
                self.pins[obj.net].append((x,y,layer,key,shape))
        require(self.pins, "No measured connected pads")
        widths = cfg.get("widths", {})
        require(isinstance(widths, dict), "widths must map exact net names to widths in mil")
        for net, width in widths.items():
            require(net in self.pins, f"widths: unknown pad net {net!r}, check spelling and spaces")
            positive(width, f"widths[{net!r}]")
        if "rules" in plan:
            actual = {pin[3]:net for net,pins in self.pins.items() for pin in pins}
            for net, group in plan["rules"]["groups"].items():
                for name in group["required"]:
                    require(actual.get(name)==net, "Unexpected pad or net: "+name)
            require(set(self.pins) <= set(plan["rules"]["groups"]), "Unplanned pad net")
        for net, length in self.fanout.items():
            positive(length,"fanout_reserve")
            require(net in self.pins, "Unknown early net for fanout_reserve")
            for pads in envelopes.values():
                if len(pads)<4:continue
                xmid = sum(p.geom.centroid.x for p in pads)/len(pads)
                ymid = sum(p.geom.centroid.y for p in pads)/len(pads)
                for p in pads:
                    if p.net==net or not p.net:continue
                    a,b,c,d=p.geom.bounds
                    if c-a>3*(d-b):
                        if (a+c)/2>xmid:a-=length
                        else:c+=length
                    elif d-b>3*(c-a):
                        if (b+d)/2>ymid:b-=length
                        else:d+=length
                    else:continue
                    self.extensions[net].append(Copper(p.net,1,box(a,b,c,d),0,"extension"))
        self.base.extend(Copper("",12,region,0,"keepout") for region in exclusions)
        self.plane = None
        if self.gnd and self.gnd in self.pins:
            plane_layers = [2] if pcb["layers"]==2 else [15,16,2]
            selected = [p for layer in plane_layers for p in pcb.get("pours", [])
                        if p["net"]==self.gnd and p["layer"]==layer]
            require(selected, "No planned bottom/inner ground pour. Set ground=null to route as traces.")
            self.plane_layer = selected[0]["layer"]
            # Merge only polygons on the chosen layer. Other layers cannot
            # bridge a gap without separately verified stitch connections.
            shapes,foreign = [],[]
            for p in pcb["pours"]:
                if p["layer"] != self.plane_layer:continue
                poly = Polygon(p["polygon"])
                require(poly.is_valid and poly.area>0,"Invalid pour on reference layer")
                (shapes if p["net"]==self.gnd else foreign).append(poly)
            self.plane = sh.union_all(shapes).intersection(self.border)
            if foreign:
                require(not cfg.get("protect_return"),"Protected routes need a single reference net")
                # Treat competing fills as unavailable instead of guessing native priority.
                self.plane = self.plane.difference(sh.union_all(foreign).buffer(self.gap))
            require(self.plane.is_valid and self.plane.area>0, "Invalid ground plane")
            # A drawn pour boundary can extend well past the legal copper.
            # Clip the reference once, before checking connectivity or margins.
            # Keep the original boundary for via fanout: its own drill mask
            # already enforces edge + radius directly, without an extra gap.
            clipped = self.plane.intersection(usable)
            # A tangential pour can leave just a line or point. Such contacts
            # cannot carry current or supply a polygonal reference boundary.
            self.reference = sh.union_all([p for p in sh.get_parts(clipped) if p.area>0])
            require(self.reference.is_valid and self.reference.area>0,
                    "No ground plane inside board-edge setback")
        self.seeds = cfg.get("seed_pairs",{})
        for net, pair in self.seeds.items():
            require(net in self.pins and not (net==self.gnd and self.plane is not None),
                    "Seed pair must refer to a trace-routed net")
            keys = [p[3] for p in self.pins[net]]
            require(isinstance(pair,list) and len(pair)==2 and pair[0]!=pair[1] and
                    all(keys.count(k)==1 for k in pair), "Missing or ambiguous seed pair on "+net)
        self.ripup_trials = cfg.get("ripup_trials",0)
        self.ripup_group = cfg.get("ripup_group",2)
        locked = cfg.get("ripup_locked",[])
        require(type(self.ripup_trials) is int and self.ripup_trials >= 0, "invalid ripup_trials")
        require(type(self.ripup_group) is int and self.ripup_group >= 1, "invalid ripup_group")
        require(isinstance(locked,list) and all(isinstance(n,str) and n in self.pins for n in locked)
                and len(set(locked)) == len(locked), "invalid ripup_locked")
        self.ripup_locked = set(locked)
        self.order = list(cfg.get("priority",[]))
        strategy = cfg.get("fanout_order","default")
        require(strategy in ("default","long_first"), "Invalid fanout_order")
        if strategy=="long_first":
            self.order.extend(self.fanout_order())
        require(set(self.order) <= self.pins.keys(), "Priority names must refer to measured pad nets")
        self.protect = cfg.get("protect_return",[])
        self.return_margin = cfg.get("return_margin",0)
        self.reference_gap = positive(cfg.get("through_pad_gap",self.gap),"through_pad_gap")
        require(isfinite(self.return_margin) and self.return_margin>=0,"Invalid return_margin")
        require(not self.protect or (self.plane is not None and self.gnd not in self.protect),
                "Return protection needs named signals and planned ground plane")
        require(not self.protect or self.plane_layer==(2 if layers==2 else 15),
                "Protected top routes need the adjacent reference layer")
        self.top_only = set(cfg.get("top_only",[])) | set(self.protect)
        require(self.top_only <= self.pins.keys(), "top_only names must refer to measured pad nets")

    def fanout_order(self):
        """Consider longer branches before shorter routes can block escape."""
        def lead(pin):
            a,b,c,d = pin[4].bounds
            return pin[2]==1 and max(c-a,d-b)>3*min(c-a,d-b)
        branches = []
        for net,pins in self.pins.items():
            if net in self.order or net==self.gnd or len(pins)!=2:continue
            if not any(lead(p) for p in pins) or not any(p[2]==12 for p in pins):continue
            a,b = pins
            span = abs(a[0]-b[0])+abs(a[1]-b[1])
            branches.append((-span,net))
        return [net for _,net in sorted(branches)]

    def xy(self, n):
        return [round(((n%self.nx)+self.x0)*self.step,5),
                round(((n%self.area//self.nx)+self.y0)*self.step,5)]

    def node(self,x,y):
        return (round(y/self.step)-self.y0)*self.nx+round(x/self.step)-self.x0

    def cuts_reference(self,net,ob):
        # The shadow of another top trace is a reservation, not a physical cut.
        return (net in self.protect and ob.layer in (12,self.plane_layer)
                and ob.net not in (self.gnd,net) and ob.kind!="shadow")

    def clearance(self, net, obstacle):
        # The adjacent GND cutout around a through pad can extend past the
        # ordinary track-to-pad gap. Do not shrink the base clearance.
        if self.cuts_reference(net,obstacle):
            gap=self.gap+self.return_margin
            if obstacle.layer==12 and obstacle.kind=="pad":
                return max(gap,self.reference_gap)
            return gap
        return self.gap

    def mask(self, net, radius, via=False):
        # A diagonal chord between grid nodes can cut across a round clearance.
        # Inflate by a bound on its sagitta. Recheck continuous geometry on commit.
        margin = 0.05
        if not via:
            r = min(self.gap,self.edge)+radius
            margin += sqrt(r*r+self.step*self.step/2)-r
        key = (radius,via)
        if key not in self.static:
            core = self.border.buffer(-(self.edge+radius+margin))
            sh.prepare(core)
            self.static[key] = ~sh.intersects_xy(core,self.xvals[None,:],self.yvals[:,None])
        blocked = np.repeat(self.static[key][None,:,:],1 if via else 2,axis=0)
        if not via and net in self.protect:
            core = self.reference.buffer(-(radius+self.return_margin+margin))
            sh.prepare(core)
            blocked[0] |= ~sh.intersects_xy(core,self.xvals[None,:],self.yvals[:,None])
        extensions = [] if via else self.extensions.get(net,[])
        for ob in self.base+self.dynamic+self.shadows+extensions:
            if ob.kind=="shadow" and not via and self.plane_layer!=2:continue
            if net==ob.net and not (via and ob.kind in ("pad","via")):
                continue
            shape = ob.geom.buffer(self.clearance(net,ob)+radius+ob.radius+margin, quad_segs=16)
            a,b,c,d = shape.bounds
            x0,x1 = self.xvals.searchsorted([a-1e-7,c+1e-7])
            y0,y1 = self.yvals.searchsorted([b-1e-7,d+1e-7])
            if x0==x1 or y0==y1:
                continue
            sh.prepare(shape)
            hit = sh.intersects_xy(shape, self.xvals[None,x0:x1],self.yvals[y0:y1,None])
            if via or ob.layer==12 or self.cuts_reference(net,ob):
                blocked[:,y0:y1,x0:x1] |= hit
            else:
                blocked[ob.layer-1,y0:y1,x0:x1] |= hit
        return blocked.reshape(-1)

    def terminals(self, pin, blocked, bottom):
        x,y,layer,key,shape = pin
        a,b,c,d = shape.bounds
        # The central half box is also inside an inscribed ellipse or oval.
        core = box(x-(c-a)/4,y-(d-b)/4,x+(c-a)/4,y+(d-b)/4)
        p = self.node(x,y)
        # Preserve regular 45-degree traces even with off-grid library pads.
        # Both ends must land strictly within the real pad envelope.
        for i in [0,1,2,3]:
            found = set()
            for dy in range(-i,i+1):
                for dx in range(-i,i+1):
                    if max(abs(dx),abs(dy))!=i:continue
                    m = p+dy*self.nx+dx
                    if not (0<=m<self.area and core.contains(Point(self.xy(m)))):continue
                    for l in ([1,2] if bottom else [1]):
                        v = m+(l-1)*self.area
                        if layer in (l,12) and not blocked[v]:
                            found.add(v)
            if found:
                return found
        raise NoPath(self.net,"No free grid terminal at "+key+"; check pad size, width, pitch and grid")

    def commit(self, path):
        if not path:return
        net, previous = self.net, path[0]
        points = [previous]
        last = None
        def finish():
            if len(points)<2:return
            xy = [self.xy(i) for i in points]
            layer = 1+points[0]//self.area
            self.add(Copper(net,layer,LineString(xy),self.w/2,"trace"))
            self.routes.append(dict(net=net,layer=layer,width=self.w,points=xy))
        for node in path[1:]:
            diff = node-previous
            if abs(diff)==self.area:
                finish()
                self.via(node)
                points = [node]
                last = None
            else:
                if diff==last:
                    points[-1]=node
                else:
                    points.append(node)
                last = diff
            previous=node
        finish()

    def via(self,node):
        x,y = self.xy(node)
        self.add(Copper(self.net,12,Point(x,y),self.dia/2,"via"))
        self.vias.append(dict(net=self.net,x=x,y=y,hole=self.hole,diameter=self.dia))

    def check(self,ob):
        if (not self.border.contains(ob.geom) or
                self.border.boundary.distance(ob.geom)<self.edge+ob.radius-1e-6):
            raise NoPath(self.net,"Copper violates edge setback")
        # Direct-path relaxation bypasses the raster; enforce the same corridor
        # on the continuous trace so it cannot reintroduce a reference gap.
        if ob.net in self.protect and (not self.reference.covers(ob.geom) or
                self.reference.boundary.distance(ob.geom)<self.return_margin+ob.radius-1e-6):
            raise NoPath(self.net,"Protected trace leaves planned reference plane")
        for other in self.base+self.dynamic+self.shadows:
            if other.kind=="shadow" and ob.layer!=12 and self.plane_layer!=2:continue
            if (other.layer!=12 and ob.layer!=12 and other.layer!=ob.layer
                    and not self.cuts_reference(ob.net,other)):continue
            if other.net==ob.net and not (ob.kind=="via" and other.kind in ("pad","via")):continue
            if ob.geom.distance(other.geom)<self.clearance(self.net,other)+ob.radius+other.radius-1e-6:
                raise NoPath(self.net,f"Insufficient clearance to {other.net} {other.kind}")
    def add(self,ob):
        self.check(ob)
        self.dynamic.append(ob)

    def direct(self,path,goals):
        """Remove grid inflation artifacts for an unobstructed straight link."""
        if len(path)<3 or any(n//self.area != path[0]//self.area for n in path):
            return path
        start,end = path[0],path[-1]
        x,y = start%self.nx,start//self.nx
        dx,dy = end%self.nx-x,end//self.nx-y
        count = max(abs(dx),abs(dy))
        if not count or (dx and dy and abs(dx)!=abs(dy)):return path
        step = (end-start)//count
        candidate = list(range(start,end+step,step))
        if candidate==path or any(n in goals for n in candidate[1:-1]):return path
        line = LineString([self.xy(start),self.xy(end)])
        try:
            self.check(Copper(self.net,1+start//self.area,line,self.w/2,"trace"))
        except NoPath:
            return path
        if start<self.area and any(line.distance(o.geom)<self.gap+self.w/2
                                   for o in self.extensions.get(self.net,[])):
            return path
        return candidate

    def find(self, starts, goals, blocked, via=None, ground=None):
        # Weighted A* on two aligned 8-neighbour grids. A layer change consumes
        # a real via; PTH terminals can join a tree from either layer directly.
        nx, area, s = self.nx,self.area,self.step
        offsets = (1,1+nx,nx,nx-1,-1,-1-nx,-nx,1-nx)
        moves = [(d,delta,s*(sqrt(2) if d%2 else 1)) for d,delta in enumerate(offsets)]
        closed = bytearray(blocked.tobytes())
        turn = self.cfg.get("bend_cost",12)
        if ground is None:
            tx = [n%nx for n in goals]
            ty = [(n%area)//nx for n in goals]
            left,right,low,high = min(tx),max(tx),min(ty),max(ty)
            use_top = any(n<area for n in goals)
            use_bot = any(n>=area for n in goals)

        def heuristic(n):
            if ground is not None:return 0
            y,x = divmod(n%area,nx)
            dx = max(0,x-right,left-x)
            dy = max(0,y-high,low-y)
            dist = max(dx,dy)+0.41421356*min(dx,dy)
            h = 1.08*s*dist
            if (n>=area and not use_bot) or (n<area and not use_top):
                h+=self.vcost
            return h

        parent = {n:None for n in starts}
        costs = {n:0 for n in starts}
        queue = []
        for n in sorted(starts):
            heappush(queue,(heuristic(n),0,n,-1))
        while queue:
            _,cost,n,direction = heappop(queue)
            if closed[n]:continue
            closed[n]=1
            if n in goals or (ground is not None and not ground[n%area]):
                answer = []
                while n is not None:
                    answer.append(n)
                    n=parent[n]
                return answer[::-1]
            factor = self.bcost if n>=area else 1
            for direct,change,weight in moves:
                m = n+change
                if closed[m]:continue
                delta = abs(direction-direct) if direction>=0 else 0
                diff = min(delta,8-delta)
                if diff>=3:continue
                c = cost + weight*factor + turn*diff*diff
                if c < costs.get(m,1e30):
                    costs[m]=c
                    parent[m]=n
                    heappush(queue,(c+heuristic(m),c,m,direct))
            if via is not None and not via[n%area]:
                m = n+area if n<area else n-area
                c = cost+self.vcost
                if not closed[m] and c < costs.get(m,1e30):
                    costs[m]=c
                    parent[m]=n
                    heappush(queue,(c+heuristic(m),c,m,-1))
        return None

    def ground_fanout(self, pins):
        # GND through pads land on the planned plane. For each SMD, find a
        # nearby clean via site on that plane, or a closer existing GND exit.
        blocked = self.mask(self.net, self.w/2)
        area = self.plane.buffer(-(self.dia/2+self.gap))
        sh.prepare(area)
        outside = ~sh.intersects_xy(area,self.xvals[None,:],self.yvals[:,None]).reshape(-1)
        exits = set()
        for pin in pins:
            x,y,layer,key,shape = pin
            if layer==12:
                if not self.plane.covers(Point(x,y)):
                    raise NoPath(self.net, "Ground through pad outside planned plane: "+key)
                exits.update(self.terminals(pin,blocked,True))
        drill = self.mask(self.net,self.dia/2,True) | outside
        for pin in pins:
            x,y,layer,key,shape=pin
            if layer==12:continue
            if layer==self.plane_layer and self.plane.covers(Point(x,y)):continue
            starts = self.terminals(pin,blocked,True)
            path = self.find(starts,exits,blocked,ground=drill)
            if not path:
                raise NoPath(self.net, "No ground exit for "+key)
            length = sum(hypot(a[0]-b[0],a[1]-b[1]) for a,b in
                         zip(map(self.xy,path),map(self.xy,path[1:])))
            if length>self.cfg.get("max_ground_length",float("inf")):
                raise NoPath(self.net, "Ground exit exceeds configured limit: "+key)
            self.commit(path)
            if path[-1] not in exits:
                self.via(path[-1])
                exits.add(path[-1])
                drill = self.mask(self.net,self.dia/2,True) | outside

    def signals(self, pins):
        if len(pins)<2:return
        bottom = self.bottom and self.net not in self.top_only
        blocked = self.mask(self.net,self.w/2)
        via = self.mask(self.net,self.dia/2,True) if bottom else None
        terms = [self.terminals(p,blocked,bottom) for p in pins]
        def distance(i,j):
            return hypot(pins[i][0]-pins[j][0],pins[i][1]-pins[j][1])
        _,first,_ = min((distance(i,j),i,j) for i in range(len(pins)) for j in range(i+1,len(pins)))
        pair = self.seeds.get(self.net)
        if pair:
            keys = [p[3] for p in pins]
            first,second = (keys.index(k) for k in pair)
        active = {first}
        goals = terms[first].copy()
        todo = set(range(len(pins)))-active
        while todo:
            order = sorted(todo, key=lambda i:(min(distance(i,j) for j in active),i))
            if pair and len(active)==1:
                order = [second]
            for i in order:
                path = self.find(terms[i],goals,blocked,via)
                if path:break
            if not path:
                raise NoPath(self.net,"Unreachable "+", ".join(pins[i][3] for i in order))
            old_count = len(self.vias)
            if self.cfg.get("direct_first"):
                path = self.direct(path,goals)
            self.commit(path)
            active.add(i)
            todo.remove(i)
            goals.update(path)
            goals.update(terms[i])
            if len(self.vias)!=old_count and todo:
                via = self.mask(self.net,self.dia/2,True)

    def plane_check(self):
        if self.plane is None:return
        # Conservative connectivity screen of a proposed plane, before native
        # thermal spokes, fill rules, and actual editor DRC are available.
        cuts, ground = [], []
        for ob in self.base+self.dynamic:
            if ob.layer not in (12,self.plane_layer):continue
            if ob.net==self.gnd:
                ground.append(ob.geom.centroid)
            else:
                cuts.append(ob.geom.buffer(self.gap+ob.radius))
        live = self.reference.difference(sh.union_all(cuts))
        regions = list(sh.get_parts(live))
        main = next((area for area in regions if all(area.covers(p) for p in ground)),None)
        if main is None:
            raise NoPath(self.gnd,"Ground plane fragmented by planned copper or clearance")
        # The protected signal's own through pads can cut holes in the plane.
        # Only flag surviving copper that cannot reach the ground anchors.
        for island in regions:
            if island is main:continue
            for shadow in self.shadows:
                if shadow.geom.distance(island)<shadow.radius-1e-6:
                    raise NoPath(shadow.net,"Protected trace projects onto a reference island")

    def _route_net(self, net, turn):
        self.net=net
        self.w=positive(self.cfg.get("widths",{}).get(net,self.width),net+" width")
        pins=self.pins[net]
        if turn%2:pins=pins[::-1]
        if net==self.gnd and self.plane is not None:
            if turn>=2 and pins:
                k=(turn//2)%len(pins)
                pins=pins[k:]+pins[:k]
            self.ground_fanout(pins)
        else:
            self.signals(pins)
            if net in self.protect:
                self.shadows.extend(Copper(net,2,o.geom,o.radius+self.return_margin,"shadow")
                                    for o in self.dynamic if o.net==net and o.kind=="trace")

    def _neighbors(self, net):
        """Rank possible blockers by distance to the pin hull and pin escapes."""
        pins = [p[4] for p in self.pins[net]]
        ends = sh.union_all(pins)
        hull = ends.convex_hull
        distances = {}
        frozen = self.ripup_locked | set(self.protect) | {net,self.gnd}
        for ob in self.dynamic:
            if ob.net in frozen:
                continue
            d = (max(0, ob.geom.distance(hull)-ob.radius),
                 max(0, ob.geom.distance(ends)-ob.radius))
            distances[ob.net] = min(distances.get(ob.net,d),d)
        return sorted(distances,key=lambda n:(distances[n],n))

    def _retry_local(self, net, turn):
        """Transactional whole-net rip-up. Never reuse a failed tree prefix."""
        if net == self.gnd or net in self.protect:
            return False
        neighbors = self._neighbors(net)
        original = self.routes,self.vias,self.dynamic,self.net,self.w
        budget = self.ripup_trials
        for start in range(len(neighbors)):
            for count in range(1,min(self.ripup_group,len(neighbors)-start)+1):
                if budget <= 0:
                    return False
                budget -= 1
                removed = neighbors[start:start+count]
                omit = {net,*removed}
                self.routes = [r for r in original[0] if r["net"] not in omit]
                self.vias = [v for v in original[1] if v["net"] not in omit]
                self.dynamic = [o for o in original[2] if o.net not in omit]
                # Only ordinary nets are retried. Protected shadows, reference
                # ground fanout, fixed copper, keepouts and pad masks stay intact.
                accepted = False
                try:
                    self._route_net(net,turn)
                    for displaced in removed:
                        self._route_net(displaced,turn)
                    self.plane_check()
                    accepted = True
                    return True
                except NoPath:
                    pass
                finally:
                    if not accepted:
                        self.routes,self.vias,self.dynamic,self.net,self.w = original
        return False

    def solve(self, *, verify_solution=None):
        attempts = self.cfg.get("attempts",3)
        require(type(attempts) is int and attempts>=1, "Invalid attempt count")
        ordinary = set(self.pins)
        if self.plane is not None:ordinary.remove(self.gnd)
        failures, found, move_first = [], [], []
        for turn in range(attempts):
            self.routes,self.vias,self.dynamic,self.shadows = [],[],[],[]
            def span(net):
                pts=self.pins[net]
                return sum(max(p[k] for p in pts)-min(p[k] for p in pts) for k in [0,1])
            by_span = sorted(ordinary,key=lambda n: (span(n),n),reverse=(turn%2==1))
            first = [n for n in self.order if n in ordinary]
            if turn>=2 and by_span:
                # Rotate the ordinary nets to avoid cycling the same two orders.
                shift=(turn//2)%len(by_span)
                by_span = by_span[shift:]+by_span[:shift]
            # Retry a blocked protected net before its peers. Never give an
            # ordinary trace first claim on a protected corridor.
            protected = list(dict.fromkeys([n for n in move_first if n in self.protect]+list(self.protect)))
            if turn and protected and not any(n in self.protect for n in move_first):
                k=turn%len(protected)
                protected=protected[k:]+protected[:k]
            batch = list(dict.fromkeys(protected+move_first+first+by_span))
            if self.plane is not None:batch.insert(0,self.gnd)
            try:
                for net in batch:
                    try:
                        self._route_net(net,turn)
                    except NoPath:
                        if not self.ripup_trials or not self._retry_local(net,turn):
                            raise
                self.plane_check()
            except NoPath as err:
                failures.append(str(err))
                if err.net in ordinary:
                    move_first = [err.net]+[n for n in move_first if n!=err.net]
                elif self.net==self.gnd and not any(o.net!=self.gnd for o in self.dynamic):
                    # An early fanout failure with one SMD has no alternate order.
                    # Continue with the next configured grid, never relax spacing.
                    if sum(p[2]!=12 for p in self.pins[self.gnd])<=1:break
                elif self.plane_layer==2:
                    # An ordinary bottom trace can split the planned reference plane.
                    self.bcost*=1.6
                continue
            solution = dict(routes=self.routes, vias=self.vias)
            if verify_solution is not None:
                try:
                    verify_solution(solution)
                except ValueError as err:
                    failures.append(f"attempt {turn+1}: {err}")
                    continue
            score = self.vcost*len(self.vias)+sum(o.geom.length*(self.bcost if o.layer==2 else 1)+
                        8*(len(o.geom.coords)-2) for o in self.dynamic if o.kind=="trace")
            found.append((score,solution))
            if not self.cfg.get("optimize",False):break
        if not found:
            raise NoPath("Routing failed after "+str(attempts)+" attempts"," | ".join(failures))
        return min(found,key=lambda item:item[0])[1]


def route(plan, layout, config, *, verify_solution=None):
    """Return new routes and vias from a clean layout. Inputs are not mutated.

    Optional verify_solution(solution) inspects each completed candidate without
    modifying it. Raise ValueError to exclude it and try the remaining attempts
    or configured retry grids. Other exceptions propagate to the caller.
    """
    failures = []
    for step in [config.get("grid",5), *config.get("retry_grids",[])]:
        try:
            return Board(plan,layout,{**config, "grid":step}).solve(verify_solution=verify_solution)
        except NoPath as problem:
            failures.append(f"grid {step} mil: {problem}")
    raise ValueError(" / ".join(failures))

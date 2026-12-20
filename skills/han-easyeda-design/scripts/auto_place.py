"""Offline top-side placement for small boards. No EDA writes.

place(plan, config) returns a replacement PCB placements dict. project(plan,
config, placements) predicts pad locations for *offline* routing trials only.
Use actual layout.json to verify pad geometry before drawing traces.

All distances in mil, Y up, CCW degrees. Config:
  footprints keyed by designator or footprint name. Use size [w,h] (centered)
  or bbox [xmin,ymin,xmax,ymax] relative to the unrotated anchor. Each pads
  mapping is pin number to [x,y] or [x,y,width,height] in that same frame.
  Supply actual courtyards, including insertion space where needed.
  fixed maps refs to [x,y,angle]. order lists early movable refs.
  near contains [endpoint,endpoint,weight] or adds a max distance in mil.
  Endpoints use R1.1 for a pad or R1 for an anchor. Include both supply and
  return targets as applicable. net_weights tunes automatic net attraction.
  zones and limits map refs to preferred and mandatory anchor boxes.
  zone_weight (default 20) scales the soft preference only. Zero disables it.
  Optional edge_ports maps refs to {"outward":[0,-1],"opening":[0,-140],
  "edge":"right","max_inset":45}. Supply the outward axial unit vector and
  opening center from the unrotated footprint's mechanical drawing. The edge
  is left/right/top/bottom on a rectangular board. Distances are in mil.
  These checks cover facing and opening-center inset only. Check the mating
  envelope, cable path and enclosure separately.
  corridor_costs maps two-pin nets to the added routing cost (mil equivalent)
  of covering a direct span between already placed terminals. "*" is an
  optional fallback for other two-pin nets. corridor_margin expands each box.
  This is a soft congestion estimate, not an actual trace or copper keepout.
  pcb.labels[] and pcb.designators[ref] may add reserve_mil [width,height]
  to reserve measured top markings as placement keepouts around their centres.
  keepouts is a list of absolute exclusion boxes. gap (also to keepouts)
  and edge default to zero; select them for the assembly and fabrication.
  grid controls sampling. rotations maps ref to allowed quarter-turn angles.
  Placement options can also be nested under "placement" in a combined
  placement/routing config. Top-level options override nested ones.
  snap=True adds pad-aligned trials to the grid. If no sampled pose fits,
  retry the part at legal window and obstacle setback boundaries. Search is
  bounded. A failed search is not a proof that the placement is impossible.
"""
from collections import defaultdict
import math

import numpy as np
import shapely as sh


def require(ok, why):
    if not ok:
        raise ValueError(why)


def num(v, key, lower=None):
    require(type(v) in (int, float) and math.isfinite(v) and (lower is None or v >= lower),
            f"invalid {key}: {v!r}")
    return v


def vector(v, n, key):
    require(isinstance(v, (tuple, list)) and len(v) == n, f"{key}: expected {n} numbers")
    return tuple(num(k, key) for k in v)


def box(b, key, positive=False):
    x, y, u, v = vector(b, 4, key)
    require((x < u and y < v) if positive else (x <= u and y <= v), f"invalid box {key}")
    return x, y, u, v


def angle(a):
    require(num(a, "angle") % 90 == 0, "only quarter turns supported")
    return int(a % 360)


def rotate(x, y, a):
    return ((x, y), (-y, x), (-x, -y), (y, -x))[a // 90]


def _edge_ports(outline, refs, specs, lib=None):
    """Turn each measured local opening into a board-space anchor window."""
    require(isinstance(specs, dict) and specs, "expected nonempty edge_ports")
    require(specs.keys() <= refs.keys(), "unknown part in edge_ports")
    require(outline.is_valid and math.isfinite(outline.area) and outline.area > 0 and
            outline.equals(sh.box(*outline.bounds)), "edge_ports require a rectangular board")
    normals = {"left":(-1,0), "right":(1,0), "bottom":(0,-1), "top":(0,1)}
    ports = {}
    for ref, spec in specs.items():
        require(isinstance(spec, dict) and set(spec) == {"edge","opening","outward","max_inset"},
                f"{ref} edge_ports requires edge, opening, outward and max_inset")
        side = spec["edge"]
        require(isinstance(side, str) and side in normals, f"{ref}: invalid board edge")
        local = vector(spec["outward"], 2, f"{ref} outward")
        require(local in normals.values(), f"{ref}: outward must be an axial unit vector")
        px, py = vector(spec["opening"], 2, f"{ref} opening")
        if lib is not None:
            l, b, r, t = lib[ref][0][0]
            require(l <= px <= r and b <= py <= t, f"{ref}: opening outside local envelope")
        cap = num(spec["max_inset"], f"{ref} max_inset", 0)
        normal = normals[side]
        a = next(a for a in (0,90,180,270) if rotate(*local,a) == normal)
        offset = rotate(px,py,a)
        axis = 0 if normal[0] else 1
        sign = normal[axis]
        # Restrict the opening to the band just inside the requested edge,
        # then translate the band back to allowed anchor coordinates.
        bounds = list(outline.bounds)
        boundary = bounds[axis+2 if sign > 0 else axis]
        bounds[axis] = max(bounds[axis], boundary-cap)
        bounds[axis+2] = min(bounds[axis+2], boundary+cap)
        window = tuple(v-offset[i%2] for i,v in enumerate(bounds))
        ports[ref] = dict(edge=side, angle=a, offset=offset, window=window,
                          boundary=boundary, axis=axis, sign=sign, max_inset=cap)
    return ports


def _port_result(ref, pose, port):
    x, y, a = vector(pose, 3, ref)
    require(angle(a) == port["angle"], f"{ref} opening does not face {port['edge']} edge")
    l, b, r, t = port["window"]
    require(l <= x <= r and b <= y <= t, f"{ref} opening outside permitted {port['edge']} edge inset")
    opening = [x+port["offset"][0], y+port["offset"][1]]
    inset = port["sign"]*(port["boundary"]-opening[port["axis"]])
    return dict(edge=port["edge"], opening_mil=opening, inset_mil=inset,
                max_inset_mil=port["max_inset"])


def check_edge_ports(outline, placements, edge_ports):
    """Check top-side poses (including existing boards) without requiring a pad map.

    Only the supplied opening centers and outward directions are tested. No
    local envelope, mating clearance or other unspecified ports are inferred.
    """
    board = sh.Polygon(outline)
    ports = _edge_ports(board, placements, edge_ports)
    results = {}
    for ref, port in ports.items():
        pose = placements[ref]
        results[ref] = _port_result(ref, pose, port)
        require(board.covers(sh.Point(pose[:2])), f"{ref}: anchor outside board")
    return results


def shifted(b, x, y):
    return b[0] + x, b[1] + y, b[2] + x, b[3] + y


def ref_of(endpoint):
    return endpoint.split(".", 1)[0]


def from_geometry(plan, by_code):
    """Normalize LIB_Footprint.getGeometry responses indexed by supplier code.

    Each item may be the geometry directly or {"f": geometry}. fullBBox is a
    starting envelope, not a certified assembly courtyard. Per-pad bbox already
    includes local pad rotation. Mixed-layer, nonplated and duplicated numbers
    require an explicit physical pad mapping outside this shorthand.
    """
    result = {"footprints":{}, "pad_layers":{}}

    def bounds(values, name):
        return box([values[k] for k in ("minX","minY","maxX","maxY")], name, True)

    for part in plan["parts"]:
        ref, code = part["ref"], part["code"]
        require(ref not in result["footprints"] and code in by_code, f"missing or ambiguous geometry for {ref}")
        item = by_code[code]
        data = item.get("f", item)
        bbox = bounds(data["fullBBox"], ref)
        pads, layers = {}, set()
        for p in data["pads"]:
            raw = p.get("padNumber")
            key = str(raw)
            require(raw is not None and key.strip() and key not in pads, f"ambiguous pad {ref}.{key}")
            x, y = num(p["x"], ref), num(p["y"], ref)
            l, b, r, t = bounds(p["bbox"], ref)
            require(l <= x <= r and b <= y <= t, f"off-center pad requires review: {ref}.{key}")
            # Use symmetric extents about the actual electrical center, even if
            # the geometry is offset. Do not rotate library pad boxes twice.
            pads[key] = [x, y, 2*max(x-l,r-x), 2*max(y-b,t-y)]
            if p.get("holeType") or p.get("holeDiameter"):
                require(p.get("plated") is True and {1,2} <= set(p["layerIds"]),
                        f"unsupported hole {ref}.{key}")
                layers.add(12)
            else:
                require(p["layerIds"] == [1], f"unsupported pad layer {ref}.{key}")
                layers.add(1)
        require(len(layers) == 1, f"mixed or empty pad layers for {ref}")
        result["footprints"][ref] = dict(bbox=list(bbox), pads=pads)
        result["pad_layers"][ref] = layers.pop()
    return result


def footprint(spec, ref):
    if "bbox" in spec:
        l, b, r, t = box(spec["bbox"], ref, True)
    else:
        w, h = vector(spec.get("size"), 2, f"{ref} size")
        require(min(w, h) > 0, f"invalid {ref} size")
        l, b, r, t = -w/2, -h/2, w/2, h/2
    pads = {}
    for pin, p in spec["pads"].items():
        key = ref + "." + str(pin)
        require(key not in pads and str(pin), f"ambiguous pad {key}")
        require(isinstance(p, (tuple, list)) and len(p) in (2, 4), f"invalid pad {key}")
        x, y = vector(p[:2], 2, key)
        size = p[2:] if len(p) == 4 else spec.get("pad_size")
        w = h = 0
        if size is not None:
            w, h = vector(size, 2, key)
            require(min(w, h) > 0, f"invalid pad dimensions {key}")
        # Never allow a body-only box to clip the specified pad envelope.
        l, b, r, t = min(l, x-w/2), min(b, y-h/2), max(r, x+w/2), max(t, y+h/2)
        pads[key] = (x, y, w, h)
    views = {}
    for a in (0, 90, 180, 270):
        x1, y1 = rotate(l, b, a)
        x2, y2 = rotate(r, t, a)
        views[a] = ((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)),
                    {k: (*rotate(x, y, a), *((h, w) if a % 180 else (w, h)))
                     for k, (x, y, w, h) in pads.items()})
    return views


def _settings(config):
    nested = config.get("placement", {})
    require(isinstance(nested, dict), "placement config must be an object")
    return {**nested, **config}


def _library(plan, cfg):
    specs = cfg["footprints"]
    lib = {}
    for part in plan["parts"]:
        ref = part["ref"]
        require(ref not in lib, f"duplicate part {ref}")
        spec = specs.get(ref, specs.get(part.get("footprint")))
        require(isinstance(spec, dict), f"missing footprint geometry for {ref}")
        lib[ref] = footprint(spec, ref)
    require(lib, "missing parts")
    nets = {}
    for net, group in plan["rules"]["groups"].items():
        for key in group["required"]:
            require(key not in nets, f"ambiguous net for {key}")
            nets[key] = net
    for key in [*nets, *plan["rules"].get("no_connect", [])]:
        ref = ref_of(key)
        require(ref in lib and key in lib[ref][0][1], f"missing numbered pad {key}")
    return lib, nets


def check_pin_roles(plan, config):
    """For a complete new board, every numbered pad needs an explicit decision."""
    lib, nets = _library(plan, _settings(config))
    pins = {key for view in lib.values() for key in view[0][1]}
    unassigned = pins.difference(nets, plan["rules"].get("no_connect", []))
    require(not unassigned, "Numbered pads missing connection or explicit NC: " +
            ", ".join(sorted(unassigned)) + ". Review the pinout before routing.")


def project(plan, config, placements):
    """Predict pad centers from measured library geometry, no PCB mutations."""
    config = _settings(config)
    lib, nets = _library(plan, config)
    require(placements.keys() == lib.keys(), "placement set mismatch")
    if "edge_ports" in config:
        ports = _edge_ports(sh.Polygon(plan["pcb"]["outline"]), lib, config["edge_ports"], lib)
        for ref, port in ports.items():
            _port_result(ref, placements[ref], port)
    pads = []
    for ref in lib:
        x, y, a = vector(placements[ref], 3, ref)
        for key, (dx, dy, w, h) in lib[ref][angle(a)][1].items():
            pin = key.split(".", 1)[1]
            p = dict(ref=ref, number=pin, net=nets.get(key, ""),
                     x=round(x+dx, 6), y=round(y+dy, 6))
            if w and h:
                p.update(width=w, height=h)
            pads.append(p)
    return dict(placements=placements, pads=pads, predicted=True)


def _pad_size(pad, goal, key):
    # The native receipt may contain only centers. If dimensions are supplied
    # the router uses them in board axes, so check both supported spellings.
    size = (goal["width"], goal["height"]) if "width" in goal else None
    for w, h in (("w", "h"), ("width", "height")):
        if w in pad or h in pad:
            measured = vector([pad.get(w), pad.get(h)], 2, f"pad dimensions {key}")
            require(min(measured) > 0 and (size is None or measured == size),
                    f"pad dimensions changed for {key}")
            size = measured
    return size or (0, 0)


def verify_layout(plan, config, layout, tolerance=0.1):
    """Check layout.json against the intended placement and footprint transforms.

    tolerance is the largest allowed coordinate error per axis in mil. It is a
    readback allowance only. Hard body/edge and near constraints stay unchanged.
    """
    config = _settings(config)
    num(tolerance, "coordinate tolerance", 0)
    require(not layout.get("predicted"), "predicted pads cannot verify an actual layout")
    expected = plan["pcb"]["placements"]
    measured = layout["placements"]
    require(measured.keys() == expected.keys(), "measured placement set changed")
    require(set(config.get("fixed", {})) <= measured.keys(), "unknown part in fixed")
    if "layers" in plan["pcb"]:
        layers = plan["pcb"]["layers"]
        require(layout.get("layers") == layers, "measured layer count changed")
        if "layerIds" in layout:
            ids = layout["layerIds"]
            require(isinstance(ids, list) and all(type(i) is int for i in ids) and
                    sorted(ids) == {2:[1,2], 4:[1,2,15,16]}.get(layers), "measured layer IDs changed")
    for ref, pose in measured.items():
        x, y, a = vector(pose, 3, ref)
        u, v, b = vector(expected[ref], 3, ref)
        require(angle(a) == angle(b) and max(abs(x-u), abs(y-v)) <= tolerance,
                f"placement changed for {ref}")
        if ref in config.get("fixed", {}):
            fx, fy, fa = vector(config["fixed"][ref], 3, ref)
            require((x, y, angle(a)) == (fx, fy, angle(fa)), f"fixed placement changed for {ref}")
    predicted = project(plan, config, expected)
    targets = {p["ref"]+"."+p["number"]:p for p in predicted["pads"]}
    hints = config.get("pad_layers", {})
    require(isinstance(hints, dict) and hints.keys() <= (measured.keys() | targets.keys()),
            "unknown target in pad_layers")
    require(all(type(v) is int and v in (1,2,12) for v in hints.values()), "invalid pad_layers")
    # Keep the original courtyard. Expand it for measured pad edges that
    # shifted inside the readback tolerance, in local footprint coordinates.
    specs, locked = config["footprints"], {}
    for part in plan["parts"]:
        ref = part["ref"]
        spec = specs.get(ref, specs.get(part.get("footprint")))
        locked[ref] = dict(spec, bbox=footprint(spec, ref)[0][0])
    observed = {ref:pose[:2] for ref,pose in measured.items()}
    seen_ids = set()
    worst = 0.0
    for p in layout["pads"]:
        ref = p["ref"]
        key = ref + "." + str(p["number"])
        require(key in targets, f"unknown or duplicate measured pad {key}")
        require(p.get("id") and p["id"] not in seen_ids, f"invalid physical identifier for {key}")
        seen_ids.add(p["id"])
        goal = targets.pop(key)
        x, y = num(p["x"], key), num(p["y"], key)
        observed[key] = [x, y]
        delta = max(abs(x-goal["x"]), abs(y-goal["y"]))
        worst = max(worst, delta)
        require(delta <= tolerance, f"pad position changed for {key} by {delta:.4f} mil on one axis")
        require(p["net"] == goal["net"], f"pad net changed for {key}")
        layer = p.get("layer")
        require(type(layer) is int and layer in (1,2,12) and
                layer == hints.get(key, hints.get(ref, layer)), f"pad layer changed for {key}")
        w, h = _pad_size(p, goal, key)
        ax, ay, a = measured[ref]
        dx, dy = rotate(x-ax, y-ay, angle(-a))
        if a % 180:
            w, h = h, w
        l, b, r, t = locked[ref]["bbox"]
        locked[ref]["bbox"] = min(l,dx-w/2), min(b,dy-h/2), max(r,dx+w/2), max(t,dy+h/2)
    require(not targets, "missing measured pads: " + ", ".join(sorted(targets)))
    # Validate the plan with its own anchors and library offsets. The actual
    # distances below use only readback coordinates. Combining a rounded anchor
    # with a nominal pad offset can invent a violation or conceal a bad plan.
    if config.get("near"):
        place(plan, {**config, "fixed": expected})
    distances = []
    for row in config.get("near", []):
        a, b, _ = row[:3]
        distance = math.dist(observed[a], observed[b])
        if len(row) == 4:
            require(distance <= row[3], f"measured near distance exceeded for {a} and {b}")
        distances.append(dict(pair=[a, b], center_distance_mil=round(distance, 6)))
    place(plan, {**config, "fixed": measured, "footprints": locked, "near": []})
    result = dict(status="match", parts=len(measured), pads=len(seen_ids), near=distances,
                  max_axis_error_mil=round(worst, 6), tolerance_mil=tolerance,
                  scope="top-side boxes, poses, numbered pads, assigned nets and requested center distances")
    reserved = reserved_silk(plan["pcb"])
    if reserved:
        result["top_silk_reservations_mil"] = {k:list(v.bounds) for k,v in reserved.items()}
        result["scope"] += ", declared top marking boxes against placement envelopes"
    if "edge_ports" in config:
        result["edge_ports"] = check_edge_ports(plan["pcb"]["outline"], measured, config["edge_ports"])
        result["scope"] += ", specified port facing and inset against planned outline only"
    return result


def _clear(x, y, bbox, obstacles, gap):
    l, b, r, t = bbox
    good = np.ones_like(x, dtype=bool)
    for u, v, s, z in obstacles:
        good &= ((x+r+gap <= u) | (x+l-gap >= s) | (y+t+gap <= v) | (y+b-gap >= z))
    return good


def _cost(x, y, links, zone, center, zone_weight=20):
    # Estimate extension to the nearest same-net terminal in an octilinear
    # routing metric. Explicit near relationships always bind to their target.
    costs = 0.002 * np.hypot(x-center[0], y-center[1])
    if zone and zone_weight:
        l, b, r, t = zone
        outside = np.hypot(np.maximum(np.maximum(l-x, x-r), 0),
                           np.maximum(np.maximum(b-y, y-t), 0))
        costs += zone_weight * outside
        costs += (zone_weight / 100) * np.hypot(x-(l+r)/2, y-(b+t)/2)
    for goals, weight, limit in links:
        shortest = np.inf
        for u, v in goals:
            dx, dy = np.abs(x-u), np.abs(y-v)
            distance = np.maximum(dx, dy) + (math.sqrt(2)-1)*np.minimum(dx, dy)
            shortest = np.minimum(shortest, distance)
        costs += weight*shortest
        if limit is not None:
            u, v = goals[0]
            costs[np.hypot(x-u, y-v) > limit] = np.inf
    return costs


def _crosses(x, y, shape, a, b, margin):
    """Vectorized AABB vs direct pad span. This is a congestion estimate only."""
    l, d, r, t = shape
    # Separating axes of a segment and an axis-aligned box are the two board
    # axes and the normal to the segment. Boundary contact counts as a hit.
    dx, dy = b[0]-a[0], b[1]-a[1]
    cross = dx*(y+(t+d)/2-a[1]) - dy*(x+(r+l)/2-a[0])
    radius = abs(dx)*((t-d)/2+margin) + abs(dy)*((r-l)/2+margin)
    return ((x+r+margin >= min(a[0],b[0])) & (x+l-margin <= max(a[0],b[0]))
            & (y+t+margin >= min(a[1],b[1])) & (y+d-margin <= max(a[1],b[1]))
            & (np.abs(cross) <= radius))


def _axis(lo, hi, step, exact):
    if lo > hi:
        return np.array([])
    count = math.floor(hi/step) - math.ceil(lo/step) + 1
    require(count <= 100_000, "oversized grid axis")
    ticks = (np.arange(count) + math.ceil(lo/step))*step
    # Rounding after clipping can move even a valid metric anchor outside
    # its hard limits. Keep exact snaps, and sample a sub-grid window directly.
    ticks = ticks[(ticks >= lo) & (ticks <= hi)]
    extras = [v for v in exact if lo <= v <= hi]
    if not len(ticks):
        extras.extend((lo, hi))
    return np.unique(np.concatenate((ticks, extras)))

def reserved_silk(pcb):
    """Top labels with explicit, measured centre-aligned envelopes in board mil."""
    entries = [(f"label {i} {row.get('text','')}",row)
               for i,row in enumerate(pcb.get("labels", []))]
    entries.extend(("designator "+ref,row) for ref,row in pcb.get("designators", {}).items())
    if not any("reserve_mil" in row for _,row in entries):
        return {}
    outline = sh.Polygon(pcb["outline"])
    boxes = {}
    anchors = {name:vector([row.get("x"),row.get("y")], 2, name) for name,row in entries}
    for name,row in entries:
        if "reserve_mil" not in row:
            continue
        w,h = vector(row["reserve_mil"], 2, "silk envelope "+name)
        require(min(w,h)>0, f"invalid silk envelope for {name}")
        x,y = anchors[name]
        area = sh.box(x-w/2,y-h/2,x+w/2,y+h/2)
        require(area.area > 0 and outline.covers(area), f"silk envelope outside board: {name}")
        for other,geom in boxes.items():
            require(not area.intersects(geom), f"reserved silk collision: {other} and {name}")
        for other,xy in anchors.items():
            if other != name:
                require(not area.covers(sh.Point(xy)), f"silk anchor {other} inside reservation for {name}")
        boxes[name] = area
    return boxes


def place(plan, config):
    """Return candidate placements without editing the plan or invoking EDA."""
    config = _settings(config)
    lib, nets = _library(plan, config)
    outline = sh.Polygon(plan["pcb"]["outline"])
    require(outline.is_valid and math.isfinite(outline.area) and outline.area > 0, "invalid board outline")
    left, bottom, right, top = outline.bounds
    rectangular = outline.equals(sh.box(*outline.bounds))
    ports = _edge_ports(outline, lib, config["edge_ports"], lib) if "edge_ports" in config else {}
    center = outline.centroid.coords[0]
    sh.prepare(outline)
    gap = num(config.get("gap", 0), "gap", 0)
    edge = num(config.get("edge", 0), "edge", 0)
    step = num(config.get("grid", 10), "grid", 1e-5)
    snap = config.get("snap", True)
    require(type(snap) is bool, "snap must be boolean")
    zone_weight = num(config.get("zone_weight", 20), "zone_weight", 0)
    budget = config.get("budget", 300)
    require(type(budget) is int and budget > 0, "invalid placement search budget")
    obstacles = [box(k, "keepout", True) for k in config.get("keepouts", [])]
    obstacles.extend(area.bounds for area in reserved_silk(plan["pcb"]).values())
    fixed = config.get("fixed", {})
    order = config.get("order", [])
    require(isinstance(order, list) and len(order) == len(set(order)), "invalid placement order")
    require(set(order) <= lib.keys(), "unknown part in order")
    for key in ("fixed", "rotations", "zones", "limits"):
        require(set(config.get(key, {})) <= lib.keys(), f"unknown part in {key}")
    zones = {r:box(b,r) for r,b in config.get("zones", {}).items()}
    limits = {r:box(b,r) for r,b in config.get("limits", {}).items()}
    weights = {n:num(w,n,0) for n,w in config.get("net_weights", {}).items()}
    require(set(weights) <= set(nets.values()), "unknown weighted net")
    penalty = {n:num(w,n,0) for n,w in config.get("corridor_costs", {}).items()}
    margin = num(config.get("corridor_margin", 0), "corridor margin", 0)
    pairs = {net:g["required"] for net,g in plan["rules"]["groups"].items() if len(g["required"]) == 2}
    require(set(penalty) - {"*"} <= pairs.keys(), "corridor costs require two-pin nets")
    near = defaultdict(list)
    for rel in config.get("near", []):
        require(len(rel) in (3, 4), "expected [endpoint,endpoint,weight,optional_max_mil]")
        p, q, w = rel[:3]
        cap = num(rel[3], "max distance", 0) if len(rel) == 4 else None
        require(ref_of(p) != ref_of(q), f"near endpoints belong to one part: {p}, {q}")
        for a, b in ((p,q),(q,p)):
            ref = ref_of(a)
            require(ref in lib and (ref == a or a in lib[ref][0][1]), f"unknown near target {a}")
            near[ref].append((a, b, num(w, "near weight", 0), cap))

    def area(ref):
        u, v, s, z = lib[ref][0][0]
        return (s-u)*(z-v)

    sequence = [r for r in order if r not in fixed]
    left_over = set(lib) - set(sequence) - set(fixed)
    while left_over:
        # Start with a large IC, then constrained satellites. Preserve explicit order.
        def priority(r):
            w = sum(w for _, b, w, _ in near[r] if ref_of(b) not in left_over)
            return (-bool(r in limits or r in ports), -w, -area(r), r)
        r = min(left_over, key=priority)
        sequence.append(r)
        left_over.remove(r)
    positions = {}
    locations = {}
    by_net = defaultdict(list)

    def constraints(ref, offsets):
        rows = []
        for p, q, w, d in near[ref]:
            if q in locations:
                u, v = locations[q]
                dx, dy = offsets[p][:2] if p != ref else (0, 0)
                rows.append(([(u-dx, v-dy)], w, d))
        for p, (dx, dy, _, _) in offsets.items():
            if p in nets:
                name = nets[p]
                weight = weights.get(name, 1)
                if weight and by_net[name]:
                    rows.append(([(u-dx, v-dy) for u,v in by_net[name]], weight, None))
        return rows

    def fits(x, y, shape):
        u, v, s, z = shape
        ok = (x >= left) & (x <= right) & (y >= bottom) & (y <= top)
        ok &= (x+u >= left+edge) & (x+s <= right-edge) & (y+v >= bottom+edge) & (y+z <= top-edge)
        ok &= _clear(x, y, shape, obstacles, gap)
        if not rectangular:
            candidates = sh.box(x[ok]+u, y[ok]+v, x[ok]+s, y[ok]+z)
            ok[ok] = (sh.covers(outline, candidates) &
                      (sh.distance(sh.boundary(outline), candidates) >= edge) &
                      sh.covers(outline, sh.points(x[ok], y[ok])))
        return ok

    def choices(ref, retry_edges=False):
        allowed = config.get("rotations", {}).get(ref, [0,90,180,270])
        angles = list(dict.fromkeys(angle(a) for a in allowed))
        require(angles, f"no valid rotations for {ref}")
        lo, bo, hi, to = limits.get(ref, outline.bounds)
        port = ports.get(ref)
        if ref in fixed:
            x, y, a = vector(fixed[ref], 3, ref)
            a = angle(a)
            if port:
                _port_result(ref, fixed[ref], port)
            require(a in angles and lo <= x <= hi and bo <= y <= to, f"fixed pose violates limits for {ref}")
            shape, pads = lib[ref][a]
            require(fits(np.array([x]), np.array([y]), shape)[0],
                    f"fixed {ref} conflicts with another body, keepout or board edge")
            require(np.isfinite(_cost(np.array([x]), np.array([y]), constraints(ref, pads),
                                      None, center)[0]), f"fixed {ref} violates near distance")
            return [(x, y, a)]
        if port:
            require(port["angle"] in angles, f"{ref} rotations cannot face {port['edge']} edge")
            angles = [port["angle"]]
            l,b,r,t = port["window"]
            lo,bo,hi,to = max(l,lo),max(b,bo),min(r,hi),min(t,to)
        candidates = []
        for index, a in enumerate(angles):
            shape, pads = lib[ref][a]
            u,v,s,z = shape
            links = constraints(ref, pads)
            targets = [pt for goals, _, _ in links for pt in goals] if snap else []
            xl, xh = max(lo, left-u+edge), min(hi, right-s-edge)
            yl, yh = max(bo, bottom-v+edge), min(to, top-z-edge)
            xt, yt = [p[0] for p in targets], [p[1] for p in targets]
            if retry_edges:
                # A clearance edge can be the sole feasible anchor even when
                # the larger limits box contains grid ticks. Use the rotated
                # courtyard, including asymmetric anchor offsets. All samples
                # still go through the same limits, fits and hard near checks.
                xt.extend((xl, xh))
                yt.extend((yl, yh))
                for l,b,r,t in obstacles:
                    xt.extend((l-gap-s, r+gap-u))
                    yt.extend((b-gap-z, t+gap-v))
            xs = _axis(xl, xh, step, xt)
            ys = _axis(yl, yh, step, yt)
            if port:
                # A legal inset band can lie entirely between grid ticks.
                # Retain both limits even when the band contains grid ticks.
                if xl > xh or yl > yh:
                    continue
                xs = np.unique(np.r_[xs,xl,xh])
                ys = np.unique(np.r_[ys,yl,yh])
            if len(xs)*len(ys) > 1_000_000:
                if retry_edges:
                    continue  # Optional retry cannot abort backtracking on the original grid.
                raise ValueError(f"{ref}: grid too large, coarsen or use limits")
            if not len(xs) or not len(ys):
                continue
            x, y = np.tile(xs, len(ys)), np.repeat(ys, len(xs))
            valid = fits(x, y, shape)
            x, y = x[valid], y[valid]
            cost = _cost(x, y, links, zones.get(ref), center, zone_weight)
            if penalty:
                for net,(p,q) in pairs.items():
                    fee = penalty.get(net, penalty.get("*", 0))
                    if fee and p in locations and q in locations:
                        cost += fee * _crosses(x, y, shape, locations[p], locations[q], margin)
            # Several separated fallback candidates per angle for limited backtracking.
            for _ in range(min(len(cost), 5)):
                i = np.argmin(cost)
                if not np.isfinite(cost[i]):
                    break
                candidates.append((float(cost[i]), index, float(x[i]), float(y[i]), a))
                cost[(np.abs(x-x[i]) < max(step, (s-u)/3)) &
                     (np.abs(y-y[i]) < max(step, (z-v)/3))] = np.inf
        if not candidates and snap and not retry_edges:
            return choices(ref, retry_edges=True)
        return [(x, y, a) for _, _, x, y, a in sorted(candidates)]

    def put(ref, pose):
        x, y, a = pose
        shape, pads = lib[ref][a]
        positions[ref] = list(pose)
        obstacles.append(shifted(shape, x, y))
        locations[ref] = (x,y)
        for name, (dx,dy,_,_) in pads.items():
            locations[name] = (x+dx, y+dy)
            if name in nets:
                by_net[nets[name]].append(locations[name])

    def undo(ref):
        pose = positions.pop(ref)
        del locations[ref]
        obstacles.pop()
        for name in reversed(lib[ref][pose[2]][1]):
            del locations[name]
            if name in nets:
                by_net[nets[name]].pop()

    for ref in fixed:
        put(ref, choices(ref)[0])
    attempted, deepest = 0, -1

    def solve(i):
        nonlocal attempted, deepest
        if i == len(sequence):
            return True
        if attempted >= budget:
            return False
        attempted += 1
        deepest = max(deepest, i)
        ref = sequence[i]
        for pose in choices(ref):
            put(ref, pose)
            if solve(i+1):
                return True
            undo(ref)
            if attempted >= budget:
                break
        return False

    if not solve(0):
        raise ValueError(f"Placement search stopped at {sequence[deepest]} after {attempted} trials. "
                         "Review limits, clearance, distance, order, grid or search budget.")
    return positions

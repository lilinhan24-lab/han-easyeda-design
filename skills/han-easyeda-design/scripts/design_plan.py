"""Read-only preflight for a new single-sheet CLI design. No editor calls."""
import json
from math import isfinite
import re

from shapely.errors import GEOSException
from shapely import STRtree
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points

if __package__:
    from . import functional_links, sizing_plan
    from .check_sch_grid import grid_spec, on_grid
    from .check_schematic import identifier, require, text, validate_rules
else:
    import functional_links, sizing_plan
    from check_sch_grid import grid_spec, on_grid
    from check_schematic import identifier, require, text, validate_rules


def number(x):
    return type(x) in (float, int) and isfinite(x)


def reference_policy(settings):
    """Freeze only the requested projection checks, independent of search heuristics."""
    nets = settings.get("protect_return", [])
    require(isinstance(nets, list) and all(text(n) for n in nets)
            and len(nets) == len(set(nets)), "invalid protect_return names")
    if not nets:
        return None
    ground = settings.get("ground", "GND")
    require(text(ground) and ground not in nets, "invalid reference net")
    values = {k: settings.get(k, 0) for k in ("return_margin", "terminal_relief_mil")}
    require(all(number(x) and x >= 0 for x in values.values()), "invalid reference margins in mil")
    return dict(protect_return=list(nets), ground=ground, **values)


def vector(p, key, size=2):
    require(isinstance(p, list) and len(p) == size and all(map(number, p)), f"{key}: expected {size} finite numbers")
    return tuple(p)


def ring(points, key):
    require(isinstance(points, list) and len(points) >= 3, f"{key}: missing polygon")
    coords = [vector(p, key) for p in points]
    require(all(a != b for a, b in zip(coords, coords[1:])), f"{key}: zero length edge")
    shape = Polygon(coords)
    require(shape.is_valid and 0 < shape.area < float("inf"), f"{key}: invalid polygon")
    return shape


def check_copper(pcb, layout=None):
    """Test straight copper strokes and full through-via lands, in mil.

    Dry runs defer spans with symbolic endpoints. The draw stage repeats the
    test against the last measured pad centres before sending copper to EDA.
    This cannot establish pad-edge spacing, clearance to a pour or fab rules.
    """
    outline = Polygon(pcb["outline"])
    boundary = outline.boundary
    reserved = {}
    if any("reserve_mil" in item for item in [*pcb.get("labels", []), *pcb.get("designators", {}).values()]):
        if __package__:
            from .auto_place import reserved_silk
        else:
            from auto_place import reserved_silk
        reserved = reserved_silk(pcb)
    layers = (1, 2) if pcb["layers"] == 2 else (1, 2, 15, 16)
    shapes, known, deferred = [], {}, 0
    if layout is not None:
        require(not layout.get("predicted") and layout.get("pads"),
                "Expected actual pad readback before drawing copper")
        require(layout["layers"] == pcb["layers"], "Layout layer count changed")
        for pad in layout["pads"]:
            key = pad["ref"] + "." + str(pad["number"])
            xy = vector([pad["x"], pad["y"]], key)
            layer = pad["layer"]
            if reserved and layer in (1,12):
                for name, area in reserved.items():
                    require(not area.covers(Point(xy)), f"pad {key} inside reserved silk: {name}")
            if pad["number"] != "":
                known[key] = (xy, pad["net"], layer) if key not in known else None
            # Only the centre is available in a generic layout receipt.
            if layer in (*layers, 12):
                shapes.append((Point(xy), 0, layer, pad["net"], "pad " + key))

    def add(shape, radius, layer, net, name):
        require(outline.covers(shape) and shape.distance(boundary) >= radius,
                f"{name} {net}: copper extends outside outline, bounds {shape.bounds} mil")
        shapes.append((shape, radius, layer, net, name))

    for i, route in enumerate(pcb.get("routes", [])):
        net, layer = route["net"], route["layer"]
        path = []
        for p in route["points"]:
            if not isinstance(p, str):
                path.append(tuple(p))
            elif layout is None:
                path.append(None)
            else:
                pad = known.get(p)
                require(pad and pad[1] == net and pad[2] in (12, layer),
                        f"route {i} {net}: missing, ambiguous or mismatched pad {p} on layer {layer}")
                path.append(pad[0])
        for j, (a, b) in enumerate(zip(path, path[1:])):
            if a is None or b is None:
                deferred += 1
                continue
            require(a != b, f"route {i}/{j} {net}: zero length after resolving pads")
            add(LineString([a,b]), route["width"]/2, layer, net, f"route {i}/{j}")
    for i, via in enumerate(pcb.get("vias", [])):
        add(Point(via["x"], via["y"]), via["diameter"]/2, 12, via["net"], f"via {i}")

    # Query expanded envelopes, then test exact Euclidean distances. A buffered
    # polygon approximation may miss tangency near a segment cap.
    bounds = []
    for shape, r, *_ in shapes:
        x, y, u, v = shape.bounds
        bounds.append(box(x-r,y-r,u+r,v+r) if r else shape)
    tree = STRtree(bounds)
    for i, (a, ra, la, na, ka) in enumerate(shapes):
        if not ra:
            continue  # pad-to-pad geometry belongs to the footprint review
        for j in sorted(tree.query(bounds[i])):
            if j >= i:
                continue
            b, rb, lb, nb, kb = shapes[j]
            if na == nb or (la != lb and 12 not in (la, lb)):
                continue
            if a.distance(b) <= ra + rb:
                p, q = nearest_points(b, a)
                raise ValueError(f"Copper contact: {kb} {nb or 'NC'} and {ka} {na} "
                                 f"on layer {lb if la == 12 else la}, centre lines at "
                                 f"({p.x:g},{p.y:g}) / ({q.x:g},{q.y:g}) mil")
    return dict(segments=sum(len(r["points"])-1 for r in pcb.get("routes", []))-deferred,
                deferred=deferred, vias=len(pcb.get("vias", [])),
                pad_centres=len(layout["pads"]) if layout is not None else 0)


def validate(plan, *, schematic_only=False):
    """Reject inconsistent plans before creation and return optional selection checks."""
    try:
        json.dumps(plan, allow_nan=False)
        _validate(plan,schematic_only=schematic_only)
        if not schematic_only:
            functional_links.check_plan(plan)
        return sizing_plan.check(plan)
    except (KeyError, TypeError, AttributeError, OverflowError, IndexError, GEOSException) as exc:
        raise ValueError(f"Invalid or missing plan field: {exc}") from exc


def _validate(plan, *, schematic_only=False):
    require(isinstance(plan, dict) and text(plan.get("scope")), "missing design scope")
    parts, rules = plan["parts"], plan["rules"]
    validate_rules(rules)
    groups = rules.get("groups", {})
    require(groups and isinstance(parts, list) and parts, "need parts and named connection groups")
    xmin, xmax, ymin, ymax = vector(plan["view"], "view", 4)
    require(xmin < xmax and ymin < ymax, "view: expected minX,maxX,minY,maxY")
    for note in plan.get("notes", []):
        require(text(note["text"]) and number(note["size"]) and note["size"] > 0, "invalid sheet text")
        x, y = vector([note["x"], note["y"]], "sheet text")
        require(xmin <= x <= xmax and ymin <= y <= ymax, "sheet text outside view")
    grid = None
    if "sch_grid" in plan:
        cfg = plan["sch_grid"]
        require(isinstance(cfg, dict) and set(cfg) <= {"step", "origin"}, "invalid sch_grid")
        grid = grid_spec(cfg["step"], cfg.get("origin", [0, 0]))
    refs, library = set(), {}
    for part in parts:
        ref, code = part["ref"], part["code"]
        require(identifier(ref) and ref not in refs, f"duplicate or invalid ref {ref}")
        refs.add(ref)
        require(text(code) and re.fullmatch(r"C[1-9][0-9]*", code), f"{ref}: supplier code")
        identity = part["mpn"], part["footprint"]
        require(all(map(text, identity)) and library.setdefault(code, identity) == identity,
                f"{ref}: missing or conflicting exact MPN/footprint for {code}")
        constraints = rules.get("parts", {}).get(ref, {})
        for field, actual in (("Supplier Part",code),("Manufacturer Part",part["mpn"]),
                              ("FootprintName",part["footprint"])):
            if field in constraints:
                expected = constraints[field]
                choices = expected if isinstance(expected,list) else [expected]
                require(actual in choices,
                        f"{ref}: {field} {actual!r} conflicts with the reviewed part rule {choices}")
        require("device" not in part or text(part["device"]), f"{ref}: invalid device")
        require("subPart" not in part or text(part["subPart"]), f"{ref}: invalid subPart name")
        x, y = vector([part["x"], part["y"]], ref)
        require(xmin <= x <= xmax and ymin <= y <= ymax, f"{ref}: outside schematic view")
        if "name_offset" in part:
            dx,dy=vector(part["name_offset"],ref+" name_offset")
            require(xmin<=x+dx<=xmax and ymin<=y+dy<=ymax,f"{ref}: Name outside schematic view")
        require(grid is None or on_grid((x, y), grid), f"{ref}: off schematic grid at {(x, y)}")
        require(number(part.get("rotation", 0)) and type(part.get("mirror", False)) is bool,
                f"{ref}: invalid rotation/mirror")
    require(set(rules.get("parts", {})) <= refs, "property rule for unknown part")
    endpoints = set(rules.get("no_connect", []))
    for group in groups.values():
        endpoints.update(group["required"])
        if group.get("allow") != "*":
            endpoints.update(group.get("allow", []))
    for ep in endpoints:
        require(ep.split(".")[0] in refs, f"unknown part in endpoint {ep}")

    # A pin can participate in several branches, but only under one net name.
    seen, wired, coordinates, links = {}, {}, {}, {}
    wires = plan["wires"]
    require(isinstance(wires, list) and wires, "wires must be a nonempty list")
    for i, wire in enumerate(wires):
        net, points = wire["net"], wire["points"]
        require(net in groups and isinstance(points, list) and len(points) >= 2, f"wire {i}: net or points")
        # Independent named segments link remote ports via an explicit label.
        # A geometric branch still needs a shared endpoint and no duplicate label.
        label = wire.get("label", False)
        require(type(label) is bool and (not label or net in seen),
                f"wire {i}: a remote label follows an existing net")
        require(wire.get("branch", False) is (net in seen and not label), f"wire {i}: label or branch for {net}")
        path = []
        for p in points:
            if isinstance(p, str):
                require(p.count(".") == 1 and all(map(identifier, p.split("."))) and p.split(".")[0] in refs,
                        f"wire {i}: unknown endpoint {p}")
                # run_design.inspect requires explicit assertions for every numbered pin.
                require(p in groups[net]["required"], f"wire {i}: {p} is not a required pin on {net}")
                wired[p] = net
                path.append(p)
            else:
                xy = vector(p, f"wire {i}")
                require(grid is None or on_grid(xy, grid), f"wire {i}/{net}: off schematic grid at {xy}")
                require(coordinates.setdefault(xy, net) == net, f"wire {i}: shared XY across nets {xy}")
                path.append(xy)
        for a, b in zip(path, path[1:]):
            require(a != b, f"wire {i}: zero length")
            links.setdefault(a, set()).add(b)
            links.setdefault(b, set()).add(a)
            if isinstance(a, tuple) and isinstance(b, tuple):
                require(a[0] == b[0] or a[1] == b[1], f"wire {i}: non-orthogonal XY segment")
        if label:
            require(not seen[net].intersection(path) and any(isinstance(p, str) for p in path),
                    f"wire {i}: repeated label must reach a distinct pin")
        if net in seen and not label:
            require(path[0] in seen[net] or path[-1] in seen[net], f"wire {i}: disconnected branch on {net}")
        seen.setdefault(net, set()).update(path)
    # A separate labelled island must ultimately reach a pin via explicit vertices.
    # Allow a trunk made only of XY points if a later branch ties it to a pin.
    reached, todo = set(wired), list(wired)
    while todo:
        for nxt in links[todo.pop()] - reached:
            reached.add(nxt)
            todo.append(nxt)
    for xy in coordinates.keys() - reached:
        require(False, f"wire on {coordinates[xy]} at {xy} has no pin in its connected component")
    for net, group in groups.items():
        missing = set(group["required"]) - wired.keys()
        require(not missing, f"{net}: missing required pins {sorted(missing)}")

    if schematic_only:
        return
    pcb = plan["pcb"]
    layers = pcb["layers"]
    require(type(layers) is int and layers in (2, 4), "expected 2 or 4 copper layers")
    require(pcb.get("placementsOnly", False) is False, "placementsOnly is reserved for the layout stage")
    copper = {1, 2} if layers == 2 else {1, 2, 15, 16}
    require("outlineWidth" not in pcb or (number(pcb["outlineWidth"]) and pcb["outlineWidth"] > 0),
            "invalid outlineWidth")
    outline = ring(pcb["outline"], "outline")
    npth = pcb.get("mechanical_npth", {})
    require(isinstance(npth, dict) and npth.keys() <= refs and
            all(type(n) is int and n > 0 for n in npth.values()),
            "mechanical_npth must map planned designators to positive unnumbered hole counts")
    placements = pcb.get("placements")
    require(placements, "Missing pcb.placements. For an intent, run plan_board.py with its configuration "
                        "and --trial first, then pass the output plan to run_design.py.")
    require(isinstance(placements, dict) and set(placements) == refs, "PCB placement set differs from parts")
    for ref, xyz in placements.items():
        x, y, _ = vector(xyz, f"placement {ref}", 3)
        require(outline.covers(Point(x, y)), f"{ref}: anchor outside outline")
    if "edge_ports" in pcb:
        if __package__:
            from .auto_place import check_edge_ports
        else:
            from auto_place import check_edge_ports
        check_edge_ports(pcb["outline"], placements, pcb["edge_ports"])
    silk_centers = {}
    def check_silk(point, name):
        previous = silk_centers.get(point)
        require(previous is None, f"overlapping silk centers: {previous} and {name} at {point}")
        silk_centers[point] = name
    if "designators" in pcb:
        require(set(pcb["designators"]) == refs, "designator set differs from parts")
        for ref, label in pcb["designators"].items():
            point = vector([label["x"], label["y"]], ref)
            check_silk(point,ref)
            require(outline.covers(Point(*point)) and all(number(label[k]) and label[k]>0 for k in ("size","stroke")),
                    f"{ref}: invalid silk position, size or stroke")
    vertices = {}
    # Owner's two-layer convention. Keepouts and actual connectivity are reviewed separately.
    if layers == 2:
        require({p.get("layer") for p in pcb.get("pours", [])} == {1, 2},
                "Two-layer design requires both top and bottom pours")
    if "reference_check" in pcb:
        policy = reference_policy(pcb["reference_check"])
        require(policy and set(policy["protect_return"]) <= groups.keys(),
                "missing or unknown protected net")
        adjacent = 2 if layers == 2 else 15
        require({p["net"] for p in pcb.get("pours", []) if p["layer"] == adjacent} == {policy["ground"]},
                "protected top traces require an adjacent single-net reference pour")
        if pcb.get("routes"):
            for net in policy["protect_return"]:
                require({r["layer"] for r in pcb["routes"] if r["net"] == net} == {1}
                        and not any(v["net"] == net for v in pcb.get("vias", [])),
                        f"expected protected top routing on {net}")
    for key in ("routes", "vias", "pours", "labels"):
        require(isinstance(pcb.get(key, []), list), f"pcb.{key}: expected list")
        for i, obj in enumerate(pcb.get(key, [])):
            label = f"pcb.{key}[{i}]"
            if key != "labels":
                net = obj["net"]
                require(net in groups, f"{label}: unknown net {net}")
            if key in ("routes", "pours"):
                require(type(obj["layer"]) is int and obj["layer"] in copper, f"{label}: invalid copper layer")
            if key == "routes":
                points = obj["points"]
                require(number(obj["width"]) and obj["width"] > 0 and isinstance(points, list)
                        and len(points) >= 2, f"{label}: width or points")
                for p in points:
                    if isinstance(p, str):
                        require(wired.get(p) == net, f"{label}: {p} does not belong to {net}")
                    else:
                        xy = vector(p, label)
                        require(outline.covers(Point(*xy)), f"{label}: point outside outline")
                        require(vertices.setdefault((obj["layer"], xy), net) == net,
                                f"{label}: shared route point across nets")
                require(all(a != b for a, b in zip(points, points[1:])), f"{label}: zero length")
            elif key == "pours":
                region = ring(obj["polygon"], label)
                require(region.intersection(outline).area > 0, f"{label}: pour misses board")
            else:
                xy = vector([obj["x"], obj["y"]], label)
                require(outline.covers(Point(*xy)), f"{label}: outside outline")
                if key == "vias":
                    require(number(obj["hole"]) and number(obj["diameter"]) and
                            0 < obj["hole"] < obj["diameter"], f"{label}: hole or diameter")
                    for layer in copper:
                        require(vertices.setdefault((layer, xy), net) == net, f"{label}: conflicting via net")
                else:
                    require(text(obj["text"]) and all(number(obj[k]) and obj[k] > 0 for k in ("size", "stroke")),
                            f"{label}: text, size or stroke")
                    check_silk(xy,obj["text"])
    check_copper(pcb)

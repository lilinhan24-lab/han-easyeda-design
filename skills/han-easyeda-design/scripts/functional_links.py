"""Bind reviewed schematic pin pairs to placement and single-layer route checks.

All lengths in mil. A path is an explicit centreline path between projections inside
the router's pad landing cores. No shortcuts across planes, pad bodies or vias.
"""
from collections import defaultdict
from copy import deepcopy
from heapq import heappop, heappush
from math import dist, isfinite

import shapely as sh

if __package__:
    from .check_schematic import text, require
else:
    from check_schematic import text, require


def check_spec(plan):
    if 'goals' not in plan:
        return []
    spec = plan['goals']
    require(isinstance(spec,dict) and set(spec) <= {'source','links','search'}
            and text(spec.get('source')), 'goals: expected source, links and optional search')
    links = spec.get('links')
    require(isinstance(links,list) and links, 'goals.links: expected nonempty list')
    allowed = {'pins','net','role','near_weight','max_center_mil','layer','path_weight','max_trace_mil'}
    seen = set()
    for i, link in enumerate(links):
        name = f'goals.links[{i}]'
        require(isinstance(link,dict) and set(link) <= allowed and text(link.get('role')),
                name+': missing role or unknown field')
        net, pins = link.get('net'), link.get('pins')
        groups = plan['rules']['groups']
        require(text(net) and net in groups and isinstance(pins,list) and len(pins)==2
                and all(text(p) and p in groups[net]['required'] for p in pins)
                and pins[0].split('.')[0] != pins[1].split('.')[0],
                f'{name} {pins}: expected two distinct parts on required net {net}')
        key = frozenset(pins)
        require(key not in seen, f'{name}: duplicate pin pair {pins}')
        seen.add(key)
        for field in ('near_weight','max_center_mil','path_weight','max_trace_mil'):
            if field in link:
                v = link[field]
                require(type(v) in (int,float) and isfinite(v) and v>0, f'{name}: invalid {field}')
        if any(k in link for k in ('layer','path_weight','max_trace_mil')):
            require(type(link.get('layer')) is int and link['layer'] in (1,2),
                    name+': specify a single outer layer for explicit trace checks')
    if 'search' in spec:
        opts = spec['search']
        require(isinstance(opts,dict) and opts and set(opts) <= {'rotate','earlier'},
                'goals.search: use rotate and/or earlier')
        require(any('path_weight' in link for link in links), 'search requires an explicit path_weight')
        for field in opts:
            require(isinstance(opts[field],list) and opts[field], f'empty search {field}')
        for ref in opts.get('rotate',[]):
            require(text(ref), 'rotate expects designators')
        for pair in opts.get('earlier',[]):
            require(isinstance(pair,list) and len(pair)==2 and all(text(v) for v in pair)
                    and pair[0]!=pair[1], 'earlier expects pairs of distinct designators')
    return links


def placement_config(plan, config):
    """Compile placement preferences without replacing existing hard limits."""
    links = check_spec(plan)
    if not links:
        return config
    near = deepcopy(config.get('near',config.get('placement',{}).get('near',[])))
    for link in links:
        if not ('near_weight' in link or 'max_center_mil' in link):
            continue
        pins = link['pins']
        entries = [row for row in near if set(row[:2]) == set(pins)]
        require(len(entries)<=1, f'ambiguous near constraints for {pins}')
        if entries:
            row = entries[0]
            require('near_weight' not in link or row[2]==link['near_weight'],
                    f'conflicting near weights for {pins}')
        else:
            row = [*pins,link.get('near_weight',0)]
            near.append(row)
        if 'max_center_mil' in link:
            cap = link['max_center_mil']
            if len(row)==3:
                row.append(cap)
            else:
                row[3] = min(row[3],cap)
    return dict(config,near=near)


def pad_sizes(plan, projected):
    """Freeze the board-aligned library envelope after placement, for replay."""
    wanted = {key for link in check_spec(plan) if 'layer' in link for key in link['pins']}
    sizes = {}
    for p in projected['pads']:
        key = p['ref']+'.'+str(p['number'])
        if key in wanted:
            require('width' in p and 'height' in p, f'{key}: need pad dimensions for trace checks')
            sizes[key] = [p['width'],p['height']]
    require(sizes.keys()==wanted, 'missing pad geometry for functional links')
    return sizes


def check_plan(plan):
    """A routed or placed plan must carry the geometry used at placement."""
    pins = {p for row in check_spec(plan) if 'layer' in row for p in row['pins']}
    sizes = plan.get('goal_pad_sizes',{})
    require(isinstance(sizes,dict) and sizes.keys()==pins,
            'Missing or unexpected goal_pad_sizes. Generate the placed plan with plan_board.py')
    for pin,size in sizes.items():
        _check_size(pin,size)


def _check_size(pin,size):
    require(isinstance(size,list) and len(size)==2 and
            all(type(v) in (int,float) and isfinite(v) and v>0 for v in size),
            f'{pin}: missing or invalid pad envelope')


def _graph(routes, net, layer, pads):
    # Split T branches and intersections even if the editor merged collinear lines.
    paths = []
    for route in routes:
        if route['net']==net and route['layer']==layer:
            pts = [pads[p][:2] if isinstance(p,str) else p for p in route['points']]
            paths.append(sh.LineString(pts))
    edges = defaultdict(dict)
    for span in sh.get_parts(sh.union_all(paths)):
        coords = list(span.coords)
        for a,b in zip(coords,coords[1:]):
            edges[a][b] = edges[b][a] = dist(a,b)
    return edges


def _path(graph, a, b, start, end, sizes):
    # Work on a local graph so one pair's split points cannot affect another.
    graph = {p:dict(edges) for p,edges in graph.items()}
    def contact(pin,xy):
        size = sizes.get(pin)
        _check_size(pin,size)
        # Project on segments, not just the route vertices. A T branch inside
        # a pad or a different split of the same trace must not shorten it.
        candidates = []
        for u,edges in graph.items():
            for v in edges:
                if u>=v:
                    continue
                dx,dy = v[0]-u[0],v[1]-u[1]
                t = ((xy[0]-u[0])*dx+(xy[1]-u[1])*dy)/(dx*dx+dy*dy)
                p = u if t<=0 else v if t>=1 else (u[0]+t*dx,u[1]+t*dy)
                if abs(p[0]-xy[0]) < size[0]/4 and abs(p[1]-xy[1]) < size[1]/4:
                    candidates.append((dist(p,xy[:2]),p,u,v))
        if not candidates:
            raise ValueError(f'{a} to {b}: no verifiable single-layer centreline path at {pin}')
        _,p,u,v = min(candidates)
        if p not in graph:
            del graph[u][v],graph[v][u]
            graph[p] = {}
            for q in (u,v):
                graph[p][q] = graph[q][p] = dist(p,q)
        return p
    source, target = contact(a,start), contact(b,end)
    require(source!=target, f'{a} to {b}: overlapping pad contacts')
    queue, best, parent = [(0.0,source)], {source:0.0}, {}
    while queue:
        total,p = heappop(queue)
        if total > best[p]:
            continue
        if p==target:
            points = [p]
            while p!=source:
                p = parent[p]
                points.append(p)
            return total,points[::-1]
        for q, weight in graph[p].items():
            new = total + weight
            if new < best.get(q,float('inf')):
                best[q] = new
                parent[q] = p
                heappush(queue,(new,q))
    raise ValueError(f'{a} to {b}: no verifiable single-layer centreline path between pad cores')


def measure(plan, layout, routes, *, hints=None, with_paths=False):
    """Measure after predicting or reading pads. Never infer a trace through a pour."""
    links = check_spec(plan)
    if not links:
        return []
    pads, graphs, rows = {}, {}, []
    for p in layout['pads']:
        if p.get('number') in ('',None):
            continue
        ref = p['ref']
        key = ref+'.'+str(p['number'])
        require(key not in pads, f'{key}: ambiguous physical pads')
        layer = p.get('layer')
        if layer is None and layout.get('predicted') and hints:
            layer = hints.get(key,hints.get(ref))
        pads[key] = (p['x'],p['y'],p['net'],layer)
    for link in links:
        a,b = link['pins']
        net,layer = link['net'],link.get('layer')
        for pin in (a,b):
            require(pin in pads and pads[pin][2]==net, f'{pin}: pin readback does not match {net}')
        center = dist(pads[a][:2],pads[b][:2])
        require(isfinite(center) and center<=link.get('max_center_mil',float('inf')),
                f'{a} to {b}: pad distance {center:g} mil exceeds reviewed limit')
        row = dict(role=link['role'],net=net,pins=[a,b],center_mil=round(center,6))
        if layer is not None:
            require(all(pads[p][3] in (layer,12) for p in (a,b)), f'{a} to {b}: pad layer mismatch')
            if (net,layer) not in graphs:
                graphs[net,layer] = _graph(routes,net,layer,pads)
            length,points = _path(graphs[net,layer],a,b,pads[a],pads[b],plan.get('goal_pad_sizes',{}))
            require(length<=link.get('max_trace_mil',float('inf')),
                    f'{a} to {b}: trace {length:g} mil exceeds reviewed limit')
            row.update(layer=layer,trace_mil=round(length,6))
            if with_paths:
                row['path']=points
        rows.append(row)
    return rows

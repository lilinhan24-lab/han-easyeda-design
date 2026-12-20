"""对照 JLCEDA 的 Track 图元、制造图及可选的当前编辑器 LINE 快照。
仅用于双层板的已分网几何，调用端必须先核对单位、极性、孔表和网络。空隙和小面积阈值只帮助定位。
"""
from collections import defaultdict, Counter
from pathlib import Path
import math, json, hashlib
import shapely as sh
from shapely.geometry import Point, LineString
if __package__:
    from .gerber_regions import UNIT, MIL, require
else:
    from gerber_regions import UNIT, MIL, require

def parts(g):
    return sorted([p for p in sh.get_parts(g) if p.area>1e-10],key=lambda p:-p.area)

def describe(g):
    return dict(area_mm2=g.area, bounds_mm=list(g.bounds),
                locate_mil=[round(v/MIL,2) for v in g.representative_point().coords[0]])

def by_width(segs):
    bins=defaultdict(list)
    for w,a,b in segs:
        require(w>0 and a!=b,'zero width/length CAM comparison')
        bins[w].append((a,b))
    return bins

def signature(rows):
    return Counter(tuple(sorted(row)) for row in rows)

def shape(w,rows):
    # 顶点保留 X45 网格。使圆弧近似的弓高不超过 1/4 个网格。
    n=max(32,math.ceil(math.pi/4/math.acos(1-.5/w)))
    return sh.union_all([LineString([(x*UNIT,y*UNIT) for x,y in pair]).buffer(w*UNIT/2,quad_segs=n)
                         for pair in rows])

def delta(a,b):
    delta=a-b
    if delta.is_empty or delta.area<1e-10:
        return dict(area_mm2=delta.area,outside_2_grid_mm2=0,largest=[])
    return dict(area_mm2=delta.area,outside_2_grid_mm2=(a-b.buffer(2*UNIT,quad_segs=4)).area,
                largest=[describe(p) for p in parts(delta)[:6]])

def compare_track_metal(actual,wanted,exact,other_art):
    """输入为线宽、起点、终点的 X45 整数三元组。事件比较与几何比较独立。
    同宽同层画线取并集后再去重，各宽并集再比较导体，最后扣掉同层其余正片。
    """
    a,b=by_width(actual),by_width(wanted)
    rows=[];aa=[];bb=[]
    for w in sorted(set(a)|set(b)):
        row=dict(width_mm=w*UNIT,cam_segments=len(a[w]),epru_segments=len(b[w]),
                 segment_multisets_equal=signature(a[w])==signature(b[w]))
        rows.append(row)
        if exact:continue
        left=shape(w,a[w]);aa.append(left)
        right=left if row['segment_multisets_equal'] else shape(w,b[w]);bb.append(right)
        row.update(cam_only=delta(left,right),epru_only=delta(right,left))
    res=dict(widths=rows,cam_segments=len(actual),epru_segments=len(wanted),
             grid_mm=UNIT,reporting_envelope_mm=2*UNIT,
             scope='Ordered interval events remain binding. 2 X45 grid steps only localise tiny differences. Other artwork is the same CAM outside Track, not independent EPRU artwork.')
    if exact:
        res.update(classification='exact_events',cam_only_mm2=0,epru_only_mm2=0)
        return res
    left=sh.union_all(aa);right=sh.union_all(bb)
    cam_only=left-right;pcb_only=right-left
    res.update(cam_only_mm2=cam_only.area,epru_only_mm2=pcb_only.area)
    expose=other_art()
    x,y=cam_only-expose,pcb_only-expose
    u,v=delta(x,right|expose),delta(y,left|expose)
    res.update(cam_only_uncovered=u,epru_only_uncovered=v)
    if u['outside_2_grid_mm2']+v['outside_2_grid_mm2']>1e-8:code='uncovered_metal_change'
    elif x.area+y.area>1e-8:code='uncovered_change_within_2_grid'
    elif cam_only.area+pcb_only.area>1e-8:code='masked_by_other_artwork'
    elif any(max(q['cam_only']['area_mm2'],q['epru_only']['area_mm2'])>1e-8 for q in rows):code='masked_by_other_widths'
    else:code='event_only'
    res['classification']=code
    return res

def snapshot(path):
    raw=Path(path).read_bytes(); o=json.loads(raw.decode('utf-8-sig'))
    rows=o.get('lines',o.get('line'))
    require(isinstance(rows,list) and all(len(r)==8 and r[1] in (1,2) for r in rows),'CLI line records')
    require(len({r[-1] for r in rows})==len(rows),'duplicate CLI line IDs')
    return [(r[0],r[1],r[6],r[2:4],r[4:6]) for r in rows],dict(
        path=str(path),sha256=hashlib.sha256(raw).hexdigest(),count=len(rows),pcb=o.get('pcb'),ids=set(r[-1] for r in rows))

def islands(ground,planes,pads,drills,npth):
    """对名义钻孔后的 GND 铜进行图遍历。只有孔位和直径匹配时才连通孔壁。
    锚点来自 EPRU，图元来自 CAM。小铜块、细颈、没接入最大地网的铜区分开报告。
    """
    require(set(ground)==set(planes)=={1,2},'both copper and pour layers 1 and 2 required')
    require(all(a.is_valid for a in (*ground.values(),*planes.values())), 'invalid copper geometry')
    require(len({p['id'] for p in pads})==len(pads), 'duplicate anchor id')
    require(any(p['net']=='GND' for p in pads), 'missing GND anchors')
    holes=sh.union_all([h['shape'] for h in drills+npth])
    chips={lay:parts(g-holes) for lay,g in ground.items()}
    require(any(chips.values()), 'no ground copper after drill')
    tree={l:sh.STRtree(c) for l,c in chips.items()}
    graph={(l,i):set() for l,c in chips.items() for i in range(len(c))}
    linked=defaultdict(set);checks=[];by_id={p['id']:p for p in pads}
    for p in pads:
        if p['net']!='GND':continue
        ref=p['id'];pos=p['pos'];layer=p['layer']
        if layer!=12:
            idx=tree[layer].query(Point(pos),predicate='within')
            if len(idx)!=1:checks.append(ref+' ambiguous SMD centre after drill')
            else:linked[(layer,int(idx[0]))].add(ref)
            continue
        candidates=[h for h in drills if math.dist(h['pos'],pos)<=.001]
        w,h=sorted([p['hole']['width']*MIL,p['hole']['height']*MIL])
        if len(candidates)!=1 or abs(candidates[0]['d']-w)>2*UNIT or abs(candidates[0]['len']-h)>2*UNIT:
            checks.append(ref+' ambiguous plated drill');continue
        rim=candidates[0]['shape'].boundary
        contact=set()
        for l in (1,2):
            for i in tree[l].query(rim,predicate='intersects'):
                if chips[l][i].intersection(rim).length>2*UNIT:
                    contact.add((l,int(i)))
        if {n[0] for n in contact}!={1,2}:checks.append(ref+' plated edge without copper on both sides')
        for node in contact:
            graph[node].update(contact-{node});linked[node].add(ref)
    groups=[];pending=set(graph)
    while pending:
        stack=[min(pending)];pending.remove(stack[0]);group=set(stack)
        while stack:
            nxt=graph[stack.pop()]&pending
            stack.extend(nxt);pending-=nxt;group.update(nxt)
        groups.append(sorted(group))
    def area(g):return sum(chips[l][i].area for l,i in g)
    groups.sort(key=area,reverse=True)
    clusters=[];owner={};small=.25;pendant={}
    for j,g in enumerate(groups):
        for node in g:owner[node]=j
        pins=sorted(set().union(*(linked[key] for key in g)))
        top=sum(l==1 for l,i in g)
        group=dict(id=j,area_mm2=area(g),fragments=[top,len(g)-top],
                   pads=[p for p in pins if not p.startswith('via/')],
                   vias_mil=[[round(x/MIL,1) for x in by_id[p]['pos']] for p in pins if p.startswith('via/')],
                   representative=[dict(layer=l,**describe(chips[l][i])) for l,i in sorted(g,key=lambda n:-chips[n[0]][n[1]].area)[:3]])
        clusters.append(group)
    for lay,c in chips.items():
        # 纯铺铜多边形可能因焊盘、走线、过孔或热焊盘辐条而接入同一主地网。
        p=planes[lay]-holes;rows=[]
        for i,shape in enumerate(c):
            fill=shape.intersection(p)
            if fill.area<1e-8:continue
            rows.append(dict(cluster=owner[(lay,i)],fragments=len(parts(fill)),pour_mm2=fill.area,
                             **describe(shape)))
        other=[q for q in rows if q['cluster']!=0]
        smalls=[q for q in rows if q['pour_mm2']<small and q['cluster']==0]
        pendant['GTL' if lay==1 else 'GBL']=dict(
            drilled_anchored_ground_components=len(c),components_with_pour=len(rows),
            components_with_pour_off_main=len(other),off_main_pour_mm2=sum(q['pour_mm2'] for q in other),
            components_with_small_pour_on_main=len(smalls),small_on_main=smalls,
            off_main=other,largest_component_mm2=c[0].area if c else 0)
    return dict(scope='Nominal drill cut, plated rim graph only for matched GND anchors. Largest total copper component as main. Unanchored artwork and mixed nets are separate findings. No etch, registration or return-quality guarantee.',
                small_screen_mm2=small,clusters=len(groups),off_main_clusters=max(len(groups)-1,0),
                off_main_clusters_with_component_pads=sum(bool(g['pads']) for g in clusters[1:]),
                checks=checks,items=clusters,layers=pendant)

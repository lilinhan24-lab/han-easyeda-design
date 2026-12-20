"""Read-only geometric review of one sheet plan, optionally using editor pin positions."""
import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile


BLOCKING_CONTACTS=frozenset(('foreign_junction','foreign_overlap','foreign_pin','nc_pin'))


def blocked(summary):
    return bool(summary['invalid_segments'] or summary['unresolved_segments'] or
                BLOCKING_CONTACTS.intersection(summary['counts']))

if __package__:
    from .check_sch_grid import finite
    from .check_schematic import read_json, require, text, unique_object
else:
    from check_sch_grid import finite
    from check_schematic import read_json, require, text, unique_object


@dataclass(frozen=True)
class Segment:
    net: str
    wire: int
    segment: int
    a: tuple
    b: tuple

    @property
    def axis(self):
        return 0 if self.a[1]==self.b[1] else 1

    def contains(self,xy):
        return all(min(a,b)<=p<=max(a,b) for p,a,b in zip(xy,self.a,self.b))

    def clip(self,lo,hi):
        i=self.axis
        x,y=sorted((self.a[i],self.b[i]))
        x,y=max(x,lo),min(y,hi)
        def point(v):
            return [self.a[0],v] if i else [v,self.a[1]]
        return [point(x),point(y)] if x<=y else None

    def location(self):
        return dict(net=self.net,wire=self.wire,segment=self.segment)


def _xy(value,name):
    require(isinstance(value,(list,tuple)) and len(value)==2 and all(map(finite,value)),
            f'{name}: expected numeric coordinates')
    return tuple(value)


def _bodies(inspected,refs):
    boxes=inspected.get('body_boxes',{})
    require(isinstance(boxes,dict),'body_boxes must be a mapping')
    for ref,box in boxes.items():
        require(text(ref) and ref in refs and isinstance(box,(list,tuple)) and len(box)==4
                and all(map(finite,box)) and box[0]<box[2] and box[1]<box[3],
                f'{ref}: expected confirmed body box [minX,minY,maxX,maxY] for a planned part')
    return boxes


def _intersections(lines,emit):
    # Endpoint-on-line and a true crossing must never share a category.
    # Sort by min X and stop once no following segment can overlap.
    pending=[]
    reported=set()
    for s in sorted(lines,key=lambda l:min(l.a[0],l.b[0])):
        left=min(s.a[0],s.b[0])
        pending=[t for t in pending if max(t.a[0],t.b[0])>=left]
        for t in pending:
            if t.axis==s.axis:
                i=s.axis
                if s.a[1-i]!=t.a[1-i]:
                    continue
                span=s.clip(*sorted((t.a[i],t.b[i])))
                if not span:
                    continue
                if span[0]!=span[1]:
                    if s.net!=t.net:
                        emit(s,'foreign_overlap','异网共线重叠，核对并网风险及导出网表。',span=span,other=t.location())
                    elif s.wire==t.wire and abs(s.segment-t.segment)==1:
                        emit(s,'backtrack','同一导线在相邻两段折返。保留引脚与分支后再简化。',span=span,other=t.location())
                    else:
                        emit(s,'repeated_trace','同网重复覆盖，核对分支和连接点。',span=span,other=t.location())
                    continue
                point=tuple(span[0])
            else:
                point=(t.a[0],s.a[1]) if s.axis==0 else (s.a[0],t.a[1])
                if not s.contains(point) or not t.contains(point):
                    continue
            at_end=point in (s.a,s.b,t.a,t.b)
            if s.net==t.net and at_end:
                continue
            if at_end:
                kind,note='foreign_junction','异网端点命中另一段，按跨网接点核对，不能按普通十字交叉处理。'
            elif s.net!=t.net:
                kind,note='foreign_crossing','两段中部交叉。核对图面可辨性，不能据此推断短路。'
            else:
                kind,note='same_net_crossing','同网中部十字交叉，若希望在此分支，复核端点、结点及网表。'
            marker=(kind,point,frozenset((s.net,t.net)))
            if marker not in reported:
                emit(s,kind,note,point=list(point),other=t.location())
                reported.add(marker)
        pending.append(s)


def review(plan,inspected=None):
    """Assess only supplied single-sheet geometry. No correction or pass/fail decision."""
    require(isinstance(plan,dict) and isinstance(plan.get('wires'),list),'expected one drawing plan with wires')
    if inspected is None:
        inspected={}
    require(isinstance(inspected,dict) and isinstance(inspected.get('pins',{}),dict),'invalid sheet readback')
    refs={p['ref'] for p in plan.get('parts',[])}
    if refs and 'refs' in inspected:
        names=inspected['refs']
        require(isinstance(names,list) and len(names)==len(refs) and set(names)==refs,
                'readback part set differs from plan')
    pins={ep:_xy(v,ep) for ep,v in inspected.get('pins',{}).items()}
    boxes=_bodies(inspected,refs)
    view=plan.get('view')
    if view is not None:
        require(isinstance(view,(list,tuple)) and len(view)==4 and all(map(finite,view))
                and view[0]<view[1] and view[2]<view[3],'expected view [minX,maxX,minY,maxY]')
    findings,lines,straight=[],[],[]
    unknown=set()
    vertices=Counter()
    protected=set(pins.values())
    total=unresolved=invalid=0

    def emit(s,kind,note,**where):
        findings.append(dict(kind=kind,**s.location(),**where,note=note))

    for wi,w in enumerate(plan['wires']):
        net,raw=w['net'],w['points']
        require(text(net) and isinstance(raw,list) and len(raw)>=2,f'invalid wire {wi}')
        path=[]
        for p in raw:
            if isinstance(p,str):
                if p not in pins:
                    unknown.add(p)
                path.append(pins.get(p))
            else:
                path.append(_xy(p,f'wire {wi}'))
        vertices.update(p for p in path if p is not None)
        previous=None
        for si,(a,b) in enumerate(zip(path,path[1:])):
            total+=1
            if a is None or b is None:
                unresolved+=1
                previous=None
                continue
            s=Segment(net,wi,si,a,b)
            if a==b or (a[0]!=b[0] and a[1]!=b[1]):
                emit(s,'zero_length' if a==b else 'diagonal','检查引脚坐标和正交走线。此段不参与交点分析。',span=[list(a),list(b)])
                invalid+=1
                previous=None
                continue
            lines.append(s)
            if view and any(not(view[0]<=x<=view[1] and view[2]<=y<=view[3]) for x,y in (a,b)):
                emit(s,'outside_view','导线超出预设导出范围，检查原理图截图是否裁切。',span=[list(a),list(b)])
            if previous and previous.axis==s.axis:
                i=s.axis
                if previous.a[i]<a[i]<b[i] or previous.a[i]>a[i]>b[i]:
                    straight.append((previous,s))
            previous=s
            for ref,box in boxes.items():
                if any(isinstance(p,str) and p.partition('.')[0]==ref for p in raw[si:si+2]):
                    continue
                i=s.axis
                if box[1-i]<a[1-i]<box[3-i]:
                    span=s.clip(box[i],box[i+2])
                    if span and span[0]!=span[1]:
                        emit(s,'through_body','导线进入其他符号本体框内部，检查图形遮挡。',ref=ref,span=span)

    _intersections(lines,emit)
    # A pin can be hit even when no second wire is present (notably NC).
    rules=plan.get('rules') or {}
    owners={ep:net for net,group in rules.get('groups',{}).items() for ep in group['required']}
    nc=set(rules.get('no_connect',[]))
    for ep,xy in pins.items():
        if ep not in owners and ep not in nc:
            continue
        for line in lines:
            if (ep in nc or line.net!=owners[ep]) and line.contains(xy):
                emit(line,'nc_pin' if ep in nc else 'foreign_pin',
                     '导线碰到明确禁接或归属其他网络的引脚。核对引脚编号、朝向与路径。',
                     pin=ep,expected=owners.get(ep),point=list(xy))
    # Preserve pin and branch vertices; the compiler requires explicit anchors.
    for prev,s in straight:
        p=s.a
        if vertices[p]==1 and p not in protected and not any(
                t is not s and t is not prev and t.contains(p) for t in lines):
            emit(prev,'collinear_vertex','相邻段共线，若无额外锚点可简化计划。',point=list(p))
    unchecked=['electrical_connectivity','junction_rendering','text_and_label_overlap','actual_saved_line_geometry']
    if unknown:
        unchecked.append('unresolved_pin_coordinates')
    if invalid:
        unchecked.append('invalid_segment_intersections')
    if not boxes or refs-set(boxes):
        unchecked.append('missing_symbol_body_boxes')
    if view is None:
        unchecked.append('view_clipping')
    summary=dict(wires=len(plan['wires']),segments=total,checked_segments=len(lines),
                 unresolved_segments=unresolved,invalid_segments=invalid,body_boxes=len(boxes),
                 counts=dict(sorted(Counter(row['kind'] for row in findings).items())))
    return dict(summary=summary,findings=findings,unchecked=unchecked,
                missing_pins=sorted(unknown),missing_body_boxes=sorted(refs-set(boxes)))


def _coverage(lines):
    # Compare the physical union per net, ignoring splits, orientation and line-group IDs.
    buckets={}
    for net,a,b in lines:
        x,y=_xy(a,net)
        u,v=_xy(b,net)
        require(text(net) and (x==u)!=(y==v),'expected a named nonzero orthogonal line')
        axis,constant,start,end=('V',x,y,v) if x==u else ('H',y,x,u)
        buckets.setdefault((net,axis,constant),[]).append(tuple(sorted((start,end))))
    result={}
    for key,spans in buckets.items():
        union=[]
        for start,end in sorted(spans):
            if union and start<=union[-1][1]:
                union[-1][1]=max(end,union[-1][1])
            else:
                union.append([start,end])
        result[key]=union
    return result


def archive_coverage(plan,inspected,raw):
    """A separate check of the saved SCH_PAGE in a native board export."""
    page=inspected['overlap']['pageUuid']
    require(text(page),'need the inspected page UUID')
    with ZipFile(BytesIO(raw)) as z:
        docs=[p for p in z.infolist() if p.filename.lower().endswith('.epru')]
        require(len(docs)==1,'expected one EPRU in board archive')
        src=z.read(docs[0]).decode('utf-8-sig')
    found=0
    active=False
    groups=set()
    names={}
    lines=[]
    for row in src.splitlines():
        if not row.strip():
            continue
        header,body=row.split('||',1)
        h=json.loads(header,object_pairs_hook=unique_object)
        typ=h['type']
        if typ=='DOCHEAD':
            doc=json.loads(body.removesuffix('|'),object_pairs_hook=unique_object)
            active=doc.get('docType')=='SCH_PAGE' and doc.get('uuid')==page
            found+=int(active)
        elif active and typ in ('WIRE','LINE','ATTR'):
            obj=json.loads(body.removesuffix('|'),object_pairs_hook=unique_object)
            if typ=='WIRE':
                require(h['id'] not in groups,'duplicate wire group')
                groups.add(h['id'])
            elif typ=='ATTR' and obj.get('key')=='NET':
                require(obj['parentId'] not in names,'duplicate net attribute')
                names[obj['parentId']]=obj['value']
            elif typ=='LINE' and obj.get('lineGroup'):
                lines.append((obj['lineGroup'],[obj['startX'],-obj['startY']],[obj['endX'],-obj['endY']]))
    require(found==1 and groups and groups==names.keys()=={k for k,a,b in lines},
            'page UUID or named wire groups differ. Check source format.')
    def at(p):
        return inspected['pins'][p] if isinstance(p,str) else p
    expected=_coverage((w['net'],at(a),at(b)) for w in plan['wires']
                       for a,b in zip(w['points'],w['points'][1:]))
    actual=_coverage((names[k],a,b) for k,a,b in lines)
    diff=sorted({k[0] for k in actual.keys()|expected.keys() if actual.get(k)!=expected.get(k)})
    require(not diff,f'changed archived line coverage on {diff}')
    return dict(page=page,wire_groups=len(groups),segments=len(lines),nets=len(set(names.values())),
                match=True,sha256=sha256(raw).hexdigest())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan',type=Path)
    parser.add_argument('--inspect',type=Path,help='matching single-sheet inspect.json')
    parser.add_argument('--archive',type=Path,help='compare named wire coverage in an exported .epro2 board')
    args=parser.parse_args()
    try:
        plan,digest=read_json(args.plan)
        inspected,sha=read_json(args.inspect) if args.inspect else (None,None)
        report=review(plan,inspected)
        if args.archive:
            require(inspected is not None,'--archive requires --inspect')
            report['archive']=archive_coverage(plan,inspected,args.archive.read_bytes())
            report['unchecked'].remove('actual_saved_line_geometry')
            report['unchecked'].append('saved_line_order_and_duplicate_multiplicity')
        print(json.dumps(dict(report,plan_sha256=digest,inspect_sha256=sha),ensure_ascii=False,indent=2,allow_nan=False))
    except (OSError,KeyError,TypeError,ValueError,OverflowError,BadZipFile) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())

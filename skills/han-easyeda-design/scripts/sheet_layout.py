"""Pack functional groups in reading order. Coordinates are schematic units, Y up."""
from collections import Counter
from math import ceil, floor

if __package__:
    from .check_schematic import require, text
    from .check_sch_grid import finite
    from .sheet_cells import draw_cell
    from .library_match import _position
else:
    from check_schematic import require, text
    from check_sch_grid import finite
    from sheet_cells import draw_cell
    from library_match import _position


def _width(name,size):
    return ceil(size*sum(0.7 if ord(c)<128 else 1.05 for c in name))


def _rows(cells,width,height,gap,joins):
    """Dynamic programming over row breaks; do not shrink symbols to force a fit."""
    ends={}
    for i,c in enumerate(cells):
        for n in c['nets']:
            ends.setdefault(n,[]).append(i)
    for net in joins:
        require(net in ends and len(ends[net])==2 and ends[net][1]==ends[net][0]+1,
                f'{net}: direct wire requires two adjacent cells in reading order')
    # Preserve explicit direct links. Prefer to keep small related groups on the same row.
    states=[{} for _ in range(len(cells)+1)]
    states[0][0]=(0,())
    tried=0
    for i,cell in enumerate(cells):
        if not states[i]:
            continue
        w,h=0,0
        for j in range(i,len(cells)):
            w+=cells[j]['w']+(gap if j>i else 0)
            h=max(h,cells[j]['h'])
            if w>width:
                break
            crossing=[n for n,uses in ends.items() if uses[0]<=j<uses[-1]]
            if joins.intersection(crossing):
                continue
            # Aesthetic tie-breaks only. Neither cost is an electrical constraint.
            penalty=((width-w)/width)**2 + .04*sum(len(ends[n])==2 for n in crossing)
            for used,(cost,rows) in states[i].items():
                total=used+h+(gap if i else 0)
                if total>height:
                    continue
                tried+=1
                next_state=(cost+penalty,rows+((i,j+1,w,h),))
                table=states[j+1]
                if total not in table or next_state<table[total]:
                    table[total]=next_state
    require(states[-1],f'cannot fit blocks in {width} x {height} usable area. Repartition the sheet or revise the verified frame.')
    used,(cost,rows)=min(states[-1].items(),key=lambda x:(x[1][0],x[0]))
    return rows,used,dict(feasible_transitions=tried,score=round(cost,5))


def _tip(cell,direction,net):
    def xy(k):
        return cell['pins'][k] if isinstance(k,str) else k
    hits=Counter(tuple(xy(p)) for w in cell['wires'] for p in w['points'])
    found=[]
    for w in cell['wires']:
        if w['net']!=net or len(w['points'])!=2:
            continue
        start,end=w['points']
        x,y=xy(start)
        if not isinstance(end,str) and end[1]==y and direction*(end[0]-x)>0 and hits[tuple(end)]==1:
            found.append((w,[x,y],end))
    require(len(found)==1,f'{net}: expected one outward horizontal stub per adjacent block')
    return found[0]


def _align(row,height,direct,step):
    # Offset each shorter block inside its reserved area. The row and title stay fixed.
    offsets=[((height-c['h'])//(2*step))*step for c in row]
    for i in sorted(range(len(row)),key=lambda j:-row[j]['h']):
        for j,direction in ((i+1,1),(i-1,-1)):
            if not 0<=j<len(row) or row[i]['h']<=row[j]['h']:
                continue
            a,b=row[i],row[j]
            targets=[]
            for n in sorted(set(direct)&a['nets']&b['nets']):
                rel_a=a['bounds'][3]-_tip(a,direction,n)[1][1]
                rel_b=b['bounds'][3]-_tip(b,-direction,n)[1][1]
                targets.append(offsets[i]+rel_a-rel_b)
            if targets:
                v=sorted(targets)[len(targets)//2]
                offsets[j]=max(0,min(height-b['h'],round(v/step)*step))
    return offsets


def _join(a,b,net,step):
    """Join two opposing free stubs. Preserve any existing T junction at the far end."""
    l,lp,lt=_tip(a,1,net)
    r,rp,rt=_tip(b,-1,net)
    require(lt[0]<rt[0],f'{net}: no routing corridor')
    mid=round((lt[0]+rt[0])/(2*step))*step
    bend=[] if lp[1]==rp[1] else [[mid,lp[1]],[mid,rp[1]]]
    # Keep a named start on the left. For an RC output the left stub is
    # already a branch on the filter's local output node.
    l['points']=[l['points'][0],*bend,r['points'][0]]
    b['wires'].remove(r)


def _label_wires(cells):
    result=[]
    seen=set()
    for cell in cells:
        for w in cell['wires']:
            net=w['net']
            item={'net':net,'points':w['points']}
            if w.get('branch'):
                require(net in seen,f'{net}: orphan branch')
                item['branch']=True
            elif net in seen:
                item['label']=True
            seen.add(net)
            result.append(item)
    return result


def arrange(groups,parts,symbols,nets,*,view,step=5,title='',subtitle='',direct=(),gap=20):
    """Return new drawing fields plus a report. Never reuse past placement coordinates."""
    require(isinstance(groups,list) and groups and all(isinstance(c,dict) for c in groups),'missing layout blocks')
    require(len(view)==4 and all(map(finite,view)),'expected minX,maxX,minY,maxY')
    require(type(step) is int and step>0 and finite(gap) and gap>0,'expected positive grid step and gap')
    require(isinstance(direct,(list,tuple)) and all(map(text,direct)) and len(set(direct))==len(direct),
            'direct requires distinct network names')
    require(all(isinstance(s,str) and not any(ord(c)<32 for c in s) for s in (title,subtitle)),'invalid heading')
    def up(v):return ceil(v/step)*step
    def down(v):return floor(v/step)*step
    gap=up(gap)
    left,right,low,high=view
    x0,x1,y0,y1=up(left+10),down(right-10),up(low+10),down(high-10)
    require(x0<x1 and y0<y1,'no usable space inside the view')
    refs=[r for g in groups for r in g['refs']]
    require(len(refs)==len(set(refs)) and set(refs)==set(parts),'layout must cover every selected ref exactly once')
    require(all(finite(g.get('order',0)) for g in groups),'invalid reading order')
    cells=[]
    for i,g in enumerate(sorted(groups,key=lambda v:v.get('order',0)),1):
        name=g.get('title',' / '.join(g['refs']))
        require(text(name) and all(ord(c)>=32 for c in name),'invalid cell heading')
        label=f'{i:02d}  {name}'
        c=draw_cell(g,parts,symbols,nets,step)
        c['pins']={p['ref']+'.'+str(pin['pinNumber']):_position(p,pin['x'],pin['y'])
                   for p in c['parts'] for pin in symbols[p['ref']]['pins']}
        x,y,u,v=c['bounds']
        c.update(title=label,w=up(max(u-x,_width(label,10))),h=up(v-y+22),
                 nets={w['net'] for w in c['wires']})
        cells.append(c)
    notes=[]
    def heading(x,y,name,size):
        notes.append(dict(x=x,y=y,text=name,size=size,bold=True,color='#185474'))
    if title or subtitle:
        require(_width(title,15)+_width(subtitle,10)+gap<=x1-x0,'header too wide for drawing area')
        if title:heading(x0,y1-15,title,15)
        if subtitle:heading(x1-_width(subtitle,10),y1-15,subtitle,10)
        y1-=up(36)
    # Allow one extra grid step above/below joined symbols when the frame permits it.
    # First solve with real dimensions so a compact sheet is never rejected for polish.
    rows,used,report=_rows(cells,x1-x0,y1-y0,gap,set(direct))
    if direct:
        padded=[]
        for i,j,w,h in rows:
            if used+2*step<=y1-y0 and any(set(direct)&c['nets'] for c in cells[i:j]):
                h+=2*step
                used+=2*step
            padded.append((i,j,w,h))
        rows=padded
    report['rows']=[]
    result=[]
    extra=down((y1-y0-used)/(len(rows)+1))
    y=y1-extra
    for i,j,w,h in rows:
        row=cells[i:j]
        space=down((x1-x0-w)/(len(row)+1))
        x=x0+space
        summary=[]
        for c,drop in zip(row,_align(row,h,direct,step)):
            xmin,ymin,xmax,ymax=c['bounds']
            dx=x-xmin+down((c['w']-(xmax-xmin))/2)
            dy=y-up(22)-ymax-drop
            heading(x,y-10,c['title'],10)
            c['pins']={k:[xpin+dx,ypin+dy] for k,(xpin,ypin) in c['pins'].items()}
            for p in c['parts']:
                p['x']+=dx
                p['y']+=dy
                result.append(p)
            for wire in c['wires']:
                wire['points']=[p if isinstance(p,str) else [p[0]+dx,p[1]+dy] for p in wire['points']]
            summary.append(dict(title=c['title'],refs=[p['ref'] for p in c['parts']],rect=[x,y-h,x+c['w'],y]))
            x+=c['w']+space+gap
        for a,b in zip(row,row[1:]):
            for n in sorted(set(direct)&a['nets']&b['nets']):
                _join(a,b,n,step)
        report['rows'].append(summary)
        y-=h+gap+extra
    return dict(parts=result,wires=_label_wires(cells),view=list(view),notes=notes,sch_grid={'step':step}),report

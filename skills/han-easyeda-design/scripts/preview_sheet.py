"""Local sheet review from projected or read-back pins. No editor or network calls."""
import argparse
from collections import Counter, defaultdict
from html import escape
import math
from pathlib import Path
import sys

if __package__:
    from .check_schematic import identifier, read_json, require, text
else:
    from check_schematic import identifier, read_json, require, text


def vector(values,n,where):
    require(isinstance(values,(tuple,list)) and len(values)==n and all(
        type(x) in (float,int) and math.isfinite(x) for x in values),f'{where}: expected {n} finite numbers')
    return tuple(values)


def number(n):
    return str(n) if isinstance(n,int) else format(n,'.12g')


def _symbols(source,refs,xy):
    """Accept only numeric absolute sheet primitives, never raw SVG markup."""
    require(isinstance(source,dict),'expected symbols by designator')
    rendered={}
    for ref,strokes in source.items():
        require(ref in refs and isinstance(strokes,list),f'invalid symbol {ref}')
        items=[]
        for stroke in strokes:
            require(isinstance(stroke,dict) and ('path' in stroke)!=('ellipse' in stroke),
                    f'{ref}: expected path or ellipse')
            if 'ellipse' in stroke:
                x,y,rx,ry=vector(stroke['ellipse'],4,ref)
                require(rx>0 and ry>0,f'{ref}: invalid ellipse radius')
                xy.extend(((x-rx,y-ry),(x+rx,y+ry)))
                items.append(f'<ellipse cx="{number(x)}" cy="{number(-y)}" rx="{number(rx)}" ry="{number(ry)}"/>')
            else:
                coords,closed=stroke['path'],stroke.get('closed',False)
                require(type(closed) is bool and isinstance(coords,list) and len(coords)>=(3 if closed else 2),
                        f'{ref}: invalid symbol path')
                pts=[vector(p,2,ref) for p in coords]
                xy.extend(pts)
                shape='polygon' if closed else 'polyline'
                points=' '.join(f'{number(x)},{number(-y)}' for x,y in pts)
                items.append(f'<{shape} points="{points}"/>')
        if items:
            rendered[ref]=''.join(items)
    return rendered


def _read(plan,geometry):
    left,right,low,high=vector(plan['view'],4,'view')
    require(left<right and low<high,'invalid view')
    refs={}
    for part in plan['parts']:
        ref=part['ref']
        require(identifier(ref) and ref not in refs,'bad or duplicate designator')
        refs[ref]=part
    pins,boxes={},{}
    names=geometry.get('pin_names',{})
    require(isinstance(names,dict),'expected pin_names object')
    for key,p in geometry['pins'].items():
        ref,sep,num=key.partition('.')
        require(ref in refs and sep and identifier(num),f'unknown pin {key}')
        pins[key]=vector(p,2,key)
    for ref,v in geometry.get('body_boxes',{}).items():
        x,y,u,w=vector(v,4,ref)
        require(ref in refs and x<=u and y<=w,f'invalid body box {ref}')
        boxes[ref]=(x,y,u,w)
    require(pins and set(refs)=={key.split('.')[0] for key in pins},
            'pin geometry must cover every planned designator')
    nets=defaultdict(list)
    owners={}
    for w in plan['wires']:
        net=w['net']
        require(text(net) and isinstance(w['points'],list) and len(w['points'])>=2,'invalid wire')
        path=[]
        for p in w['points']:
            if isinstance(p,str):
                require(p in pins,f'{net}: missing pin {p}')
                require(owners.setdefault(p,net)==net,f'{p}: multiple nets')
                path.append(pins[p])
            else:
                path.append(vector(p,2,net))
        nets[net].append(path)
    # Include material outside the requested view instead of silently clipping it.
    xy=list(pins.values())+[p for paths in nets.values() for line in paths for p in line]
    for x,y,u,v in boxes.values():
        xy.extend(((x,y),(u,v)))
    symbols=_symbols(geometry.get('symbols',{}),refs,xy)
    for note in plan.get('notes',[]):
        xy.append(vector([note['x'],note['y']],2,'note'))
    xs,ys=zip(*xy)
    bounds=min(left,min(xs)),max(right,max(xs)),min(low,min(ys)),max(high,max(ys))
    return refs,pins,boxes,names,nets,owners,bounds,symbols


def _distance(a,b):
    return abs(a[0]-b[0])+abs(a[1]-b[1])


def _paint(plan,refs,pins,boxes,names,nets,owners,bounds,symbols):
    left,right,low,high=bounds
    # All drawing positions stay in sheet units. Negate Y only when emitting SVG.
    font=max(3,min(8,(right-left)/85))
    inset=font*2
    view=(left-inset,-high-inset,right-left+2*inset,high-low+2*inset)
    out=['<svg xmlns="http://www.w3.org/2000/svg" id="sheet" aria-label="原理图几何预览" viewBox="'
         +' '.join(map(number,view))+'">',
         '<defs><pattern id="paper" patternUnits="userSpaceOnUse" width="10" height="10">'
         '<circle cx="5" cy="5" r=".48" fill="#c6d8df"/></pattern></defs>',
         f'<rect x="{view[0]}" y="{view[1]}" width="{view[2]}" height="{view[3]}" fill="url(#paper)"/>']
    used=list(boxes.values())
    for key,(x,y) in pins.items():
        used.append((x-1.8,y-1.8,x+1.8,y+1.8))
        ref=key.partition('.')[0]
        # Keep labels away from the pin stem between its anchor and the body.
        # This is only an exclusion zone, never a fabricated SVG stroke.
        if ref in symbols and ref in boxes:
            a,b,c,d=boxes[ref]
            u,v=min(c,max(a,x)),min(d,max(b,y))
            used.append((min(x,u)-.5,min(y,v)-.5,max(x,u)+.5,max(y,v)+.5))
    labels,omitted=[],[]

    def label(content,spots,size,style,group='',force=False,inside=None,description=''):
        # Labels are review overlays. Avoid known geometry, never move an actual wire.
        width=size*sum(.63 if ord(ch)<128 else 1 for ch in content)
        for spot in spots:
            x,y,align=spot[:3]
            vertical=len(spot)>3 and spot[3]
            start=(y if vertical else x)-{'start':0,'middle':width/2,'end':width}[align]
            # SVG -90° follows increasing schematic Y. Test the rotated box too.
            if vertical:
                a,b,c,d=x-size*.53,start-.8,x+size*.53,start+width+.8
                transform=f' transform="rotate(-90 {number(x)} {number(-y)})"'
            else:
                a,b,c,d=start-.8,y-size*.53,start+width+.8,y+size*.53
                transform=''
            if inside is not None and not (inside[0]+1<a<c<inside[2]-1 and inside[1]+1<b<d<inside[3]-1):
                continue
            if not force and (a<view[0] or c>view[0]+view[2] or b<low-inset or d>high+inset or
                              any(a<r and c>l and b<t and d>v for l,v,r,t in used if (l,v,r,t)!=inside)):
                continue
            used.append((a,b,c,d))
            labels.append(f'<text class="{style}" {group} x="{number(x)}" y="{number(-y)}" '
                          f'font-size="{size:g}" text-anchor="{align}"{transform}>{escape(content)}</text>')
            return
        omitted.append(description)

    for note in plan.get('notes',[]):
        size=vector([note['size']],1,'note size')[0]
        require(size>0 and text(note['text']),'invalid note')
        label(note['text'],[(note['x'],note['y'],'start')],size,'note',force=True)
    for ref,part in refs.items():
        tip=escape(' · '.join(str(k) for k in (ref,part.get('mpn'),part.get('footprint')) if k))
        if ref in symbols:
            out.append(f'<g class="symbol"><title>{tip}</title>{symbols[ref]}</g>')
        elif ref in boxes:
            x,y,u,v=boxes[ref]
            out.append(f'<rect class="body" x="{x}" y="{-v}" width="{u-x}" height="{v-y}" rx="1.3">'
                       f'<title>{tip}</title></rect>')
    identifiers={net:i for i,net in enumerate(nets,1)}
    for net,paths in nets.items():
        i=identifiers[net]
        degree=Counter()
        out.append(f'<g class="route" data-net="{i}"><title>{escape(net)}</title>')
        for path in paths:
            for p,q in zip(path,path[1:]):
                degree.update((p,q))
                used.append((min(p[0],q[0])-.5,min(p[1],q[1])-.5,max(p[0],q[0])+.5,max(p[1],q[1])+.5))
            coords=' '.join(f'{number(x)},{number(-y)}' for x,y in path)
            out.append(f'<polyline points="{coords}"/><polyline class="hit" points="{coords}"/>')
        for (x,y),count in degree.items():
            if count>=3:
                out.append(f'<circle class="junction" cx="{x}" cy="{-y}" r="1.7"/>')
        out.append('</g>')
    for ref,part in refs.items():
        x,y=vector([part['x'],part['y']],2,ref)
        if ref in boxes:
            a,b,c,d=boxes[ref]
        else:
            a,b,c,d=x,y,x,y
        gap=.86*font
        spots=[(x,d+gap,'middle'),(c+gap,y,'start'),(a-gap,y,'end'),(x,b-gap,'middle'),
               (a-gap,d+gap,'end'),(c+gap,d+gap,'start')]
        label(ref,spots,font*1.12,'ref',description='位号 '+ref)
        value=plan.get('rules',{}).get('parts',{}).get(ref,{}).get('Value')
        if text(value):
            label(value,[(c+gap,y-font*1.35,'start'),(a-gap,y-font*1.35,'end'),
                         (x,b-gap,'middle'),(x,d+gap,'middle'),(c+gap,y+font*1.35,'start'),
                         (a-gap,y+font*1.35,'end')],font*.94,'value',description=f'元件值 {ref} · {value}')
    endpoints=set(pins.values())
    # Prefer parallel lettering for dense vertical runs. Keep isolated labels horizontal.
    vertical_tips=[p for paths in nets.values() for path in paths
                   for p,q in ((path[0],path[1]),(path[-1],path[-2]))
                   if p[0]==q[0] and p not in endpoints]
    def crowded(point,points):
        x,y=point
        return any(0<abs(x-u)<font*4 and v==y for u,v in points)
    branches={(w['net'],tuple(pins[p] if isinstance(p,str) else tuple(p) for p in w['points']))
              for w in plan['wires'] if w.get('branch')}
    for net,paths in nets.items():
        group=f'data-net="{identifiers[net]}"'
        for path in paths:
            if (net,tuple(path)) in branches:
                continue
            spots=[]
            for end,other in ((path[-1],path[-2]),(path[0],path[1])):
                if end in endpoints:
                    continue
                x,y=end
                if y==other[1]:
                    spots.append((x+3 if x>other[0] else x-3,y,'start' if x>other[0] else 'end'))
                elif x==other[0]:
                    sign=1 if y>other[1] else -1
                    horizontal=(x,y+font*sign,'middle')
                    vertical=(x,y+3*sign,'start' if sign>0 else 'end',True)
                    spots.extend([vertical,horizontal] if crowded(end,vertical_tips) else [horizontal,vertical])
            for p,q in sorted(zip(path,path[1:]),key=lambda ab:-_distance(*ab)):
                x,y=(p[0]+q[0])/2,(p[1]+q[1])/2
                if p[1]==q[1]:
                    spots.extend([(x,y+font*.8,'middle'),(x,y-font*.8,'middle')])
                elif p[0]==q[0]:
                    spots.extend([(x+4,y,'start'),(x-4,y,'end'),
                                  (x+font*.7,y,'middle',True),(x-font*.7,y,'middle',True)])
            label(net,spots,font*.88,'net',group,description=f'网名 {net} · 起点 {path[0]}')
    for key,(x,y) in pins.items():
        ref,_,num=key.partition('.')
        net=owners.get(key)
        group=f'data-net="{identifiers.get(net,-1)}"'
        desc=' · '.join(str(v) for v in (key,names.get(key),net or '未见计划导线',f'({x}, {y})') if v)
        out.append(f'<circle class="pin" {group} cx="{x}" cy="{-y}" r="1.7">'
                   f'<title>{escape(desc)}</title></circle>')
        name=names.get(key)
        box=boxes.get(ref)
        a,b,c,d=box or (x,y,x,y)
        vertical_pin=box and a<=x<=c and (y<=b or y>=d)
        if text(name) and name!=num:
            spots=[]
            if vertical_pin:
                spots.append((x,b+3,'start',True) if y<=b else (x,d-3,'end',True))
            elif box and b<=y<=d and (x<=a or x>=c):
                spots.append((a+3,y,'start') if x<=a else (c-3,y,'end'))
            label(name,spots,font*.82,'pinname',group,inside=box,description=f'引脚名 {key} · {name}')
        side=1 if x<=refs[ref]['x'] else -1
        align='start' if side>0 else 'end'
        spots=[(x+side*3.3,y,align),(x+side*3,y+4.7,align),
               (x-side*3,y+4.7,'end' if side>0 else 'start'),(x+side*3,y-4.7,align)]
        if vertical_pin:
            sign=1 if y<=b else -1
            rotated=[(x+offset,y+3*s,'start' if s>0 else 'end',True)
                     for s in (sign,-sign) for offset in (4.7,-4.7)]
            spots=rotated+spots if crowded((x,y),endpoints) else spots+rotated
        label(num,spots,font*.79,'pinlabel',group,description='引脚号 '+key)
    return ''.join(out+labels)+'</svg>',omitted


STYLE="""
*{box-sizing:border-box}body{margin:0;background:#eff3f5;color:#183648;font:14px/1.5 "Segoe UI","Microsoft YaHei",sans-serif}
main{max-width:1660px;margin:auto;padding:20px 3vw}header,nav,section,footer{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header,footer{justify-content:space-between}h1{font-size:24px;margin:0}small{font-size:13px;color:#576e79}p{margin:4px 0 15px;overflow-wrap:anywhere}
strong{font-size:13px;padding:4px 10px;background:#fff2d7;color:#874d10;border-radius:5px}
nav{margin-bottom:10px}nav span{margin-right:auto}button,select{background:white;border:1px solid #c4d4da;border-radius:5px;padding:7px 12px;
color:#173c50;font:inherit;cursor:pointer}select{max-width:56vw}button:hover{background:#e3f4f2}button:focus-visible,select:focus-visible{outline:2px solid #008778}
#paperbox{width:100%;overflow:auto;max-height:73vh;background:white;border:1px solid #cfdbdf;border-radius:8px}
svg{display:block;width:100%;font-family:Consolas,"Microsoft YaHei",monospace}text{dominant-baseline:central;pointer-events:none}
.note{fill:#365f75;font-weight:600}.ref{font-weight:bold;fill:#1c3342}.value{fill:#6b3f78}.body{stroke:#809caa;stroke-dasharray:3 1.5;stroke-width:.8;fill:#eaf3f7}
.symbol{fill:none;stroke:#243e5e;stroke-width:1;stroke-linejoin:round;stroke-linecap:round}.pinname{fill:#243e5e}.marked.pinname{fill:#b83408;font-weight:bold}
.route{stroke:#1a7a75;stroke-width:1.15;stroke-linejoin:round;stroke-linecap:round;fill:none}.hit{stroke:transparent;stroke-width:6}
.pin{stroke:#994614;stroke-width:.7;fill:#fff2ca}.junction{stroke:none;fill:#1a7a75}.pinlabel{fill:#86552b}.net{fill:#146764}
[data-net]{cursor:pointer}.dim{opacity:.22}.marked.route{stroke:#d3400e;stroke-width:1.8}.marked .junction,.marked.net,.marked.pin{fill:#d3400e}
.marked.net{font-weight:bold}.marked.pin{stroke:white}.route:hover{stroke:#d3400e}
section{margin:10px 0;min-height:32px}section span{background:#fff;border-radius:4px;padding:4px 8px;overflow-wrap:anywhere}section b{color:#bb4017}
details{margin:10px 0;background:white;padding:8px 12px;border-radius:6px;overflow-wrap:anywhere}
summary{cursor:pointer;font-weight:600}details ul{margin:6px 0;padding-left:1.5em}#omitted summary{color:#8d420e}
footer{border-top:1px solid #ccdadf;padding-top:10px;color:#526873;font-size:13px}
@media(max-width:670px){main{padding:12px}h1{font-size:19px}nav span{display:none}svg{min-width:760px}}
"""

CONTROLS="""
const sheet=document.querySelector('#sheet'), pick=document.querySelector('#choice'), detail=document.querySelector('#detail');
function highlight(){
  const selected=pick.value;
  sheet.querySelectorAll('[data-net]').forEach(el=>{
    el.classList.toggle('dim',!!selected && el.dataset.net!==selected);
    el.classList.toggle('marked',!!selected && el.dataset.net===selected);
  });
  detail.replaceChildren(document.querySelector('#list'+selected).content.cloneNode(true));
}
pick.addEventListener('change',highlight);
sheet.addEventListener('click',e=>{
  const id=e.target.closest('[data-net]')?.dataset.net;
  if(id && id!=='-1'){pick.value=pick.value===id?'':id;highlight();}
});
let pct=100;
document.querySelectorAll('[data-zoom]').forEach(b=>b.addEventListener('click',()=>{
  const factor=Number(b.dataset.zoom);
  pct=factor?Math.max(100,Math.min(400,pct+factor)):100;
  sheet.style.width=pct+'%';
  document.querySelector('#reset').textContent=pct+'%';
}));
highlight();
"""


CHECK_TEXT={
    'No new system-level rail or logic review in this layout pass.':'本轮仅重排，未重新核算系统供电和逻辑电平。',
    'no supply checks declared':'未设置供电检查',
    'no logic receiver checks declared':'未设置逻辑接收端检查',
    'pull_resistor: external drivers, internal pulls and power-up sampling':'上下拉电阻的外部驱动、内部上下拉与上电采样',
    'decoupling: vendor_pin_requirements':'原厂对各供电脚的去耦要求',
    'decoupling: regulator_stability':'稳压器稳定性',
    'decoupling: PDN_impedance_and_load_step':'供电网络阻抗与负载阶跃响应',
    'rc_lowpass: load model, real step response and capacitor derating':'RC 滤波器负载模型、实际阶跃响应与电容降额',
}


def _details(name,title,items):
    if not items:
        return ''
    rows=''.join('<li>'+escape(item)+'</li>' for item in items)
    return f'<details id="{name}"><summary>{escape(title)}</summary><ul>{rows}</ul></details>'


def _review(review):
    """Show supplied estimates only. The geometry does not establish electrical limits."""
    require(isinstance(review,dict),'expected a review object')
    rows=[]
    for key in ('rails','signals','connectivity_only','pending'):
        require(isinstance(review.get(key,[]),list),f'review.{key}: expected a list')
    for r in review.get('rails',[]):
        require(isinstance(r,dict) and text(r.get('net')),'invalid review rail')
        values=vector([r[k] for k in ('capacity_ma','load_ma','reserve_ma','remaining_ma')],4,r['net'])
        capacity,load,reserve,remaining=map(number,values)
        rows.append(f"{r['net']}　可供 {capacity} mA，负载 {load} mA，预留 {reserve} mA，剩余 {remaining} mA")
    for s in review.get('signals',[]):
        require(isinstance(s,dict) and text(s.get('net')),'invalid review signal')
        low,high=map(number,vector([s['low_margin_v'],s['high_margin_v']],2,s['net']))
        path=f"（{s['driver']} → {s['receiver']}）" if s.get('driver') and s.get('receiver') else ''
        rows.append(f"{s['net']}{path}　低电平裕量 {low} V，高电平裕量 {high} V")
    nets=review.get('connectivity_only',[])
    pending=review.get('pending',[])
    require(all(map(text,nets+pending)),'invalid review net or pending check')
    if nets:
        rows.append('架构检查仅核对连接的网络　'+'、'.join(nets))
    rows.extend('待核　'+CHECK_TEXT.get(item,item) for item in pending)
    title='供电预算与待核项（按输入条件估算，非实测）' if review.get('rails') else '检查范围与待核项'
    return _details('review',title,rows)


def render(plan,geometry):
    """Render a visual aid only. Missing terminal coordinates must not be invented."""
    parsed=_read(plan,geometry)
    refs,pins,boxes,names,nets,owners,_,symbols=parsed
    svg,omitted=_paint(plan,*parsed)
    warnings=_details('omitted',f'未定位的标注（{len(omitted)} 项），展开核对',omitted)
    review=_review(plan.get('review',{}))
    options=['<option value="">全部网络</option>']
    lists=['<template id="list">选择网络或点击导线，查看该网络的计划引脚。悬停端点可查看坐标。</template>']
    for i,net in enumerate(nets,1):
        keys=[k for k,v in owners.items() if v==net]
        options.append(f'<option value="{i}">{escape(net)} · {len(keys)} 脚</option>')
        lists.append(f'<template id="list{i}"><b>{escape(net)}</b>')
        for k in keys:
            name=names.get(k)
            display=k+(' · '+str(name) if name and str(name)!=k.partition('.')[2] else '')
            lists.append(f'<span>{escape(display)}</span>')
        lists.append('</template>')
    scope=escape(str(plan.get('scope','')))
    info=f'{len(refs)} 个器件　{len(pins)} 个引脚　{len(nets)} 个网络'
    missing=len(refs.keys()-boxes.keys()-symbols.keys())
    fallback=len(boxes.keys()-symbols.keys())
    note=f'{len(symbols)} 个器件按库符号笔画投影。' if symbols else ''
    if fallback:
        note+=f'{fallback} 个器件以虚框显示本体范围。'
    if missing:
        note+=f'{missing} 个器件缺少本体框，仅画引脚。'
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'">'
            '<title>原理图几何预览</title><style>'+STYLE+'</style><main>'
            '<header><h1>原理图几何预览</h1><strong>离线预测</strong></header><p>'+scope+'</p>'
            '<nav><label for="choice">高亮网络</label><select id="choice">'+''.join(options)+'</select>'
            '<span>'+info+'</span><button data-zoom="-50" aria-label="缩小">−</button>'
            '<button id="reset" data-zoom="0" title="还原比例">100%</button><button data-zoom="50" aria-label="放大">＋</button></nav>'
            '<div id="paperbox">'+svg+'</div><section id="detail" aria-live="polite"></section>'+''.join(lists)
            +warnings+review
            +'<footer>引脚与计划导线预测。'+note+'网络与引脚文字仅辅助定位。'
            +'<small>实际符号、文字位置、连通性与 DRC 需在 EDA 中复查。</small></footer></main>'
            '<script>'+CONTROLS+'</script></html>')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan',type=Path)
    parser.add_argument('geometry',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    try:
        require(args.out.suffix.lower()=='.html' and not args.out.exists(),'Use a new .html path')
        plan,digest=read_json(args.plan)
        sheet=read_json(args.geometry)[0]
        if sheet.get('operation')=='inspect':
            require(sheet['info']['input_sha256']==digest,'library receipt belongs to a different input plan')
            from library_match import project
            sheet=project(plan,sheet['records'])['geometry']
        html=render(plan,sheet)
        with args.out.open('x',encoding='utf-8') as stream:
            stream.write(html)
        print('Sheet prediction:',args.out)
    except (OSError,KeyError,TypeError,ValueError,IndexError,AttributeError,OverflowError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())

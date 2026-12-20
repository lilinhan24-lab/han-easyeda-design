"""Generate a standalone read-only viewer from supplied numeric traces and check results."""
import argparse
from html import escape
import json
from math import isfinite
from pathlib import Path
import sys


def _records(obj, key, empty=False):
    rows = obj.get(key)
    if not isinstance(rows, list) or (not empty and not rows) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f'Expected an array of objects for {key}')
    return rows


def _strings(obj, *fields):
    if not all(isinstance(obj.get(k), str) for k in fields):
        raise ValueError(f'Expected text fields {fields}')
    return {k: obj[k] for k in fields}


def _flag(obj, key):
    if type(obj.get(key)) is not bool:
        raise ValueError(f'Expected boolean {key}')
    return obj[key]


def _valid_number(x):
    return (type(x) is int and abs(x) < 2**53) or (type(x) is float and isfinite(x))


def _validate(data):
    if not isinstance(data, dict):
        raise ValueError('Expected a JSON object')
    result = _strings(data, 'title', 'model', 'conditions')
    result['checks'] = [{**_strings(c, 'metric', 'value', 'limit'), 'pass': _flag(c, 'pass')}
                        for c in _records(data, 'checks', empty=True)]
    plots = result['plots'] = []
    for p in _records(data, 'plots'):
        plot = dict(_strings(p, 'title', 'x_label', 'y_label'), log_x=_flag(p, 'log_x'), traces=[])
        for t in _records(p, 'traces'):
            trace = _strings(t, 'name')
            xy = t.get('xy')
            if not isinstance(xy, list) or not xy:
                raise ValueError('Expected nonempty xy samples')
            for i, point in enumerate(xy):
                if not (isinstance(point, (list, tuple)) and len(point) == 2 and all(map(_valid_number, point))):
                    raise ValueError(f'Invalid xy sample {i} in {trace["name"]}')
                if plot['log_x'] and point[0] <= 0:
                    raise ValueError(f'Logarithmic x must be positive at sample {i} in {trace["name"]}')
            # Preserve sweep order, repeated x positions and the original sample values.
            plot['traces'].append(dict(trace, xy=xy))
        plots.append(plot)
    return result


_STYLE = """
:root{color-scheme:light;--ink:#142c45;--muted:#546880;--line:#d7e1eb;--blue:#2157b6;--green:#087965;--red:#b13721}
*{box-sizing:border-box}body{margin:0;background:#f2f6fa;color:var(--ink);
 font:14px/1.5 "Segoe UI","Microsoft YaHei",sans-serif}
main{width:min(1600px,96%);margin:auto;padding:24px 0}
h1,h2,p{margin:0}h1{font-size:clamp(21px,2vw,30px);line-height:1.35;letter-spacing:-.035em}
h2{font-size:16px;font-weight:650}h1,h2,span,td,p{overflow-wrap:anywhere}
header,.band,.actions,.cap,.legend,.tools{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
header,.band,.cap{justify-content:space-between}header{margin:0 3px 14px}
header>div{flex:1;min-width:220px}.brand{color:#345e91;font-size:12px;letter-spacing:.14em;font-weight:650;
 display:flex;align-items:center;gap:7px;margin-bottom:6px}.brand svg{width:36px;height:17px}
a,button{font:inherit;color:inherit}button,a.pill{border:1px solid var(--line);background:white;
 padding:5px 10px;border-radius:6px;cursor:pointer;transition:background .15s}
button{font-size:12px}button:hover:not(:disabled){background:#edf5ff;border-color:#88abda}
button:focus-visible,a:focus-visible,.wave:focus-visible{outline:2px solid #166ade;outline-offset:1px}
button:disabled{cursor:default;color:#8596a9}
a.pill{color:var(--green);font-weight:650;text-decoration:none;padding:8px 14px;background:#effbf6;border-color:#abdacc}
a.pill.warn{color:var(--red);background:#fff6ef;border-color:#f3c5ac}
.meta{border-left:3px solid #4281be;padding-left:12px;margin:12px 2px 16px;color:var(--muted);font-size:13px}
.meta p{display:flex;gap:12px}.meta p+p{margin-top:4px}.meta b{color:var(--ink);white-space:nowrap;min-width:4em}
.meta span{white-space:pre-wrap}
.band{margin:10px 2px;font-size:12px;color:var(--muted)}
#plots{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.card,#checks{background:white;border:1px solid var(--line);border-radius:12px;
 box-shadow:0 2px 5px #102a4910;min-width:0;padding:14px 18px}
.card.wide,.card:only-child{grid-column:1/-1}
.cap{margin-bottom:8px}.cap h2{flex:1;min-width:135px}
.idx{color:#37699a;font:600 12px Consolas,monospace;margin-right:10px}.actions{gap:6px}
.axis{color:var(--muted);font-size:12px}.xaxis{text-align:center;margin-top:-1px}
.axisline{display:flex;gap:14px;justify-content:space-between;align-items:flex-start}
.axisline small{font:11px/1.6 "Segoe UI","Microsoft YaHei",sans-serif;white-space:nowrap}
.wave{height:clamp(194px,24vh,310px);position:relative;touch-action:pan-y;cursor:crosshair;
 user-select:none;outline:none;isolation:isolate}.wide .wave,.card:only-child .wave{height:clamp(325px,47vh,560px)}
canvas{display:block;position:absolute;width:100%;height:100%;top:0;left:0}
.legend{margin-top:9px;color:var(--ink);border-top:1px solid #edf1f7;padding-top:10px;gap:6px}
.legend button{display:flex;align-items:center;gap:7px;min-width:0;max-width:100%;padding:5px 8px;text-align:left}
.legend button[aria-pressed=false]{opacity:.5;text-decoration:line-through}
.swatch{height:3px;border-radius:3px;width:17px;flex:none}
.reading{font:12px/1.45 Consolas,monospace;color:#244e80;white-space:normal}
#checks{margin-top:16px;scroll-margin-top:12px}.tablebox{overflow:auto}
table{width:100%;border-collapse:collapse;font-size:13px}
td,th{text-align:left;padding:9px 12px;border-bottom:1px solid #e5ebf2;vertical-align:top}
th{background:#f5f8fc;color:var(--muted)}th:last-child{width:100px}
td:nth-child(2),td:nth-child(3){font-variant-numeric:tabular-nums;white-space:pre-wrap}
tr.issue{background:#fff8f4}tr.issue td:last-child{color:var(--red)}
td:last-child{color:var(--green);font-weight:650;white-space:nowrap}
footer{font-size:12px;color:var(--muted);margin:13px 3px 0}
@media(max-width:1020px){#plots{grid-template-columns:1fr}.wave{height:245px}}
@media(max-width:540px){.card,#checks{padding:10px}main{padding:12px 0}.actions button{padding:4px 7px}
 .cap{gap:4px}.wave{height:215px}td,th{padding:7px 4px}th:last-child{width:auto}}
@media print{body{background:white}main{width:100%}.actions,.tools{display:none}#plots{grid-template-columns:1fr}
 .card,tr{break-inside:avoid}.card{box-shadow:none}th{background:white}}
"""

_SCRIPT = """
'use strict';
const plots=JSON.parse(document.getElementById('plot-data').textContent);
const palette=['#155fc7','#d16b12','#008675','#8c45c2','#b03668','#64760e'];
function make(parent,tag,cls,text){
 const el=document.createElement(tag); if(cls)el.className=cls;
 if(text!==undefined)el.textContent=text;parent.append(el);return el;
}
function button(parent,text,action){
 const el=make(parent,'button','',text);el.type='button';el.addEventListener('click',action);return el;
}
function compact(v,digits=5){
 if(v===0)return '0';
 if(Math.abs(v)>=0.001 && Math.abs(v)<1000)return String(Number(v.toPrecision(digits)));
 const scale=3*Math.floor(Math.log10(Math.abs(v))/3);
 if(scale < -12 || scale > 12)return v.toExponential(digits-1);
 const prefix=['p','n','µ','m','','k','M','G','T'][4+scale/3];
 return Number((v/10**scale).toPrecision(digits))+prefix;
}
function ticks(a,b,count){
 const q=(b-a)/count, base=10**Math.floor(Math.log10(q));
 const delta=([1,2,2.5,5,10].find(n=>n*base>=q)||10)*base, result=[];
 if(!Number.isFinite(delta)||delta<=0)return [a,b];
 const start=Math.ceil(a/delta-1e-9);
 for(let i=0;i<=count+2;i++){const v=(i+start)*delta;if(v>b+delta*1e-8)break;result.push(v)}
 return result;
}
function chart(p,index){
 const card=make(document.getElementById('plots'),'article','card');
 const cap=make(card,'div','cap'),title=make(cap,'h2');
 make(title,'span','idx',String(index+1).padStart(2,'0'));make(title,'span','',p.title);
 const actions=make(cap,'div','actions');
 const reset=button(actions,'全范围',restore);
 const wide=button(actions,'展开',()=>{
   wide.textContent=card.classList.toggle('wide')?'收起':'展开';card.scrollIntoView({block:'nearest'});
 });
 if(plots.length===1)wide.hidden=true;
 const axis=make(card,'div','axis axisline');make(axis,'span','',p.y_label);
 make(axis,'small','',p.log_x?'对数横轴':'线性横轴');
 const frame=make(card,'div','wave');frame.tabIndex=0;frame.setAttribute('role','group');
 frame.setAttribute('aria-label',p.title+'，左右键切换采样点，Esc 恢复范围');
 const base=make(frame,'canvas'),overlay=make(frame,'canvas');
 const g=base.getContext('2d'),pen=overlay.getContext('2d');
 make(card,'div','axis xaxis',p.x_label);
 const legend=make(card,'div','legend');
 const tx=x=>p.log_x?Math.log10(x):x, ux=x=>p.log_x?10**x:x;
 const curves=p.traces.map((t,i)=>{
  const color=palette[i%palette.length];
  const c={color,enabled:true,xy:t.xy.map(([x,y])=>({x,y,u:tx(x)}))};
  const toggle=button(legend,'',()=>{
   if(c.enabled&&curves.filter(v=>v.enabled).length===1)return;
   c.enabled=!c.enabled;toggle.setAttribute('aria-pressed',String(c.enabled));draw();
  });
  toggle.setAttribute('aria-pressed','true');toggle.title='切换显示 '+t.name;
  make(toggle,'i','swatch').style.background=color;make(toggle,'span','',t.name);
  c.read=make(toggle,'span','reading');return c;
 });
 let allA=Infinity,allB=-Infinity;
 for(const c of curves)for(const pt of c.xy){allA=Math.min(allA,pt.u);allB=Math.max(allB,pt.u)}
 if(allA===allB){const d=p.log_x?.5:(Math.abs(allA)*.05||1);allA-=d;allB+=d}
 let a=allA,b=allB,w,h,left,right,bottom,ymin,ymax,drag=null,position=null,samples=[];
 const top=10;
 const X=u=>left+(u-a)/(b-a)*(right-left);
 const Y=y=>bottom-(y-ymin)/(ymax-ymin)*(bottom-top);
 const U=pixel=>a+(b-a)*(pixel-left)/(right-left);
 function line(ctx,x0,y0,x1,y1,color,width=1){
  ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=width;ctx.moveTo(x0,y0);ctx.lineTo(x1,y1);ctx.stroke();
 }
 function restore(){a=allA;b=allB;drag=position=null;draw()}
 function draw(){
  w=frame.clientWidth;h=frame.clientHeight;
  if(w<100||h<80)return;
  const ratio=window.devicePixelRatio||1;
  for(const canvas of [base,overlay]){
    canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio);
    canvas.getContext('2d').setTransform(ratio,0,0,ratio,0,0);
  }
  reset.disabled=(a===allA&&b===allB);
  let lo=Infinity,hi=-Infinity;
  const unique=new Set();
  for(const c of curves)if(c.enabled)for(const pt of c.xy){
    if(pt.u<a||pt.u>b)continue;
    lo=Math.min(lo,pt.y);hi=Math.max(hi,pt.y);unique.add(pt.u);
  }
  samples=Array.from(unique).sort((l,r)=>l-r);
  if(!samples.length){g.fillStyle='#48657b';g.fillText('当前范围没有采样点，请恢复全范围',10,h/2);position=null;cursor();return}
  const pad=.09*(hi-lo)||Math.abs(lo)*.05||1;
  ymin=lo-pad;ymax=hi+pad;
  const ys=ticks(ymin,ymax,Math.max(3,Math.floor((h-25)/34)));
  g.font='11px Consolas,monospace';g.fillStyle='#506781';
  const format=(v,range)=>Math.abs(v)>10000*range?v.toPrecision(10):compact(v);
  left=Math.ceil(Math.max(32,...ys.map(v=>g.measureText(format(v,ymax-ymin)).width)))+10;
  right=w-22;bottom=h-24;g.textBaseline='middle';g.textAlign='right';
  for(const v of ys){
    line(g,left,Y(v),right,Y(v),v===0?'#b5c7da':'#dce6f1');
    g.fillText(format(v,ymax-ymin),left-7,Y(v));
  }
  g.textAlign='center';g.textBaseline='alphabetic';
  const count=Math.max(2,Math.floor((right-left)/75));
  const labels=[];
  if(p.log_x && (b-a)>=1){
   const step=Math.max(1,Math.ceil((b-a)/count));
   for(let decade=Math.floor(a);decade<=Math.ceil(b);decade++){
    for(let m=1;m<10;m++){
     const u=decade+Math.log10(m);if(u<a||u>b)continue;
     const major=(m===1&&decade%step===0);
     if(major||step===1)line(g,X(u),top,X(u),bottom,major?'#d3e0ee':'#ecf1f7');
     if(major||((m===2||m===5)&&3*(b-a)<=count))labels.push(u);
    }
   }
  }else{
   for(const v of ticks(ux(a),ux(b),count)){
    if(p.log_x && v<=0)continue;
    const u=tx(v);line(g,X(u),top,X(u),bottom,'#dde6f0');labels.push(u);
   }
  }
  let last=-Infinity;
  for(const u of labels){
    const label=format(ux(u),ux(b)-ux(a)),r=g.measureText(label).width/2;
    if(X(u)-r<=last+5||X(u)+r>w)continue;
    g.fillText(label,X(u),h-7);last=X(u)+r;
  }
  line(g,left,top,left,bottom,'#9eb6cc');line(g,left,bottom,right,bottom,'#9eb6cc');
  g.save();g.beginPath();g.rect(left,top,right-left,bottom-top);g.clip();
  for(const c of curves)if(c.enabled){
    g.strokeStyle=c.color;g.lineWidth=1.9;g.lineJoin='round';g.beginPath();
    for(const pt of c.xy)g.lineTo(X(pt.u),Y(pt.y));g.stroke();
    if(c.xy.length<=15)for(const pt of c.xy){
     g.beginPath();g.fillStyle=c.color;g.arc(X(pt.u),Y(pt.y),2.6,0,Math.PI*2);g.fill();
    }
  }
  g.restore();cursor();
 }
 function cursor(){
   pen.clearRect(0,0,w,h);
   if(drag!==null&&position!==null){
    pen.fillStyle='#166edf18';pen.fillRect(drag,top,position-drag,bottom-top);
   }
   if(position!==null&&samples.length){
    pen.setLineDash([3,3]);line(pen,position,top,position,bottom,'#6584a5');pen.setLineDash([]);
   }
   for(const c of curves){
     c.read.textContent='';c.read.removeAttribute('title');
     if(!c.enabled||position===null||!samples.length)continue;
     let best=null,dist=Infinity;
     for(const pt of c.xy)if(pt.u>=a&&pt.u<=b){
       const d=Math.abs(X(pt.u)-position);if(d<dist){dist=d;best=pt}
     }
     if(!best){c.read.textContent='范围内无点';continue}
     c.read.textContent='('+compact(best.x,6)+', '+compact(best.y,6)+')';
     c.read.title=p.x_label+' = '+best.x+'  '+p.y_label+' = '+best.y;
     pen.fillStyle=c.color;pen.strokeStyle='white';pen.lineWidth=1.7;pen.beginPath();
     pen.arc(X(best.u),Y(best.y),4.3,0,2*Math.PI);pen.fill();pen.stroke();
   }
 }
 const pixel=e=>Math.max(left,Math.min(right,e.clientX-frame.getBoundingClientRect().left));
 frame.addEventListener('pointerdown',e=>{
   if(e.button!==0||!samples.length)return;
   frame.setPointerCapture(e.pointerId);drag=position=pixel(e);cursor();
 });
 frame.addEventListener('pointermove',e=>{position=pixel(e);cursor()});
 frame.addEventListener('pointerup',e=>{
   if(drag===null)return;
   const x=pixel(e),start=drag;drag=null;
   if(Math.abs(x-start)>10){
     const lo=U(Math.min(x,start)),hi=U(Math.max(x,start));
     if(samples.filter(u=>u>=lo&&u<=hi).length>=2){
       a=lo;b=hi;position=null;draw();return;
     }
   }
   position=x;cursor();
 });
 frame.addEventListener('pointercancel',()=>{drag=position=null;cursor()});
 frame.addEventListener('dblclick',restore);
 frame.addEventListener('keydown',e=>{
    if(e.key==='Escape'){restore();return}
    if(!samples.length||!['ArrowLeft','ArrowRight'].includes(e.key))return;
    e.preventDefault();
    const next=e.key==='ArrowRight';
    const at=position===null?(next?-Infinity:Infinity):position;
    const i=next?samples.find(u=>X(u)>at+.00001):samples.slice().reverse().find(u=>X(u)<at-.00001);
    if(i!==undefined){position=X(i);cursor()}
 });
 new ResizeObserver(()=>{drag=position=null;draw()}).observe(frame);
 draw();return restore;
}
const resets=plots.map(chart);
document.getElementById('restore').onclick=()=>resets.forEach(fn=>fn());
const failed=document.getElementById('failed');
if(failed)failed.addEventListener('change',()=>{
 document.querySelectorAll('#checks tbody tr').forEach(row=>row.hidden=failed.checked&&!row.classList.contains('issue'));
});
"""


def render(data):
    """Do not infer units, alter acceptance criteria, evaluate models or resample traces."""
    d = _validate(data)
    title, model, conditions = [escape(d[k]) for k in ('title', 'model', 'conditions')]
    count = len(d['checks'])
    passed = sum(c['pass'] for c in d['checks'])
    summary = f'{passed} / {count} 项通过' if count else '未提供判据'
    badge = 'pill warn' if passed != count else 'pill'
    table = []
    for c in d['checks']:
        result = '通过' if c['pass'] else '未通过'
        cls = '' if c['pass'] else 'issue'
        cells = ''.join('<td>'+escape(c[k])+'</td>' for k in ('metric', 'value', 'limit'))
        table.append(f'<tr class="{cls}">{cells}<td>{result}</td></tr>')
    checks = ('<label><input type="checkbox" id="failed"> 只看未通过项</label>' if count > passed else '')
    body = ('<table><thead><tr><th>检查项</th><th>结果</th><th>判据</th><th>结论</th></tr></thead>'
            '<tbody>'+''.join(table)+'</tbody></table>') if count else '<p>未提供检查结果</p>'
    payload = json.dumps(d['plots'], ensure_ascii=True, separators=(',', ':'), allow_nan=False)
    payload = payload.replace('<', r'\u003c').replace('>', r'\u003e').replace('&', r'\u0026')
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title} · 仿真波形</title><style>{_STYLE}</style></head>
<body><main><header><div><div class="brand"><svg viewBox="0 0 36 17" aria-hidden="true"><path d="M0 9 H6 L10 2 L16 15 L22 4 L26 9 H36" stroke="#2367bc" fill="none" stroke-width="2"/></svg>电路仿真　/　波形复核</div>
<h1>{title}</h1></div><a href="#checks" class="{badge}">{summary}</a></header>
<div class="meta"><p><b>模型</b><span>{model}</span></p><p><b>工况</b><span>{conditions}</span></p></div>
<div class="band"><span>点击图例切换曲线，移动光标读最近采样点 (x, y)。横向拖动缩放，双击或按 Esc 恢复。</span>
<div class="tools"><button type="button" id="restore">全部复位</button></div></div>
<noscript>请启用本地 JavaScript 查看波形。下方保留原始检查记录。</noscript>
<section id="plots" aria-label="仿真曲线"></section>
<section id="checks"><div class="cap"><h2>判据与结果</h2>{checks}</div><div class="tablebox">{body}</div></section>
<footer>各曲线独立取最近的实际采样点，刻度按轴上标注的单位显示。仿真结果仍需结合模型适用条件和样机测试复核。</footer>
</main><script id="plot-data" type="application/json">{payload}</script><script>{_SCRIPT}</script></body></html>"""


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate JSON keys')
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.out.suffix.lower() != '.html' or args.out.exists():
            raise ValueError('Choose a new .html output file')
        data = json.loads(args.input.read_text('utf-8-sig'), object_pairs_hook=_unique)
        html = render(data)
        with args.out.open('x', encoding='utf-8') as stream:
            stream.write(html)
        print('Waveform viewer:', args.out)
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        print('Stopped:', exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

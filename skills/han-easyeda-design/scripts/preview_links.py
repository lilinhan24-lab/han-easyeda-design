"""Local side-by-side comparison of functional path predictions. Never call EDA."""
import argparse
from html import escape
from pathlib import Path
import sys

import auto_place
import functional_links
import plan_board as planner
from check_schematic import read_json, require


def snapshot(placed, cfg, expected):
    # Reproduce only the two displayed poses. Coordinates never enter a drawing plan.
    layout=auto_place.project(placed,cfg,placed['pcb']['placements'])
    solution,_=planner._solve(placed,layout,cfg)
    rows=functional_links.measure(placed,layout,solution['routes'],hints=cfg['pad_layers'],with_paths=True)
    require([{k:v for k,v in r.items() if k!='path'} for r in rows]==expected,
            'Prediction changed while recreating the view')
    pads={p['ref']+'.'+str(p['number']):p for p in layout['pads']}
    return dict(rows=rows,pads=pads,outline=placed['pcb']['outline'],layers=cfg['pad_layers'],**solution)


def points(xys):
    return ' '.join(f'{x:.4f},{-y:.4f}' for x,y in xys)


def viewport(boards,index):
    # One scale and one origin for both versions, including moved end pads.
    coords=[p for board in boards for p in board['rows'][index]['path']]
    xs,ys=zip(*coords)
    cx,cy=(min(xs)+max(xs))/2,(min(ys)+max(ys))/2
    w=max(320,(max(xs)-min(xs))+160,1.5*((max(ys)-min(ys))+115))
    return (cx-w/2,-cy-w/3,w,w/1.5)


def diagram(board,index,view):
    row=board['rows'][index]
    layer=row['layer']
    unit=view[2]/520
    data=[f'<svg viewBox="{" ".join(map(str,view))}" role="img" aria-label="{escape(row["role"])}">',
          f'<polygon points="{points(board["outline"])}" fill="#152d36"/>']
    for route in board['routes']:
        if route['layer']==layer:
            data.append(f'<polyline points="{points(route["points"])}" stroke="#35515b" stroke-width="{route["width"]:g}"/>')
    for via in board['vias']:
        data.append(f'<circle cx="{via["x"]:g}" cy="{-via["y"]:g}" r="{via["diameter"]/2:g}" fill="#58737c"/>')
        data.append(f'<circle cx="{via["x"]:g}" cy="{-via["y"]:g}" r="{via["hole"]/2:g}" fill="#0c1d23"/>')
    for key,p in board['pads'].items():
        if board['layers'].get(key,board['layers'].get(p['ref'])) not in (layer,12):
            continue
        if not p.get('width') or not p.get('height'):
            continue
        color='#ae7c35' if key in row['pins'] else '#57727a'
        data.append(f'<rect x="{p["x"]-p["width"]/2:g}" y="{-p["y"]-p["height"]/2:g}" '
                    f'width="{p["width"]:g}" height="{p["height"]:g}" fill="{color}"/>')
    centers=[(board['pads'][p]['x'],board['pads'][p]['y']) for p in row['pins']]
    data.append(f'<polyline points="{points(centers)}" stroke="#f8ebce" stroke-width="{1.6*unit}" '
                f'stroke-dasharray="{6*unit} {5*unit}"/>')
    data.append(f'<polyline points="{points(row["path"])}" stroke="#49f5c1" stroke-width="{4*unit}"/>')
    for n,(x,y) in enumerate(centers,1):
        data.append(f'<circle cx="{x:g}" cy="{-y:g}" r="{11*unit}" fill="#ffe5a7"/>')
        data.append(f'<text x="{x:g}" y="{-y+4.4*unit:g}" text-anchor="middle" '
                    f'font-size="{13*unit}" font-weight="bold" fill="#142833">{n}</text>')
    return ''.join(data)+'</svg>'


STYLE="""
*{box-sizing:border-box}body{margin:0;background:#f4f6f5;color:#143238;font:15px/1.55 "Segoe UI","Microsoft YaHei",sans-serif}
main{max-width:1140px;margin:auto;padding:30px 24px}header,b,.stats,nav{display:flex;align-items:center;justify-content:space-between;gap:10px}
h1{font-size:26px;letter-spacing:.5px;margin:0}header span{color:#8e5314;background:#fff0d2;padding:4px 12px;border-radius:5px;font-size:14px}
nav{margin:20px 0;justify-content:flex-start;flex-wrap:wrap;gap:7px}label{padding:6px 12px;background:#fff;border:1px solid #ccd9d7;cursor:pointer;border-radius:6px}
input{position:absolute;opacity:0;width:1px;height:1px}.panel{display:none}.pair{display:grid;gap:16px;grid-template-columns:repeat(2,minmax(0,1fr))}
.stats{flex-wrap:wrap;padding-bottom:14px}.stats strong{font-size:18px}article{background:white;border:1px solid #dce5e3;border-radius:10px;overflow:hidden}
b{padding:11px 16px;font-size:16px}b em{font:600 21px "Segoe UI",sans-serif;color:#08634e}svg{background:#0c1d23;display:block;width:100%}
polyline{stroke-linejoin:round;stroke-linecap:round;fill:none}article p{margin:0;padding:10px 16px}small,footer{color:#52686b;font-size:14px}
footer{border-top:1px solid #d9e2df;margin-top:18px;padding-top:14px}footer p{margin:5px 0}code{color:#125c52}small{display:block;margin-top:10px}
@media(max-width:710px){main{padding:18px 14px}.pair{grid-template-columns:1fr}h1{font-size:21px}label{padding:5px 8px;font-size:14px}}
"""


def render(boards,report):
    before,after=boards
    ids=[i for i,r in enumerate(before['rows']) if 'trace_mil' in r]
    require(ids,'No explicit traces to compare')
    def change(i):
        return (after['rows'][i]['trace_mil']-before['rows'][i]['trace_mil'])*.0254
    active=max(ids,key=lambda i:abs(change(i)))
    styles,inputs,labels,panels=[],[],[],[]
    for i in ids:
        row=before['rows'][i]
        inputs.append(f'<input type="radio" name="pin" id="p{i}"'+(' checked' if i==active else '')+'>')
        labels.append(f'<label for="p{i}">{escape(row["role"])}</label>')
        styles.append(f'#p{i}:checked~nav [for=p{i}]{{background:#145449;color:white;border-color:#145449}}'
                      f'#p{i}:focus-visible~nav [for=p{i}]{{outline:3px solid #d68d22}}#p{i}:checked~#v{i}{{display:block}}')
        view=viewport(boards,i)
        a,b=map(escape,row['pins'])
        delta=change(i)
        trend='路径长度相同' if abs(delta)<.005 else f'路径{"缩短" if delta<0 else "增加"} {abs(delta):.2f} mm'
        side='顶层' if row['layer']==1 else '底层'
        panels.append(f'<section class="panel" id="v{i}"><div class="stats"><strong>{escape(row["net"])} · {side}</strong>'
                      f'<span>① {a}　→　② {b}</span><strong>{trend}</strong></div><div class="pair">')
        for title,board in zip(('原布局试布','选中布局试布'),boards):
            r=board['rows'][i]
            panels.append(f'<article><b>{title}<em>{r["trace_mil"]*.0254:.2f} mm</em></b>'
                          +diagram(board,i,view)+f'<p>焊盘中心距离　{r["center_mil"]*.0254:.2f} mm</p></article>')
        panels.append('</div><small>两图同尺度。绿色为指定引脚间的走线中心线，虚线为焊盘中心连线。两者重合时虚线被覆盖。</small></section>')
    moved='、'.join(escape(k) for k in sorted(report['moved_refs']))
    caution=f'请复核 {moved} 的机械位置和丝印。' if moved else '选中布局与原布局相同。'
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>关键路径试布对比</title><style>'+STYLE+''.join(styles)+'</style><main>'
            '<header><h1>关键路径试布对比</h1><span>离线预测</span></header>'+''.join(inputs)
            +'<nav>'+''.join(labels)+'</nav>'+''.join(panels)
            +'<footer><p>选中方案　<code>'+escape(report['selected'])+'</code>　'+caution+'</p>'
            '<p>图中仅显示指定外层的局部走线、焊盘包络和过孔。未显示实铺铜及回流，需在嘉立创 EDA 读回布局后重新布线和检查。</p></footer></main></html>')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('intent',type=Path)
    parser.add_argument('config',type=Path)
    parser.add_argument('--goals',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    try:
        require(args.out.suffix.lower()=='.html' and not args.out.exists(),'Use a new .html path')
        intent,cfg=read_json(args.intent)[0],read_json(args.config)[0]
        if args.goals:
            require('goals' not in intent,'Supply goals only once')
            intent['goals']=read_json(args.goals)[0]
        require('search' in intent.get('goals',{}),'Comparison needs goals.search')
        selected,report=planner.select_trial(intent,cfg)
        first=report['candidates'][0]
        require('links' in first,'Cannot compare a rejected baseline: '+first.get('rejected',''))
        boards=[snapshot(planner.placement(intent,cfg),cfg,first['links']),snapshot(selected,cfg,report['links'])]
        html=render(boards,report)
        with args.out.open('x',encoding='utf-8') as stream:
            stream.write(html)
        print('Prediction only:',args.out)
    except (OSError,KeyError,TypeError,ValueError,IndexError,AttributeError,OverflowError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())

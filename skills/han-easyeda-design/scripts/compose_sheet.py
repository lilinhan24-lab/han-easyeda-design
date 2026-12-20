"""Compile a functional architecture or reflow reviewed connections. No project writes."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

from architecture import solve
from check_schematic import read_json, require, text, validate_rules
from check_sch_grid import grid_spec,on_grid
from design_plan import validate
from draft_circuit import attach
from library_match import project, preflight
from preview_sheet import render
from query_library import read_records, connect
from run_design import dump,hash_file
from sheet_layout import arrange


def _refs(groups):
    return [r for g in groups for r in g['refs']]


def infer_group(block,returns):
    """Only infer an unambiguous drawing, never infer an electrical connection."""
    refs=block['refs']
    result=dict(refs=refs,title=block['id'].replace('_',' ').upper())
    paths={r:[] for r in refs}
    for net,pins in block['nets'].items():
        for pin in pins:
            paths[pin.partition('.')[0]].append(net)
    if len(refs)==1 and (len(paths[refs[0]])!=2 or block.get('no_connect')):
        return dict(result,kind='io')
    grounds=returns.intersection(block['nets'])
    if len(grounds)==1 and all(len(pair)==2 and len(set(pair))==2 for pair in paths.values()):
        bottom=next(iter(grounds))
        if len(block['nets'])==2:
            return dict(result,kind='bank',top=next(n for n in block['nets'] if n!=bottom))
        # Walk from return. A fork, loop or disconnected path needs explicit grouping.
        cursor=bottom
        used={bottom}
        order=[]
        while paths:
            options=[r for r,pair in paths.items() if cursor in pair]
            if len(options)!=1:
                break
            r=options[0]
            cursor=next(n for n in paths.pop(r) if n!=cursor)
            if cursor in used:
                break
            used.add(cursor)
            order.append(r)
        if len(order)==len(refs):
            return dict(result,kind='chain',refs=order[::-1],top=cursor)
    if len(refs)==1:
        return dict(result,kind='io')
    raise ValueError(f"{block['id']}: ambiguous topology. Supply layout groups for {refs}")


def specification(catalog,sheet,chosen=None):
    """Read only component identities from a catalog when a new architecture is given."""
    fields={'view','step','gap','direct','title','subtitle','groups','scope'}
    require(isinstance(sheet,dict) and not set(sheet)-fields and 'view' in sheet,'invalid sheet settings')
    require(text(sheet.get('scope')),'supply the scope of this schematic')
    layout=deepcopy(sheet)
    scope=layout.pop('scope')
    if chosen is not None:
        rules=deepcopy(chosen['rules'])
        refs=_refs(chosen['blocks'])
        groups=layout.pop('groups',None)
        if groups is None:
            groups=[]
            returns={port['return_net'] for b in chosen['blocks']
                     for role in ('sources','loads') for port in b.get(role,{}).values() if 'return_net' in port}
            for block in chosen['blocks']:
                cells=deepcopy(block['layout']) if 'layout' in block else [infer_group(block,returns)]
                require(sorted(_refs(cells))==sorted(block['refs']),
                        f"{block['id']}: provide layout for exactly these refs {block['refs']}")
                for cell in cells:
                    cell.setdefault('order',len(groups)+1)
                    groups.append(cell)
    else:
        rules=deepcopy(catalog['rules'])
        refs=[p['ref'] for p in catalog['parts']]
        groups=layout.pop('groups')
    require(len(set(refs))==len(refs) and sorted(_refs(groups))==sorted(refs),
            'missing, repeated or unselected parts in layout')
    validate_rules(rules)
    parts={}
    for p in catalog['parts']:
        if p['ref'] in refs:
            require(p['ref'] not in parts,'duplicate catalog ref '+p['ref'])
            part={k:p[k] for k in ('ref','code','mpn','footprint','device','subPart') if k in p}
            props=rules.get('parts',{}).get(p['ref'],{})
            for field,k in [('Supplier Part','code'),('Manufacturer Part','mpn'),('FootprintName','footprint')]:
                if field in props:
                    allowed=props[field] if isinstance(props[field],list) else [props[field]]
                    require(part[k] in allowed,f"{part['ref']}: {k} differs from selected architecture")
            parts[part['ref']]=part
    require(set(parts)==set(refs),'missing catalog identities: '+str(sorted(set(refs)-set(parts))))
    base=dict(scope=scope,rules=rules,parts=list(parts.values()))
    if chosen is None and 'sizing' in catalog:
        base['sizing']=deepcopy(catalog['sizing'])
    return base,groups,layout


def preserved(before,after,removed):
    """Compare all retained named terminals and deliberate NC marks independently."""
    old={p['ref'] for p in before['parts']}
    new={p['ref'] for p in after['parts']}
    require(old-new==set(removed) and len(removed)==len(set(removed)),
            f'explicitly verify removed refs: {sorted(old-new)}')
    def pins(rules):
        validate_rules(rules)
        require(not any(g.get('allow') for g in rules['groups'].values()),
                'use complete required-pin rules for preservation')
        result={key:name for name,g in rules['groups'].items() for key in g['required']}
        result.update({key:None for key in rules.get('no_connect',[])})
        return {k:v for k,v in result.items() if k.split('.')[0] in old & new}
    a,b=pins(before['rules']),pins(after['rules'])
    changes=[(ep,a.get(ep,'absent'),b.get(ep,'absent')) for ep in sorted(a.keys()|b.keys())
             if ep not in a or ep not in b or a[ep]!=b[ep]]
    require(not changes,f'protected terminal changes: {changes[:8]}')
    return dict(checked=len(a),removed=sorted(removed))


def screen(catalog,sheet,previous,removed):
    def check(candidate):
        try:
            base,_,_=specification(catalog,sheet,candidate)
            if previous is not None:
                preserved(previous,base,removed)
        except (KeyError,ValueError,TypeError) as exc:
            return [str(exc)]
        return []
    return check


def scope_report(chosen,sizing):
    chosen=chosen or {}
    review={k:deepcopy(chosen.get(k,[])) for k in ('connectivity_only','pending','signals')}
    review['rails']=[dict(net=n,capacity_ma=next(iter(r['sources'].values()))['ma'],
                          **{k:r[k] for k in ('load_ma','reserve_ma','remaining_ma')})
                     for n,r in chosen.get('rails',{}).items()]
    for item in sizing:
        review['pending'].extend(f"{item['kind']}: {p}" for p in item.get('pending',[]))
    if not chosen:
        review['pending'].append('No new system-level rail or logic review in this layout pass.')
    return review


def _bind(parts,records):
    """Reindex by exact library identity, including repeated uses with different refs."""
    result={}
    subset=[]
    for p in parts:
        hits=[r for r in records if not r.get('error') and
              all(p[k]==r['id'][k] for k in ('code','mpn','footprint')) and
              ('device' not in p or p['device']==r['id']['device']) and p.get('subPart')==r.get('subPart')]
        ref=p['ref']
        require(len(hits)==1,f'{ref}: expected one unique symbol and footprint in library records, found {len(hits)}')
        row=hits[0]
        result[ref]=row['s']
        if not any(r['id']==row['id'] and r.get('subPart')==row.get('subPart') for r in subset):
            subset.append(dict(row,ref=ref))
    return result,subset


def compile_sheet(base,groups,settings,records,circuits=None,chosen=None):
    parts={p['ref']:p for p in base['parts']}
    symbols,rows=_bind(base['parts'],records)
    nets={ep:n for n,g in base['rules']['groups'].items() for ep in g['required']}
    drawing,placement=arrange(groups,parts,symbols,nets,**settings)
    plan={**base,**drawing}
    if circuits is not None:
        plan=attach(plan,circuits)
    sizing=validate(plan,schematic_only=True)
    plan['review']=scope_report(chosen,sizing)
    # Order deduplicated records by final placement; a repeated component can appear first.
    _,rows=_bind(plan['parts'],rows)
    result=project(plan,rows)
    result.pop('footprints')
    geometry=result['geometry']
    grid=grid_spec(plan['sch_grid']['step'],(0,0))
    require(all(on_grid(p,grid) for p in geometry['pins'].values()),'a projected pin is off grid')
    require(not result['review']['findings'] and not result['review']['summary']['unresolved_segments'],
            f"review generated wires: {result['review']['findings'][:3]}")
    placement.update(sizing=sizing,sheet=result['review']['summary'])
    return plan,dict(operation='inspect',records=rows,**result),placement


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--parts',required=True,type=Path,help='part catalog or prior plan')
    ap.add_argument('--sheet',required=True,type=Path,help='page limits and optional group layout')
    ap.add_argument('--architecture',type=Path,help='solve block combinations instead of reading prior plan rules')
    ap.add_argument('--preserve',type=Path,help='independent prior plan with fixed net names and pin assignments')
    ap.add_argument('--allow-remove',action='append',default=[],help='explicit removed ref for --preserve, repeatable')
    ap.add_argument('--circuits',type=Path,help='assert calculated values and anchor pins on the composed plan')
    source=ap.add_mutually_exclusive_group(required=True)
    source.add_argument('--session',help='explicitly chosen session for read-only library lookup')
    source.add_argument('--records',type=Path,help='reuse exact geometry from a library inspection offline')
    ap.add_argument('--cli')
    ap.add_argument('--out',type=Path,required=True,help='new output directory')
    args=ap.parse_args()
    try:
        require(not args.out.exists(),'choose a new output directory')
        catalog,part_hash=read_json(args.parts)
        sheet,sheet_hash=read_json(args.sheet)
        info=dict(parts_sha256=part_hash,sheet_sha256=sheet_hash)
        chosen=analysis=circuits=previous=None
        require(not args.allow_remove or args.preserve,'use --allow-remove with --preserve')
        if args.preserve:
            previous,info['preserve_sha256']=read_json(args.preserve)
        if args.architecture:
            spec,info['architecture_sha256']=read_json(args.architecture)
            analysis=solve(spec,check=screen(catalog,sheet,previous,args.allow_remove))
            chosen=analysis['selected']
            if chosen is None:
                args.out.mkdir(parents=True)
                dump(args.out/'architecture.json',dict(input_sha256=info['architecture_sha256'],**analysis))
                print('No feasible architecture. See architecture.json',file=sys.stderr)
                return 1
        base,groups,settings=specification(catalog,sheet,chosen)
        if previous is not None:
            info['preserved']=preserved(previous,base,args.allow_remove)
        if args.circuits:
            circuits,info['circuits_sha256']=read_json(args.circuits)
        if args.records:
            record,info['records_sha256']=read_json(args.records)
            require(record['operation']=='inspect','expected a library geometry receipt')
            info.update(origin='offline reprojection',recorded_utc=record['info'].get('queried_utc') or
                        record['info'].get('recorded_utc'),client=record['info'].get('client'))
            records=record['records']
        else:
            info['origin']='live library'
            records=read_records(base,connect(args.cli,args.session,info))
            failures=[(r['ref'],r['error']) for r in records if r.get('error')]
            require(not failures,f'library inspection failed: {failures}')
        plan,receipt,report=compile_sheet(base,groups,settings,records,circuits,chosen)
        html=render(plan,receipt['geometry'])
        args.out.mkdir(parents=True)
        if analysis:
            dump(args.out/'architecture.json',dict(input_sha256=info['architecture_sha256'],**analysis))
        dump(args.out/'plan.json',plan)
        info['input_sha256']=hash_file(args.out/'plan.json')
        receipt['info']=info
        preflight(plan,receipt,info['input_sha256'])
        dump(args.out/'library.json',receipt)
        dump(args.out/'layout.json',dict(inputs=info,**report))
        with (args.out/'preview.html').open('x',encoding='utf-8') as stream:
            stream.write(html)
        print(json.dumps(dict(parts=len(plan['parts']),pins=len(receipt['geometry']['pins']),
                         rows=len(report['rows']),sheet=report['sheet']),ensure_ascii=False))
        print('Schematic candidate only:',args.out)
        return 0
    except (OSError,ValueError,KeyError,TypeError,IndexError,AttributeError,ArithmeticError,subprocess.SubprocessError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())

"""Read system-library candidates or exact part geometry via an existing Pro CLI session."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys

from check_schematic import read_json,require,text
from library_match import requirements, filter_groups, identity, project, orientations, selected_requirements
from sheet_review import blocked
from run_design import invoke_cli,JS,dump


def query(exe,sid,action,arguments):
    require(action in ('libInspect','libFind'),'unknown library operation')
    script='\n'.join((JS/(name+'.js')).read_text(encoding='utf8') for name in ('project','library'))
    source=script+'\nreturn await '+action+'(eda,'+json.dumps(arguments,allow_nan=False)+');'
    return invoke_cli(exe,'invoke','--session',sid,'--timeout','140000','--code-file','-',source=source)


def read_records(plan,fetch):
    # Share repeated component lookups, including the selected device/subpart.
    unique={}
    for p in plan['parts']:
        require(all(text(p.get(k)) for k in ('ref','code','mpn','footprint')),'incomplete planned identity')
        unique.setdefault(identity(p),{k:p[k] for k in ('ref','code','mpn','footprint','device','subPart') if k in p})
    requested=list(unique.values())
    rows=fetch('libInspect',requested)
    require(isinstance(rows,list) and len(rows)==len(requested),'incomplete library response')
    for p,row in zip(requested,rows):
        require(p['ref']==row.get('ref'),'misaligned library records')
        if p.get('subPart'):
            row['subPart']=p['subPart']
    return rows


def inspect_library(plan,fetch):
    rows=read_records(plan,fetch)
    report=project(plan,rows)
    report.pop('footprints')
    return dict(operation='inspect',records=rows,**report)


def search_library(indexed,fetch,limit,offset):
    words=list(dict.fromkeys(q['wd'] for q in indexed.values()))
    require(0<limit<=100 and offset>=0,'use a page size between 1 and 100 and nonnegative offset')
    groups=[]
    for i in range(0,len(words),100):
        queries=[dict(wd=w,limit=limit,offset=offset) for w in words[i:i+100]]
        groups.extend(fetch('libFind',queries))
    hits=filter_groups(indexed,groups)
    return dict(operation='search',scope='LCSC system library, requested page only',
                offset=offset,limit=limit,results=hits,missing=[k for k,v in hits.items() if not v['matches']])


def connect(cli,session,info):
    """Read-only library endpoint on the explicitly selected running client."""
    exe=cli or shutil.which('lceda-pro.exe') or shutil.which('easyeda-pro.exe')
    require(exe,'missing Pro CLI')
    sessions=invoke_cli(exe,'session','list')
    require(any(s['sessionId']==session and s['status']=='alive' for s in sessions),
            'use the ID of an active editor session')
    info['mode']=invoke_cli(exe,'mode','query')['mode']
    info['client']=subprocess.run([exe,'--help'],capture_output=True,timeout=20,check=True).stdout.decode('utf8').strip().splitlines()[0]
    info['queried_utc']=datetime.now(timezone.utc).isoformat()
    return lambda action,items:query(exe,session,action,items)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--plan',type=Path,help='exact parts, placed schematic and required networks')
    mode.add_argument('--find',type=Path,help='array of requests for fuzzy discovery with strict local filters')
    parser.add_argument('--circuits',type=Path,help='derive exact nominal values/codes for --find from selected combinations')
    parser.add_argument('--selection',type=Path,help='require --plan parts to match a prior --find receipt and recheck limits')
    parser.add_argument('--session',required=True,help='existing editor session for read-only lookup')
    parser.add_argument('--angles',action='append',default=[],help='compare four turns of a named symbol, no moves')
    parser.add_argument('--cli')
    parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--offset',type=int,default=0)
    parser.add_argument('--out',type=Path,required=True,help='new JSON receipt')
    args=parser.parse_args()
    try:
        require(not args.out.exists(),'choose a new receipt path')
        require(not args.circuits or args.find,'use --circuits only with --find')
        require(not args.angles or args.plan,'use --angles with --plan')
        require(not args.selection or args.plan,'use --selection only with --plan')
        data,digest=read_json(args.find or args.plan)
        info={'input_sha256':digest}
        if args.find:
            selected=[]
            if args.circuits:
                from draft_circuit import propose
                briefs,info['circuits_sha256']=read_json(args.circuits)
                selected=propose(briefs)
            indexed=requirements(data,selected)
        fetch=connect(args.cli,args.session,info)
        if args.find:
            report=search_library(indexed,fetch,args.limit,args.offset)
            print(json.dumps({ref:{'examined':r['examined'],'qualified':len(r['matches']),
                        'codes':[h['part']['code'] for h in r['matches']]} for ref,r in report['results'].items()}))
        else:
            report=inspect_library(data,fetch)
            if args.selection:
                selection,info['selection_sha256']=read_json(args.selection)
                report['selected']=selected_requirements(data,report,selection)
                if 'circuits_sha256' in selection['info']:
                    info['circuits_sha256']=selection['info']['circuits_sha256']
            if args.angles:
                report['angles']={ref:orientations(data,report['records'],ref) for ref in args.angles}
                print(json.dumps(report['angles']))
            print(json.dumps(dict(parts=len(report['parts']),pins=len(report['geometry']['pins']),
                                  unverified=report['attributes_check']['unverified'],sheet=report['review']['summary'])))
        dump(args.out,dict(info=info,**report))
        print('Read-only library receipt:',args.out)
        summary=report.get('review',{}).get('summary',{})
        return int(bool(report.get('missing') or report.get('attributes_check',{}).get('unverified')
                        or (summary and blocked(summary))))
    except (ValueError,TypeError,AttributeError,IndexError,KeyError,ArithmeticError,OSError,subprocess.SubprocessError) as err:
        print('Stopped:',err,file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())

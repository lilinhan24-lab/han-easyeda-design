"""Turn an electrical brief and verified pin names into a proposed circuit fragment."""
import argparse
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path
import sys

if __package__:
    from .check_schematic import read_json,require,text,identifier,validate_rules
    from .component_sizing import evaluate
    from .sizing_plan import check,topology
else:
    from check_schematic import read_json,require,text,identifier,validate_rules
    from component_sizing import evaluate
    from sizing_plan import check,topology


KEYS=('values_ohm','values_pf','supplier_parts')


def choice(row):
    return {k:row[k] for k in KEYS if k in row}


def _select(report,quotes):
    rows=report['candidates']
    good=report['passing_indices']
    require(good,'no feasible design: '+' | '.join(
        f"{choice(row)} {', '.join(row['reasons'])}" for row in rows))
    if quotes is None:
        return good[0],dict(method='first feasible in input order')
    require(isinstance(quotes,list) and quotes,'quotes must be a nonempty list')
    costs={}
    for q in quotes:
        require(isinstance(q,dict) and type(q.get('cost')) in (int,float) and isfinite(q['cost'])
                and q['cost']>=0,'expected nonnegative cost for a complete selection')
        target={k:v for k,v in q.items() if k!='cost'}
        require(all(isinstance(m,dict) and all(type(x) in (int,float,str) for x in m.values())
                    for m in target.values()),'invalid quoted values')
        found=[i for i,row in enumerate(rows) if choice(row)==target]
        require(len(found)==1 and found[0] not in costs,'duplicate, unmatched or ambiguous quote')
        costs[found[0]]=q['cost']
    feasible=[i for i in good if i in costs]
    require(feasible,'no feasible quoted candidate')
    best=min(feasible,key=costs.get)
    return best,dict(method='lowest supplied cost among feasible quoted combinations',
                     cost=costs[best],unquoted_feasible=[i for i in good if i not in costs])


def _literal(v,unit):
    # Keep the full JSON decimal value without using ambiguous EIA codes.
    from decimal import Decimal
    return format(Decimal(str(v)),'f')+unit


def draft(brief):
    require(isinstance(brief,dict) and set(brief) in
            ({'source','spec','ports','pins'},{'source','spec','ports','pins','quotes'}),
            'expected source, spec, ports, pins and optional quotes')
    s,source,pins=brief['spec'],brief['source'],brief['pins']
    require(text(source),'identify sources, assumptions and price basis')
    report=evaluate(s)
    edges,extras=topology(s)
    require(isinstance(pins,dict) and pins.keys()==edges.keys(),'supply ordered terminal numbers for all parts')
    need={p for edge in edges.values() for p in edge}|(set(extras)-{'cathode','anode'})
    require(isinstance(brief['ports'],dict) and brief['ports'].keys()==need,
            f'draft ports: expected {sorted(need)}')
    ports,groups,nets,pin_nets={},{},{},{}
    for role,anchor in brief['ports'].items():
        input_port=s['kind']=='opamp_noninv' and role=='input'
        require(isinstance(anchor,list) and len(anchor)==(3 if input_port else 2) and all(text(x) for x in anchor),
                f'{role}: expected [external pin,net'+(',signal source pin' if input_port else '')+']')
        ep,net=anchor[:2]
        require(ep.partition('.')[0] not in edges,f'{ep}: anchor must belong to an external part')
        ports[role],nets[role]=ep,net
        groups.setdefault(net,{'required':[]})['required'].append(ep)
        if input_port:
            require(anchor[2].partition('.')[0] not in edges,'invalid signal source pin')
            groups[net]['required'].append(anchor[2])
    for ref,pair in edges.items():
        numbers=pins[ref]
        require(isinstance(numbers,list) and len(numbers)==2 and all(identifier(n) for n in numbers)
                and numbers[0]!=numbers[1],f'{ref}: need two distinct terminal strings')
        for i,(n,role) in enumerate(zip(numbers,pair)):
            ep=ref+'.'+n
            pin_nets[ep]=nets[role]
            groups[nets[role]]['required'].append(ep)
            if s['kind']=='tvs':
                ports[('cathode','anode')[i]]=ep
    require('quotes' not in brief or brief['quotes'] is not None,'missing quotes list')
    index,method=_select(report,brief.get('quotes'))
    selected=report['candidates'][index]
    parts={r:{} for r in edges}
    for key,unit in (('values_ohm','Ω'),('values_pf','pF')):
        for ref,value in selected.get(key,{}).items():
            parts[ref]['Value']=_literal(value,unit)
    for ref,code in selected.get('supplier_parts',{}).items():
        parts[ref]['Supplier Part']=code
    entry=dict(source=source,spec=s,ports=ports,pin_nets=pin_nets)
    rules=dict(scope='proposed '+s['kind']+' fragment',source=source,groups=groups,parts=parts)
    validate_rules(rules)
    checked=check(dict(rules=rules,sizing=[entry]))[0]
    return dict(status='proposal',selected_index=index,selection=method,rules=rules,sizing=[entry],
                checked=checked,comparison=report)


def propose(briefs):
    require(isinstance(briefs,list) and briefs,'expected a nonempty array of circuit briefs')
    proposals=[]
    nets,parts={},{}
    for index,brief in enumerate(briefs):
        try:
            proposal=draft(brief)
            rules=proposal['rules']
            for net,g in rules['groups'].items():
                for ep in g['required']:
                    require(nets.setdefault(ep,net)==net,f'{ep}: conflicting expected nets')
            for ref,item in rules['parts'].items():
                terminals={k:v for k,v in proposal['checked']['pin_nets'].items() if k.startswith(ref+'.')}
                require(parts.setdefault(ref,(item,terminals))==(item,terminals),
                        f'{ref}: conflicting choices or pins across circuits')
            proposals.append(proposal)
        except (KeyError,ValueError,AttributeError,TypeError,ArithmeticError,IndexError) as exc:
            raise ValueError(f'circuits[{index}]: {exc}') from exc
    return proposals


def attach(plan,briefs):
    """Only add checks. Do not change components, library identity, wires or net expectations."""
    updated=deepcopy(plan)
    for proposal in propose(briefs):
        entry=proposal['sizing'][0]
        bound=check(dict(rules=plan['rules'],sizing=[entry]))[0]
        require(choice(bound)==choice(proposal['checked']),
                f"review selection: proposed {choice(proposal['checked'])}, planned {choice(bound)}")
        desired={pin:net for net,g in proposal['rules']['groups'].items() for pin in g['required']}
        for pin,net in desired.items():
            require(pin in plan['rules']['groups'].get(net,{}).get('required',[]),
                    f'{pin}: expected required net {net}')
        require(entry not in updated.setdefault('sizing',[]),'duplicated circuit specification')
        updated['sizing'].append(entry)
    return updated


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('briefs',type=Path,help='JSON array of reviewed circuit briefs')
    parser.add_argument('--out',type=Path,help='new proposal file, otherwise stdout')
    args=parser.parse_args()
    try:
        items,digest=read_json(args.briefs)
        proposals=propose(items)
        result=json.dumps(dict(input_sha256=digest,fragments=proposals),ensure_ascii=False,allow_nan=False,indent=2)
        if args.out:
            with args.out.open('x',encoding='utf-8') as stream:
                stream.write(result+'\n')
        else:
            print(result)
    except (ValueError,KeyError,TypeError,AttributeError,IndexError,ArithmeticError,OSError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())

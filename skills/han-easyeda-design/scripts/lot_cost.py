"""Offline cost of buying a fitted BOM, optionally for each circuit alternative."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import json
from math import isfinite
import re

if __package__:
    from .check_schematic import identifier, read_json, require, text
    from .component_sizing import evaluate as electrical
    from .draft_circuit import choice
else:
    from check_schematic import identifier, read_json, require, text
    from component_sizing import evaluate as electrical
    from draft_circuit import choice


def _stamp(value):
    require(text(value), 'need a timestamp with timezone')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(stamp.utcoffset() is not None, 'need an explicit UTC offset')
    return stamp


def _positive(x):
    return type(x) is int and x > 0


def _codes(items):
    require(isinstance(items, dict) and all(identifier(ref) and text(code) and
            re.fullmatch(r'C[1-9][0-9]*',code) for ref,code in items.items()),
            'expected one LCSC code per fitted reference')
    return items


def _tiers(offer):
    data = offer['tiers']
    require(isinstance(data,list) and data, 'missing price tiers')
    tiers = []
    for pair in data:
        require(isinstance(pair,list) and len(pair)==2 and _positive(pair[0]) and
                (not tiers or pair[0]>tiers[-1][0]), 'expected increasing tier quantities')
        raw = pair[1]
        require(text(raw) and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?',raw) and Decimal(raw)>0,
                'supply positive decimal unit prices as strings')
        tiers.append((pair[0],Decimal(raw)))
    require(tiers[0][0]<=offer['moq'], 'price missing at minimum order')
    return tiers


def _line(offer, quantity, currency, now, values):
    required={'currency','source','checked_at','use_before','stock','moq','step','tiers'}
    require(isinstance(offer,dict) and required<=offer.keys()<=required|{'ohm','pf'},
            'missing or unknown quote fields')
    require(offer['currency']==currency,'mixed currencies')
    require(text(offer['source']), 'missing source')
    start,end = _stamp(offer['checked_at']),_stamp(offer['use_before'])
    require(start<end,'invalid quote window')
    require(start<=now,'future quote')
    require(now<end,'expired quote')
    stock,moq,step = (offer[k] for k in ('stock','moq','step'))
    require(type(stock) is int and stock>=0, 'unknown stock')
    require(_positive(moq) and _positive(step),'invalid moq or step')
    for field,expected in values:
        value=offer.get(field)
        require(type(value) in (int,float) and value==expected,
                f'need confirmed {field}={expected} for this candidate')
    require(not ('ohm' in offer and 'pf' in offer),'conflicting value units')
    tiers = _tiers(offer)
    # Here "step" is a multiple of zero, not an increment above MOQ.
    def rounded(n):
        return ((n+step-1)//step)*step
    def price(n):
        threshold,unit=next(t for t in reversed(tiers) if t[0]<=n)
        return n*unit,n,threshold,unit
    buy=rounded(max(quantity,moq))
    require(buy<=stock,f'insufficient stock: need {buy}, have {stock}')
    total,_,threshold,unit=price(buy)
    row=dict(order=buy,excess=buy-quantity,stock=stock,moq=moq,step=step,
             tier=threshold,unit_price=str(unit),subtotal=str(total))
    # A larger reel or price break can lower total expenditure. Report separately.
    cheaper=min([price(buy)]+[price(rounded(n)) for n,_ in tiers if buy<n and rounded(n)<=stock])
    if cheaper[0]<total:
        row['lower_cost_option']=dict(order=cheaper[1],subtotal=str(cheaper[0]))
    return row,total


def _basket(bom,lot,when,target):
    by_code=defaultdict(list)
    for ref,code in bom.items():
        by_code[code].append(ref)
    lines=[]
    total=Decimal(0)
    for code,refs in sorted(by_code.items()):
        qty=len(refs)*lot['boards']
        line=dict(code=code,refs=sorted(refs),needed=qty)
        offer=lot['offers'].get(code)
        if isinstance(offer,dict):
            line.update({k:offer.get(k) for k in ('source','checked_at','use_before')})
        values=[(unit,target[key][r]) for key,unit in [('values_ohm','ohm'),('values_pf','pf')]
                for r in refs if r in target.get(key,{})]
        try:
            require(offer is not None,'no quote')
            detail,amount=_line(offer,qty,lot['currency'],when,values)
            line.update(detail)
            total+=amount
        except ValueError as exc:
            line['issue']=str(exc)
        lines.append(line)
    result=dict(lines=lines)
    if any('issue' in row for row in lines):
        result['issue']='incomplete purchase terms'
        return result,None
    with localcontext() as ctx:
        ctx.prec=12
        result.update(total=str(total),per_board=str((total/lot['boards']).normalize()))
    return result,total


def _variants(lot,spec):
    fixed=_codes(lot['bom'])
    if spec is None:
        require(fixed and 'variants' not in lot,'provide fitted BOM or supply variants and spec')
        return [(None,{},fixed,[])],[]
    options=lot.get('variants')
    require(isinstance(options,list) and options,'spec requires variants')
    result=electrical(spec)
    rows=result['candidates']
    seen=set()
    variants=[]
    for option in options:
        require(isinstance(option,dict) and 'codes' in option, 'variant needs codes')
        codes=_codes(option['codes'])
        require(not fixed.keys() & codes.keys(),'fixed BOM overlaps alternative')
        target={k:v for k,v in option.items() if k!='codes'}
        require(all(isinstance(m,dict) and all(type(x) in (int,float,str) for x in m.values())
                    for m in target.values()),'invalid candidate selection')
        found=[i for i,row in enumerate(rows) if choice(row)==target]
        require(len(found)==1 and found[0] not in seen,'unknown, ambiguous or repeated candidate')
        index=found[0]
        seen.add(index)
        require(codes.keys()=={r for field in target.values() for r in field},
                'candidate must map every selected ref to one code')
        require(all(codes[r]==c for r,c in target.get('supplier_parts',{}).items()),
                'supplier code differs from selected component')
        variants.append((index,target,{**fixed,**codes},rows[index]['reasons']))
    return variants,result['passing_indices']


def evaluate(lot,spec=None,*,as_of=None):
    """Return cost rows and draft_circuit quotes. Explicit historical dates never emit quotes."""
    required={'boards','currency','bom','offers'}
    require(isinstance(lot,dict) and required<=lot.keys()<=required|{'variants'},
            'expected boards, currency, bom, offers and optional variants')
    require(_positive(lot['boards']),'boards must be a positive integer')
    require(text(lot['currency']) and re.fullmatch('[A-Z]{3}',lot['currency']),'need currency code')
    require(isinstance(lot['offers'],dict),'offers must map code to quote')
    when=datetime.now(timezone.utc) if as_of is None else _stamp(as_of)
    variants,passing=_variants(lot,spec)
    quotes,rows,complete=[],[],set()
    with localcontext() as ctx:
        # Decimal products and sums need the precision of both operands.
        ctx.prec=max(32,len(str(lot['boards'])) + len(str(len(lot['bom']))) + 16 +
                     max((len(str(v)) for v in lot['offers'].values()),default=0))
        for index,target,bom,reasons in variants:
            if reasons:
                rows.append(dict(candidate=index,issue='electrical rejection',reasons=reasons))
                continue
            row,total=_basket(bom,lot,when,target)
            row.update(candidate=index,selection=target)
            rows.append(row)
            if total is not None:
                complete.add(index)
                if spec is not None and as_of is None:
                    price=float(total)
                    require(isfinite(price) and Decimal(str(price))==total,
                            'total cannot be represented faithfully by draft_circuit')
                    quotes.append(dict(target,cost=price))
    missing=sorted(set(passing)-complete)
    status='blocked' if not complete else 'partial' if missing else 'estimated'
    return dict(status=status,mode='snapshot' if as_of is None else 'replay',as_of=when.isoformat(),
                boards=lot['boards'],currency=lot['currency'],rows=rows,quotes=quotes,
                unquoted_feasible=missing,scope='parts only, minimum purchasable quantity, no checkout')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('lot')
    parser.add_argument('--spec',help='one component_sizing electrical model')
    parser.add_argument('--as-of',help='offline replay timestamp with time zone, disables export of quotes')
    args=parser.parse_args()
    try:
        lot,digest=read_json(args.lot)
        spec,model=read_json(args.spec) if args.spec else (None,None)
        result=evaluate(lot,spec,as_of=args.as_of)
        print(json.dumps(dict(result,lot_sha256=digest,spec_sha256=model),allow_nan=False,ensure_ascii=False))
        return int(result['status']!='estimated')
    except (ArithmeticError,KeyError,ValueError,TypeError,OSError) as exc:
        print(json.dumps(dict(status='invalid',error=str(exc))))
        return 2


if __name__=='__main__':
    raise SystemExit(main())

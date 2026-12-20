"""Filter fuzzy library hits, cross-check exact identities and project symbol geometry."""
from collections import Counter
from fractions import Fraction
from math import isfinite
import re

if __package__:
    from .check_schematic import require,text,identifier
    from .sizing_plan import _ohms,_pf,check as check_sizing
    from . import sheet_review
else:
    from check_schematic import require,text,identifier
    from sizing_plan import _ohms,_pf,check as check_sizing
    import sheet_review


def _value(raw):
    for unit,f in [('ohm',_ohms),('pF',_pf)]:
        try:
            return unit,f('selection',raw)
        except ValueError:
            pass
    require(text(raw),'missing value')
    return 'literal',raw


def _quantity(value,units):
    if not text(value):
        return None
    m=re.fullmatch(r'([0-9]+(?:\.[0-9]+)?|[0-9]+/[1-9][0-9]*)\s*([a-zA-Z%]+)',value.removeprefix('±'))
    return Fraction(m[1])*units[m[2]] if m and m[2] in units else None


LIMITS={
    'max_tol_pct':(('Tolerance',),{'%':1}),
    'min_power_mw':(('Power(Watts)',),{'W':1000,'mW':1}),
    'min_voltage_v':(('Voltage Rating','Voltage Rated','Voltage-Supply(Max)'),{'V':1,'mV':Fraction(1,1000)}),
}


def _model_limits(spec,checked,ref,q,index=None):
    """Rated values must support the model. They cannot establish actual derating."""
    def floor(key,v):
        q[key]=max(q.get(key,v),v)
    def ceiling(v):
        q['max_tol_pct']=min(q.get('max_tol_pct',v),v)
    if ref in checked.get('values_ohm',{}):
        r=spec
        if spec['kind']=='loaded_divider':
            r=spec['top'] if ref==spec['top']['ref'] else spec['bottom']
        if 'tol_pct' in r:
            ceiling(r['tol_pct'])
        if 'max_power_mw' in r:
            floor('min_power_mw',r['max_power_mw'])
    if spec['kind']=='rc_lowpass' and ref==spec['cap_ref']:
        floor('min_voltage_v',spec['cap_limit_v'])
    if spec['kind']=='mosfet_gate' and ref==spec['pulldown_ref']:
        floor('min_power_mw',spec['max_pulldown_mw'])
    if spec['kind'] in ('crystal_load','decoupling'):
        if index is None:
            # A value can be shared by several parts with different voltage or
            # tolerance limits. Recover the selected row by its full identity.
            matches=[i for i,c in enumerate(spec['candidates'])
                     if dict(zip(spec['refs'],c['values_pf']))==checked['values_pf']
                     and c.get('supplier_parts',{})==checked.get('supplier_parts',{})]
            require(len(matches)==1,f'{ref}: no unique capacitor specification')
            index=matches[0]
        opt=spec['candidates'][index]
        i=spec['refs'].index(ref)
        if spec['kind']=='crystal_load':
            ceiling(opt['tol_pct'][i])
        else:
            floor('min_voltage_v',opt['voltage_limit_v'][i])


def requirements(requests,proposals=()):
    """Constrain each search by explicit filters and optional circuit selections."""
    require(isinstance(requests,list) and requests,'provide an array of part requests')
    indexed={}
    for raw in requests:
        require(isinstance(raw,dict) and set(raw)<={'ref','wd','mpn','footprint','code','value',
                'properties',*LIMITS},'unknown request fields')
        ref=raw.get('ref')
        require(identifier(ref) and ref not in indexed and text(raw.get('wd')),'need unique ref and search wd')
        for key in ('code','mpn','footprint','value'):
            require(key not in raw or text(raw[key]),f'{ref}: invalid {key}')
        props=raw.get('properties',{})
        require(isinstance(props,dict) and all(text(k) and text(v) for k,v in props.items()),
                f'{ref}: exact properties must be strings')
        for k in LIMITS.keys() & raw.keys():
            v=raw[k]
            require(type(v) in (float,int) and isfinite(v) and v>=0,f'{ref}: invalid {k}')
        indexed[ref]=dict(raw)
    for proposal in proposals:
        for ref,fields in proposal['rules']['parts'].items():
            require(ref in indexed,f'{ref}: missing library search for selected component')
            q=indexed[ref]
            _model_limits(proposal['sizing'][0]['spec'],proposal['checked'],ref,q,proposal['selected_index'])
            if 'Value' in fields:
                require('value' not in q or _value(q['value'])==_value(fields['Value']),
                        f'{ref}: electrical value conflicts with search')
                q['value']=fields['Value']
            if 'Supplier Part' in fields:
                require(q.setdefault('code',fields['Supplier Part'])==fields['Supplier Part'],
                        f'{ref}: conflicting supplier codes')
    for ref,q in indexed.items():
        require(any(k in q for k in ('mpn','code','value')),f'{ref}: set a code, mpn or value')
        require('footprint' in q,f'{ref}: specify the exact footprint name')
        if 'code' in q:
            require(re.fullmatch('C[1-9][0-9]*',q['code']),f'{ref}: invalid supplier code')
    return indexed


def _rating(attrs,key):
    fields,units=LIMITS[key]
    values={_quantity(attrs[k],units) for k in fields if k in attrs}
    return values.pop() if len(values)==1 else None


def _satisfies(key,value,limit):
    target=Fraction(str(limit))
    return value<=target if key.startswith('max_') else value>=target


def reject(q,row):
    if row.get('error'):
        return [row['error']]
    part,a=row['id'],row['attributes']
    errors=[]
    for k in ('code','device','symbol','package_id','mpn','footprint'):
        if not text(part.get(k)) or (k in q and q[k]!=part[k]):
            errors.append(k)
    if not re.fullmatch('C[1-9][0-9]*',part.get('code') or '') or a.get('Supplier')!='LCSC':
        errors.append('unverified LCSC identity')
    for key,field in (('code','Supplier Part'),('mpn','Manufacturer Part')):
        if a.get(field)!=part.get(key):
            errors.append(field)
    if 'value' in q:
        raw=a.get('Value')
        if not text(raw) or _value(raw)!=_value(q['value']):
            errors.append('Value')
    for k,v in q.get('properties',{}).items():
        if a.get(k)!=v:
            errors.append(k)
    for key in LIMITS:
        if key not in q:
            continue
        rating=_rating(a,key)
        if rating is None:
            errors.append('unconfirmed '+key)
        elif not _satisfies(key,rating,q[key]):
            errors.append(key)
    return errors


def filter_groups(indexed,groups):
    require(isinstance(groups,list),'missing search groups')
    lookup={g['wd']:g for g in groups}
    require(len(lookup)==len(groups),'ambiguous search response groups')
    result={}
    for ref,q in indexed.items():
        group=lookup.get(q['wd'],dict(devices=[],total=0))
        reasons=Counter()
        hits=[]
        for row in group['devices']:
            problems=reject(q,row)
            if problems:
                reasons.update(problems)
            else:
                id_=row['id']
                item={k:id_[k] for k in ('code','mpn','footprint','device')}
                hits.append(dict(part=dict(ref=ref,**item),attributes=row['attributes'],
                                 symbol=id_['symbol'],package_id=id_['package_id']))
        result[ref]=dict(request=q,total=group['total'],examined=len(group['devices']),
                         matches=hits,rejected_by=dict(sorted(reasons.items())))
    return result


def identity(p):
    return tuple(p.get(k) for k in ('code','mpn','footprint','device','subPart'))


def _bound_records(plan,records):
    """Index reused library objects independently of final placement order."""
    require(isinstance(records,list) and records,'missing library records')
    rows={r['ref']:r for r in records}
    require(len(rows)==len(records),'duplicate library receipts')
    by_id={identity(p):rows[p['ref']] for p in plan['parts'] if p['ref'] in rows}
    bound={}
    for p in plan['parts']:
        ref=p['ref']
        row=rows.get(ref,by_id.get(identity(p)))
        require(row and not row.get('error'),f"{ref}: {(row or {}).get('error','missing library record')}")
        d=row['id']
        require(all(d.get(k)==p[k] for k in ('code','footprint','mpn')) and
                text(d.get('device')) and ('device' not in p or d['device']==p['device']) and
                p.get('subPart')==row.get('subPart'),f'{ref}: library identity differs')
        attrs=row['attributes']
        require(attrs.get('Supplier')=='LCSC' and attrs.get('Supplier Part')==p['code']
                and attrs.get('Manufacturer Part')==p['mpn'],
                f'{ref}: conflicting library attributes')
        bound[ref]=row
    return bound


def _attributes(plan,bound):
    rules=plan['rules'].get('parts',{})
    require(rules.keys()<=bound.keys(),'part rules include references absent from library records')
    checked,limits,ratings,missing={},{},{},{}
    for ref,fields in rules.items():
        row=bound[ref]
        # Designator in a catalogue is a placeholder (e.g. H?). Footprint
        # names are distinct from the project-local Footprint object ID.
        instance={'Designator':ref,'FootprintName':row['id']['footprint']}
        for key,expected in fields.items():
            actual=instance.get(key,row['attributes'].get(key))
            if not text(actual) or actual=='-':
                missing.setdefault(ref,[]).append(key)
                continue
            choices=expected if isinstance(expected,list) else [expected]
            require(actual in choices,f'{ref}: library {key} {actual} conflicts with exact export rule {expected}')
            checked.setdefault(ref,{})[key]=actual
    for entry,selection in zip(plan.get('sizing',[]),check_sizing(plan)):
        for ref in sorted(set(selection.get('values_ohm',{})) | set(selection.get('values_pf',{}))):
            require(ref in bound,f'{ref}: no library record for sized component')
            _model_limits(entry['spec'],selection,ref,limits.setdefault(ref,{}))
    errors=[]
    for ref,criteria in limits.items():
        attrs=bound[ref]['attributes']
        for key,limit in criteria.items():
            actual=_rating(attrs,key)
            if actual is None:
                missing.setdefault(ref,[]).append(key)
            elif not _satisfies(key,actual,limit):
                errors.append(f'{ref}: rated {actual} conflicts with {key}={limit}')
            else:
                ratings.setdefault(ref,{})[key]=float(actual)
    require(not errors,' | '.join(errors))
    return dict(rules=checked,limits=limits,ratings=ratings,unverified=missing)


def _confirmed(report):
    require(not report['unverified'],f"unverified library properties: {report['unverified']}")
    return report


def verify_attributes(plan,records,*,strict=True):
    """Repeat after attaching circuits. Do not trust a cached property summary."""
    report=_attributes(plan,_bound_records(plan,records))
    return _confirmed(report) if strict else report


def _check_selected(plan,report,selected):
    require(isinstance(selected,dict) and selected,'missing selection')
    indexed=requirements(list(selected.values()))
    require(indexed.keys()==selected.keys() and all(k==v['ref'] for k,v in selected.items()),
            'misaligned selected references')
    rows=_bound_records(plan,report['records'])
    for ref,q in indexed.items():
        require(ref in rows,f'{ref}: selected part missing in plan')
        problems=reject(q,rows[ref])
        require(not problems,f'{ref}: exact library data no longer satisfies {problems}')


def selected_requirements(plan,report,selection):
    """Bind each searched ref to one exact candidate, including symbol and package UUIDs."""
    require(selection.get('operation')=='search' and selection.get('missing')==[],
            'incomplete library search, resolve missing candidates')
    selected={}
    for ref,group in selection['results'].items():
        exact=report['parts'].get(ref)
        candidates=[dict(hit['part'],symbol=hit['symbol'],package_id=hit['package_id'])
                    for hit in group['matches']]
        require(exact and candidates.count(dict(exact,ref=ref))==1,
                f'{ref}: planned device does not uniquely match a qualified candidate')
        selected[ref]=group['request']
    _check_selected(plan,report,selected)
    return selected


def _position(part,x,y):
    angle=part.get('rotation',0)
    require(type(angle) in (int,float) and angle%90==0 and type(part.get('mirror',False)) is bool,
            f"{part['ref']}: projection only supports quarter turns")
    require(all(type(n) in (int,float) and isfinite(n) for n in (x,y,part['x'],part['y'])),
            'invalid symbol coordinates')
    if part.get('mirror',False):
        x=-x
    for _ in range(int(angle/90)%4):
        x,y=-y,x
    return [part['x']+x,part['y']+y]


def _numbered(items,key,ref):
    result=[str(p.get(key,'')).strip() if p.get(key) is not None else '' for p in items]
    require(result and all(result) and len(set(result))==len(result),
            f'{ref}: blank or repeated {key}, review physical pin mapping')
    return set(result)


def _strokes(part,symbol,art):
    """Render only validated drawing primitives; electrical anchors come from getGeometry."""
    if not art:
        return []
    try:
        actual=sorted([p['x'],p['y']] for p in symbol['pins'])
        if sorted(art['pins'])!=actual:
            return []
        result=[]
        for stroke in art['strokes']:
            if 'path' in stroke:
                points=[_position(part,x,y) for x,y in stroke['path']]
                require(len(points)>1,'short symbol stroke')
                result.append(dict(path=points,closed=bool(stroke['closed'])))
            else:
                x,y,rx,ry=stroke['ellipse']
                require(all(type(k) in (int,float) and isfinite(k) and k>0 for k in (rx,ry)),
                        'invalid ellipse')
                if part.get('rotation',0)%180:
                    rx,ry=ry,rx
                result.append(dict(ellipse=[*_position(part,x,y),rx,ry]))
        for pin in symbol['pins']:
            x,y,n=pin['x'],pin['y'],pin['length']
            dx,dy={'left':(n,0),'right':(-n,0),'top':(0,-n),'bottom':(0,n)}[pin['side']]
            result.append(dict(path=[_position(part,x,y),_position(part,x+dx,y+dy)],closed=False))
        return result
    except (KeyError,TypeError,ValueError,OverflowError):
        return []


def project(plan,records):
    """Only simple one-pin-to-one-pad parts. Never use this as an editor readback."""
    pins,names,boxes,by_code,part_ids,symbols={},{},{},{},{},{}
    rows=_bound_records(plan,records)
    attributes_check=_attributes(plan,rows)
    for p in plan['parts']:
        ref=p['ref']
        row=rows[ref]
        d=row['id']
        s,f=row['s'],row['f']
        require(s['uuid']==d['symbol'] and f['uuid']==d['package_id'],f'{ref}: symbol or footprint changed')
        require(_numbered(s['pins'],'pinNumber',ref)==_numbered(f['pads'],'padNumber',ref),
                f'{ref}: symbol and footprint numbers differ')
        require(by_code.setdefault(p['code'],f)==f,f'{ref}: inconsistent physical footprint')
        part_ids[ref]=d
        for pin in s['pins']:
            key=ref+'.'+str(pin['pinNumber'])
            require(key not in pins,'duplicate pin '+key)
            pins[key]=_position(p,pin['x'],pin['y'])
            names[key]=pin.get('pinName','')
        b=s['bodyBBox']
        corners=[_position(p,b[x],b[y]) for x in ('minX','maxX') for y in ('minY','maxY')]
        xs,ys=zip(*corners)
        boxes[ref]=[min(xs),min(ys),max(xs),max(ys)]
        strokes=_strokes(p,s,row.get('artwork'))
        if strokes:
            symbols[ref]=strokes
    required={pin for g in plan['rules']['groups'].values() for pin in g['required']}
    nc=set(plan['rules'].get('no_connect',[]))
    require(not (required & nc) and pins.keys()==required|nc,
            'numbered pin coverage changed: '+str(sorted(pins.keys()^(required|nc))))
    geometry=dict(predicted=True,pins=pins,pin_names=names,body_boxes=boxes)
    if symbols:
        geometry['symbols']=symbols
    review=sheet_review.review(plan,geometry)
    return dict(geometry=geometry,review=review,parts=part_ids,footprints=by_code,attributes_check=attributes_check)


def preflight(plan,receipt,digest):
    require(receipt.get('operation')=='inspect' and receipt['info']['input_sha256']==digest,
            'use the exact library inspection for this input plan')
    projected=project(plan,receipt['records'])
    _confirmed(projected['attributes_check'])
    require(receipt['geometry']==projected['geometry'] and receipt['parts']==projected['parts'],
            'library receipt does not reproduce its pin geometry or identities')
    if 'selection_sha256' in receipt['info'] or 'selected' in receipt:
        _check_selected(plan,receipt,receipt.get('selected'))
    summary=projected['review']['summary']
    require(not summary['invalid_segments'] and not summary['unresolved_segments'],
            'invalid or incomplete predicted sheet segments')
    errors=[row for row in projected['review']['findings'] if row['kind'] in sheet_review.BLOCKING_CONTACTS]
    require(not errors,'projected cross-net junction, overlap or forbidden pin contact: '+str(errors[:3]))
    return projected


def use_footprints(plan,config,projected):
    """Supply missing library dimensions or check existing ones. Preserve larger keepouts."""
    if __package__:
        from .auto_place import from_geometry
    else:
        from auto_place import from_geometry
    actual=from_geometry(plan,projected['footprints'])
    if 'footprints' not in config and 'pad_layers' not in config:
        return {**config,**actual}
    require('footprints' in config and 'pad_layers' in config,'give both footprints and pad_layers or neither')
    for ref,expected in actual['footprints'].items():
        old=config['footprints'].get(ref,{})
        require(old.get('pads',{}).keys()==expected['pads'].keys(),f'{ref}: physical pad set differs')
        for number,dimensions in expected['pads'].items():
            values=old['pads'][number]
            require(len(values)==4 and all(abs(x-y)<=1e-9 for x,y in zip(values,dimensions)),
                    f'{ref}.{number}: library pad geometry differs from placement config')
            key=ref+'.'+number
            layers=config['pad_layers']
            require(layers.get(key,layers.get(ref))==actual['pad_layers'][ref],f'{key}: pad layer changed')
        require(len(old['bbox'])==4 and all((x-y)*sign>=-1e-9 for x,y,sign in
                zip(old['bbox'],expected['bbox'],(-1,-1,1,1))),f'{ref}: existing placement box excludes library geometry')
    return config


def orientations(plan,records,ref):
    """Compare quarter turns at the same anchor. Leave connections and all other parts intact."""
    from copy import deepcopy
    from math import dist
    rows=[]
    changed=deepcopy(plan)
    parts=[p for p in changed['parts'] if p['ref']==ref]
    require(len(parts)==1,'unknown or repeated designator '+ref)
    p=parts[0]
    for angle in (0,90,180,270):
        p['rotation']=angle
        candidate=project(changed,records)
        pins=candidate['geometry']['pins']
        def xy(v):
            return pins[v] if isinstance(v,str) else v
        total=sum(dist(xy(a),xy(b)) for w in changed['wires'] for a,b in zip(w['points'],w['points'][1:]))
        summary=candidate['review']['summary']
        rows.append(dict(rotation=angle,invalid=summary['invalid_segments'],issues=summary['counts'],
                         wire_length=round(total,6) if not summary['invalid_segments'] else None))
    return rows

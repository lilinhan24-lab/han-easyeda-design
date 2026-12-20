"""Bind model outputs to the actual values, part codes and schematic endpoints."""
from fractions import Fraction
import re

if __package__:
    from .check_schematic import require, text
else:
    from check_schematic import require, text


def _ohms(ref, value):
    """Accept explicit resistance units or a decimal marker, never infer an SMD code."""
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    error = f"{ref}.Value: specify one positive resistance, e.g. 1kΩ, 4R7 or 220R"
    require(text(value), error)
    value = value.replace("Ω", "Ω")
    scale = {"":1, "R":1, "k":1000, "K":1000, "M":1000000}
    literal = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?) *([RkKM]?) *(Ω|(?i:ohms?))?", value)
    if literal:
        nominal, unit, ohm = literal.groups()
        require((unit or ohm) and not (unit == "R" and ohm), error)
    else:
        marker = re.fullmatch(r"([0-9]*)([RkKM])([0-9]+)", value)
        require(marker, error)
        whole, unit, decimal = marker.groups()
        nominal = (whole or "0")+"."+decimal
    result = Fraction(nominal)*scale[unit]
    require(result > 0, error)
    return result


def _one(value):
    return value[0] if isinstance(value,list) and len(value)==1 else value


def _pf(ref,value):
    value=_one(value)
    match=re.fullmatch(r'([0-9]+(?:\.[0-9]+)?) *([pnuµμm]?)(F?)',value) if text(value) else None
    require(match,f'{ref}.Value: give an explicit capacitance such as 100nF, 4.7uF or 15pF')
    num,unit,farad=match.groups()
    require(farad or unit in ('p','n','u','µ','μ'),f'{ref}.Value: ambiguous capacitance')
    result=Fraction(num)*{'p':1,'n':1000,'u':10**6,'µ':10**6,'μ':10**6,'m':10**9,'':10**12}[unit]
    require(result>0,f'{ref}.Value must be positive')
    return result


def topology(s):
    """Modelled components in ordered port pairs, plus independent anchor pins."""
    kind=s['kind']
    if kind=='pull_resistor':
        return {s['ref']:('signal','supply' if s['direction']=='up' else 'return')},()
    if kind=='i2c_pullup':
        return {s['ref']:('signal','supply')},()
    if kind=='rc_lowpass':
        return {s['ref']:('input','output'),s['cap_ref']:('output','return')},()
    if kind=='decoupling':
        return {r:('supply','return') for r in s['refs']},()
    if kind=='crystal_load':
        require(s.get('stm32',{}).get('external_max_ohm',0)==0,
                'series resistor: use standalone calculation and review actual oscillator networks')
        return {r:(p,'return') for r,p in zip(s['refs'],('xin','xout'))},('xtal_in','xtal_out')
    if kind=='opamp_noninv':
        return {s['feedback_ref']:('output','inverting'),s['ground_ref']:('inverting','return')},('input',)
    if kind=='mosfet_gate':
        return {s['gate_ref']:('drive','gate'),s['pulldown_ref']:('gate','source')},()
    if kind=='tvs':
        return {s['ref']:('line','return')},('cathode','anode')
    raise ValueError(f'{kind}: no port template')


def matches(row,parts):
    for field,parse in (('values_ohm',_ohms),('values_pf',_pf)):
        for ref,expected in row.get(field,{}).items():
            if parse(ref,parts.get(ref,{}).get('Value'))!=Fraction(str(expected)):
                return False
    for ref,expected in row.get('supplier_parts',{}).items():
        if _one(parts.get(ref,{}).get('Supplier Part'))!=expected:
            return False
    return True


def _parallel_branches(s,edges,nodes,actual,parts):
    """Reject known extra R/C branches missing from a single-branch model."""
    kind=s['kind']
    if kind in ('decoupling','tvs'):
        return {}
    connections={}
    for pin,net in actual.items():
        connections.setdefault(pin.partition('.')[0],[]).append(net)
    pairs={frozenset((nodes[a],nodes[b])) for a,b in edges.values()}
    found={}
    parallel=[Fraction(str(p['ohm'])) for p in s.get('parallel_ohm',[])]
    load_g=cap_pf=Fraction(0)
    for ref,nets in connections.items():
        if ref in edges or len(nets)!=2 or frozenset(nets) not in pairs:
            continue
        value=parts.get(ref,{}).get('Value')
        raw=_one(value)
        if text(raw) and re.fullmatch(r'0+(?:\.0+)? *(?:R0*|[ΩΩ]|(?i:ohms?))',raw):
            raise ValueError(f'{ref}: zero-ohm bypass across modelled branch')
        # Only count explicit passive units. Never infer a part from its prefix.
        try:
            amount=_ohms(ref,value)
            resistor=True
        except ValueError:
            try:
                amount=_pf(ref,value)
                resistor=False
            except ValueError:
                continue
        found[ref]=value
        if kind=='i2c_pullup' and resistor:
            require(amount in parallel,f'{ref}: missing parallel_ohm branch')
            parallel.remove(amount)
        elif kind=='rc_lowpass' and nodes['return'] in nets:
            if resistor:
                load_g+=1/amount
                require(s['load_ohm'] is not None and Fraction(str(s['load_ohm'][0]))*load_g<=1,
                        f'{ref}: additional parallel load contradicts load_ohm')
            else:
                cap_pf+=amount
                require(cap_pf<=Fraction(str(s['stray_pf'][1])),
                        f'{ref}: additional parallel capacitor exceeds stray_pf budget')
        elif kind=='pull_resistor' and not resistor:
            cap_pf+=amount
            require(cap_pf<=Fraction(str(s['node_pf'])),f'{ref}: parallel capacitor exceeds node_pf')
        else:
            raise ValueError(f'{ref}: additional parallel component outside {kind} model')
    return found


def _bound(rules,entry,result):
    s,ports,expected=entry['spec'],entry['ports'],entry['pin_nets']
    edges,extras=topology(s)
    roles={p for pair in edges.values() for p in pair}
    require(isinstance(ports,dict) and set(ports)==roles.union(extras) and all(text(p) for p in ports.values()),
            f"{s['kind']}: expected port pins {sorted(roles.union(extras))}")
    actual={}
    for net,group in rules['groups'].items():
        for ep in group['required']:
            require(ep not in actual,f'{ep}: repeated required pin')
            actual[ep]=net
    observed={ep:net for ep,net in actual.items() if ep.partition('.')[0] in edges}
    require(isinstance(expected,dict) and expected==observed,
            f'pin_nets do not match required pins: {observed}')
    require(len(set(ports.values()))==len(ports),'duplicate port pin')
    nodes={}
    for role,ep in ports.items():
        require(ep in actual,f'{role}: {ep} is not a required pin')
        require(ep not in observed or role in ('cathode','anode'),f'{role}: need independent anchor pin')
        nodes[role]=actual[ep]
    distinct=roles|({'input'} if s['kind']=='opamp_noninv' else set())
    require(len({nodes[k] for k in distinct})==len(distinct),'shorted model ports')
    for ref,(a,b) in edges.items():
        nets=[net for pin,net in observed.items() if pin.startswith(ref+'.')]
        require(len(nets)==2 and set(nets)=={nodes[a],nodes[b]},f'{ref} must connect {a} to {b}')
    def same_part(*names):
        require(len({ports[k].split('.')[0] for k in names})==1,f'expected same device for {names}')
    kind=s['kind']
    if kind=='opamp_noninv':
        same_part('input','inverting','output')
    if kind=='mosfet_gate':
        same_part('gate','source')
    if kind=='crystal_load':
        same_part('xin','xout')
        same_part('xtal_in','xtal_out')
        require(ports['xin'].split('.')[0]!=ports['xtal_in'].split('.')[0] and
                nodes['xin']==nodes['xtal_in'] and nodes['xout']==nodes['xtal_out'],
                'crystal must bridge oscillator pins')
    if kind=='tvs':
        require(set(observed)=={ports['cathode'],ports['anode']} and nodes['line']==nodes['cathode']
                and nodes['return']==nodes['anode'],'TVS polarity or device pin mismatch')
    choices=[row for row in result['candidates'] if matches(row,rules['parts'])]
    require(len(choices)==1,'selected values or supplier codes have no unique candidate')
    row=choices[0]
    require(row['pass'],f"selected {kind} failed: {', '.join(row['reasons'])}")
    selected=set(row.get('values_ohm',{}))|set(row.get('values_pf',{}))|set(row.get('supplier_parts',{}))
    require(selected==edges.keys(),'sizing model returned unexpected references')
    branches=_parallel_branches(s,edges,nodes,actual,rules['parts'])
    other={net:sorted(set(rules['groups'][net]['required'])-set(observed)-set(ports.values()))
           for net in set(nodes.values())-{nodes[k] for k in ('supply','return','source') if k in nodes}}
    return dict(row,kind=kind,source=entry['source'],pin_nets=observed,ports=ports,
                port_nets=nodes,other_pins={n:p for n,p in sorted(other.items()) if p},
                model_details={k:v for k,v in result.items()
                               if k not in ('kind','status','candidates','passing_indices','pending')},
                parallel_review=branches,pending=result.get('pending',[]))


def _pins(groups, refs, expected):
    """An optional tap or a whole network name cannot stand in for a required pin."""
    require(isinstance(expected, dict) and all(
        text(ep) and ep.count(".") == 1 and text(ep.partition(".")[2]) and text(net)
        for ep, net in expected.items()), "expected pin_nets as an endpoint-to-net map")
    observed = {}
    for net, group in groups.items():
        for ep in group["required"]:
            if ep.partition(".")[0] in refs:
                require(ep not in observed, f"{ep} occurs in more than one required group")
                observed[ep] = net
    require(observed == expected, f"pin_nets {expected!r} disagree with required pins {observed!r}")
    for ref in refs:
        nets = [net for ep, net in observed.items() if ep.startswith(ref+".")]
        require(len(nets) == len(set(nets)) == 2,
                f"{ref}: pin_nets must give two required pins on distinct nets")
    if len(refs) == 2:
        require(len(set(observed.values())) == 3,
                "divider pin_nets must share exactly one tap between top and bottom")
    return observed


def _selected(rules, entry, result):
    spec = entry["spec"]
    led = result["kind"] == "led_series"
    parts = [spec] if led else [spec["top"], spec["bottom"]]
    values = {}
    for part in parts:
        ref = part["ref"]
        value = rules.get("parts",{}).get(ref,{}).get("Value")
        values[ref] = _ohms(ref, value)
    pins = _pins(rules["groups"], values, entry["pin_nets"])
    matches = [r for r in result["candidates"] if
               {k:Fraction(str(v)) for k,v in r["values_ohm"].items()} == values]
    require(len(matches) == 1, f"{', '.join(values)}: selected resistance is not a candidate")
    row = matches[0]
    require(row["pass"], f"selected {row['values_ohm']} failed: {', '.join(row['reasons'])}")

    # The evaluator compares exact limits. These differences are for reporting only.
    peaks = row["power_max_mw"]
    margins = {p["ref"]:p["max_power_mw"]-peaks[p["ref"]] for p in parts}
    out = dict(kind=result["kind"], source=entry["source"], pin_nets=pins,
               values_ohm=row["values_ohm"], power_max_mw=peaks, power_margin_mw=margins)
    band, margin = ("current_ma","current_margin_ma") if led else ("output_v","output_margin_v")
    out[band] = row[band]
    out[margin] = [row[band][0]-spec[band][0], spec[band][1]-row[band][1]]
    if not led:
        out["input_current_ma"] = row["input_current_ma"]
        if "max_input_ma" in spec:
            out["input_margin_ma"] = spec["max_input_ma"]-row["input_current_ma"][1]
    return out


def check(plan):
    """Return only the reviewed selections. Missing sizing means no calculations."""
    require(isinstance(plan, dict), "expected a drawing plan")
    entries = plan.get("sizing", [])
    require(isinstance(entries, list), "sizing must be a list")
    if not entries:
        return []
    if __package__:
        from .component_sizing import evaluate
    else:
        from component_sizing import evaluate
    rows = []
    for i, entry in enumerate(entries):
        try:
            require(isinstance(entry,dict) and isinstance(entry.get('spec'),dict),'expected a sizing entry')
            legacy=entry['spec'].get('kind') in ('led_series','loaded_divider')
            fields={'spec','source','pin_nets'} if legacy else {'spec','source','pin_nets','ports'}
            require(set(entry)==fields,f"expected {sorted(fields)}")
            require(text(entry["source"]), "missing sizing source")
            check_row=_selected if legacy else _bound
            rows.append(check_row(plan["rules"],entry,evaluate(entry["spec"])))
        except (ValueError, KeyError, AttributeError, TypeError, OverflowError) as exc:
            raise ValueError(f"sizing[{i}]: {exc}") from exc
    return rows

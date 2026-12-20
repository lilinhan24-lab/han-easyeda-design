"""Compose reviewed circuit blocks and screen DC rails and push-pull interfaces."""
import argparse
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
import json
from math import isfinite
from pathlib import Path
import sys

if __package__:
    from .check_schematic import identifier, read_json, require, text, validate_rules
else:
    from check_schematic import identifier, read_json, require, text, validate_rules


def _fields(obj, required, optional=''):
    require(isinstance(obj, dict), 'expected an object')
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - set((required+' '+optional).split())
    require(not missing and not extra, f'missing {sorted(missing)}, unknown {sorted(extra)}')


def _names(items, where, empty=False):
    require(isinstance(items, list) and (items or empty) and all(map(text, items))
            and len(set(items)) == len(items), f'{where}: expected unique names')
    return set(items)


def _q(n, signed=False):
    require(type(n) in (int, float) and isfinite(n) and (signed or n >= 0),
            f'invalid quantity {n!r}')
    return Fraction(str(n))


def _range(v):
    require(isinstance(v, list) and len(v) == 2 and _q(v[0], True) <= _q(v[1], True),
            'expected [minimum, maximum] in volts')
    return v


def _validate_block(b):
    _fields(b, 'id provides refs nets',
            'depends parts no_connect sources loads passive inputs outputs high_z source cost layout')
    require(text(b['id']) and text(b.get('source', b['id'])), 'missing id or empty source')
    _names(b['provides'], 'provides')
    _names(b.get('depends', []), 'depends', True)
    refs = _names(b['refs'], 'refs')
    require(all(map(identifier, refs)), 'invalid ref')
    nets = b['nets']
    require(isinstance(nets, dict) and all(map(text, nets)), 'expected named nets')
    endpoints = {}
    for net, names in nets.items():
        for pin in _names(names, net):
            require(pin not in endpoints, f'{pin}: pin already assigned to {endpoints.get(pin)}')
            endpoints[pin] = net
    # Validate physical pin names and attributes here, group sizes only after composition.
    pins = list(endpoints) + list(_names(b.get('no_connect', []), 'no_connect', True))
    props = b.get('parts', {})
    validate_rules(dict(scope=b['id'], source=b['id'], no_connect=pins, parts=props))
    require(refs == {ep.split('.')[0] for ep in pins} and props.keys() <= refs,
            'refs must own exactly the declared parts and pins')
    if 'layout' in b:
        cells = b['layout']
        require(isinstance(cells, list) and all(isinstance(c, dict) and isinstance(c.get('refs'), list)
                for c in cells), 'layout needs a list of groups with refs')
        require(_names([r for c in cells for r in c['refs']], 'layout refs') == refs,
                'layout must cover the block exactly once')
    if 'cost' in b:
        _q(b['cost'])
    power = _names(b.get('passive', []), 'passive', True)

    def check_return(port, net):
        if 'return_net' in port:
            ret = port['return_net']
            require(text(ret) and ret in nets and ret != net, f'{net}: missing or invalid reference')

    for role in ('sources', 'loads'):
        ports = b.get(role, {})
        require(isinstance(ports, dict) and not (ports.keys() & power), 'overlapping rail roles')
        for net,v in ports.items():
            _fields(v, 'v ma', 'return_net')
            check_return(v, net)
            _range(v['v'])
            require(_q(v['ma']) > 0 or role == 'loads', 'source must supply positive current')
        power.update(ports)
    require(power <= nets.keys(), 'unknown power rail')
    high_z = _names(b.get('high_z', []), 'high_z', True)
    require(high_z <= endpoints.keys(), 'high_z endpoint missing from nets')
    for role, lo, hi in [('inputs','vil_max','vih_min'), ('outputs','vol_max','voh_min')]:
        ports = b.get(role, {})
        require(isinstance(ports, dict) and ports.keys() <= endpoints.keys(),
                f'{role}: pin missing from nets')
        require(not (ports.keys() & high_z), 'high_z terminal has conflicting role')
        for pin,io in ports.items():
            _fields(io, lo+' '+hi, 'v return_net')
            check_return(io, endpoints[pin])
            require(_q(io[lo], True) < _q(io[hi], True), f'{lo} must be below {hi}')
            if 'v' in io:
                a,z = _range(io['v'])
                require(a <= io[lo] and io[hi] <= z, 'logic levels outside specified voltage range')
    require(not (b.get('inputs', {}).keys() & b.get('outputs', {}).keys()),
            'bidirectional pin requires separate operating modes')


def _combinations(spec, skipped):
    """Exact cover of required capabilities, extending requirements for dependencies."""
    blocks = spec['blocks']
    by_role = defaultdict(list)
    for i,b in enumerate(blocks):
        for role in b['provides']:
            by_role[role].append(i)
    stack = [((), spec['requires'], set())]
    visits = 0
    while stack:
        visits += 1
        require(visits <= 10000, 'more than 10000 search states, split the design before ranking')
        chosen, needs, covered = stack.pop()
        need = next((k for k in needs if k not in covered), None)
        if need is None:
            yield [blocks[i] for i in sorted(chosen)]
            continue
        options = [i for i in by_role[need] if not covered.intersection(blocks[i]['provides'])]
        if not options:
            skipped.append(dict(ids=[blocks[i]['id'] for i in chosen], missing=need,
                                reason='conflicting capabilities' if by_role[need] else 'missing capability'))
        for i in reversed(options):
            b = blocks[i]
            stack.append((chosen+(i,), needs+b.get('depends', []), covered.union(b['provides'])))


def _reference(a,b,path,errors,pending):
    if 'return_net' not in a or 'return_net' not in b:
        pending.append(f'{path}: verify common voltage reference')
    elif a['return_net'] != b['return_net']:
        errors.append(f'{path}: different voltage references')


def _rails(spec, blocks, errors, pending):
    rails = {}
    reserve = spec.get('reserve_ma', {})
    names = set(reserve)
    for b in blocks:
        names.update(b.get('sources', {}))
        names.update(b.get('loads', {}))
        names.update(b.get('passive', []))
    for net in sorted(names):
        sources, loads = {}, {}
        rails[net] = stats = dict(sources=sources, loads=loads)
        for b in blocks:
            if net not in b['nets']:
                continue
            if net in b.get('sources', {}):
                sources[b['id']] = b['sources'][net]
            elif net in b.get('loads', {}):
                loads[b['id']] = b['loads'][net]
            elif net not in b.get('passive', []):
                errors.append(f"{net}: unaccounted power connection on {b['id']}")
        if len(sources) != 1:
            errors.append(f'{net}: expected one supply, found {len(sources)}')
            continue
        src = next(iter(sources.values()))
        a,z = src['v']
        for key,load in loads.items():
            _reference(src,load,f'{net} -> {key}',errors,pending)
            lo,hi = load['v']
            if not (lo <= a <= z <= hi):
                errors.append(f'{net}: voltage [{a},{z}] outside {key} [{lo},{hi}] V')
        total = sum(_q(load['ma']) for load in loads.values())
        available = _q(src['ma']) - total - _q(reserve.get(net, 0))
        stats.update(load_ma=float(total), reserve_ma=reserve.get(net,0), remaining_ma=float(available))
        if available < 0:
            errors.append(f'{net}: supply shortfall {float(-available)} mA including reserve')
    return rails


def _logic(spec, blocks, owners, rails, errors, pending):
    inputs,outputs = defaultdict(dict),defaultdict(dict)
    high_z = set()
    for b in blocks:
        high_z.update(b.get('high_z', []))
        for typ,index in [('inputs', inputs), ('outputs', outputs)]:
            for pin,io in b.get(typ, {}).items():
                index[owners[pin]][pin] = io
    limits = _q(spec.get('min_margin_v', 0))
    results = []
    for net in sorted(inputs.keys() | outputs.keys()):
        unknown = {p for p,n in owners.items() if n == net} - inputs[net].keys() - outputs[net].keys() - high_z
        if unknown:
            pending.append(f'{net}: undeclared signal roles on {sorted(unknown)}')
        if net in rails:
            errors.append(f'{net}: logic port sharing supply')
        if len(outputs[net]) != 1:
            errors.append(f'{net}: expected one push-pull driver, found {len(outputs[net])}')
            continue
        sender,tx = next(iter(outputs[net].items()))
        if not inputs[net]:
            pending.append(f'{net}: no receiver limits')
        for receiver,rx in inputs[net].items():
            low = _q(rx['vil_max'],True) - _q(tx['vol_max'],True)
            high = _q(tx['voh_min'],True) - _q(rx['vih_min'],True)
            path = f'{net} {sender} -> {receiver}'
            _reference(tx,rx,path,errors,pending)
            bounded = 'v' in tx and 'v' in rx
            results.append(dict(net=net, driver=sender, receiver=receiver, low_margin_v=float(low),
                                high_margin_v=float(high), swing_checked=bounded))
            if min(low,high) < limits:
                errors.append(f'{path}: insufficient noise margin')
            if not bounded:
                pending.append(f'{path}: check full output swing against permitted input range')
            elif tx['v'][0] < rx['v'][0] or tx['v'][1] > rx['v'][1]:
                errors.append(f'{path}: output swing exceeds permitted input voltage')
    if limits and not results:
        errors.append('min_margin_v provided without a checked signal path')
    return results


def _review(spec, blocks):
    groups, owners, props, nc, refs = {}, {}, {}, [], set()
    errors, pending = [], []
    for b in blocks:
        common = refs.intersection(b['refs'])
        if common:
            errors.append(f"duplicate refs on {b['id']}: {sorted(common)}")
        refs.update(b['refs'])
        props.update(b.get('parts', {}))
        nc.extend(b.get('no_connect', []))
        for net,pins in b['nets'].items():
            groups.setdefault(net, {'required': []})['required'].extend(pins)
            for ep in pins:
                if ep in owners:
                    errors.append(f'{ep}: repeated physical pin on {owners[ep]} and {net}')
                owners[ep] = net
    for net,g in groups.items():
        if len(g['required']) < 2:
            errors.append(f"{net}: single-ended net at {g['required'][0]}")
    rails = _rails(spec, blocks, errors, pending)
    signals = _logic(spec, blocks, owners, rails, errors, pending)
    typed = {owners[p] for b in blocks for t in ('outputs','inputs') for p in b.get(t,{})}
    untyped = sorted(groups.keys() - rails.keys() - typed)
    if not rails:
        pending.append('no supply checks declared')
    if not signals:
        pending.append('no logic receiver checks declared')
    if any('cost' not in b for b in blocks):
        cost = None
        if 'budget' in spec:
            errors.append('budget cannot be checked with missing prices')
    else:
        cost = sum(_q(b['cost']) for b in blocks)
        if 'budget' in spec and cost > _q(spec['budget']):
            errors.append('budget exceeded')
    row = dict(ids=[b['id'] for b in blocks], rails=rails, signals=signals,
               connectivity_only=untyped, pending=pending, errors=errors,
               cost=None if cost is None else float(cost))
    rules = dict(scope='proposed single-mode architecture', source=spec.get('source','user-supplied block model'),
                 groups=groups, parts=props, no_connect=nc)
    if not errors:
        validate_rules(rules)
    return row, rules, cost


def solve(spec, *, check=None):
    """Apply optional additional checks before ranking. The callback returns a list of errors."""
    require(check is None or callable(check), 'check must be a callable')
    _fields(spec, 'requires blocks', 'source reserve_ma min_margin_v budget currency cost_basis')
    _names(spec['requires'], 'requires')
    blocks = spec['blocks']
    require(isinstance(blocks, list), 'blocks must be an array')
    require('source' not in spec or text(spec['source']), 'invalid source')
    ids = set()
    for i,b in enumerate(blocks):
        try:
            _validate_block(b)
            require(b['id'] not in ids, 'duplicate block id')
            ids.add(b['id'])
        except ValueError as e:
            raise ValueError(f'blocks[{i}]: {e}') from e
    _q(spec.get('min_margin_v',0))
    reserve = spec.get('reserve_ma', {})
    require(isinstance(reserve,dict) and all(map(text,reserve)), 'invalid reserve_ma')
    for v in reserve.values():
        _q(v)
    if 'budget' in spec or any('cost' in b for b in blocks):
        _q(spec.get('budget',0))
        require(text(spec.get('currency')) and text(spec.get('cost_basis')),
                'specify one currency and cost_basis for all block prices')
    rows, skipped, unpriced = [], [], []
    best, selected = None, None
    for choice in _combinations(spec, skipped):
        row, rules, cost = _review(spec, choice)
        rows.append(row)
        if check is not None and not row['errors']:
            extra = check(deepcopy(dict(row, blocks=choice, rules=rules)))
            require(isinstance(extra, list) and all(map(text,extra)),
                    'candidate check must return a list of nonempty error messages')
            row['errors'].extend(extra)
        if row['errors']:
            continue
        if cost is None:
            unpriced.append(row['ids'])
        if selected is None or (cost is not None and (best is None or cost < best)):
            best = cost
            selected = dict(row, blocks=choice, rules=rules)
    policy = ('no solution' if selected is None else 'first feasible by input order' if best is None
              else 'lowest supplied total among fully priced feasible combinations')
    return deepcopy(dict(selected=selected, method=policy, comparison=rows, unmet=skipped,
                         currency=spec.get('currency'), cost_basis=spec.get('cost_basis'),
                         unpriced_feasible=unpriced))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('spec', type=Path)
    ap.add_argument('--out', type=Path, help='new JSON file, default stdout')
    args = ap.parse_args()
    try:
        spec, digest = read_json(args.spec)
        report = solve(spec)
        data = json.dumps(dict(input_sha256=digest, **report), ensure_ascii=False, allow_nan=False, indent=2)
        if args.out:
            with args.out.open('x',encoding='utf-8') as stream:
                stream.write(data+'\n')
        else:
            print(data)
        return int(report['selected'] is None)
    except (OSError, ValueError, TypeError, ArithmeticError) as exc:
        print('Stopped:', exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

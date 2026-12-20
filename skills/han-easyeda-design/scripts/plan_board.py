"""Candidate placement and routing for a new, single-sheet board. No editor writes."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

import auto_place
import auto_route
import functional_links as links
from check_schematic import read_json, require
from design_plan import validate, reference_policy, check_copper


def apply_policy(board, config):
    nested = config.get("placement", {})
    require(isinstance(nested, dict), "invalid placement settings")
    if "edge_ports" in nested and "edge_ports" in config:
        require(config["edge_ports"] == nested["edge_ports"], "Conflicting edge_ports settings")
    if "edge_ports" in config or "edge_ports" in nested:
        ports = config.get("edge_ports", nested.get("edge_ports"))
        require("edge_ports" not in board or board["edge_ports"] == ports,
                "Edge port constraints changed after placement")
        board["edge_ports"] = deepcopy(ports)
    else:
        require("edge_ports" not in board, "Missing edge_ports in placement configuration")
    policy = reference_policy(config.get('routing',{}))
    require('reference_check' not in board or board['reference_check'] == policy,
            'Reference check changed after placement. Review the original routing constraints.')
    if policy:
        board['reference_check'] = policy


def placement(intent, config):
    plan = deepcopy(intent)
    config = links.placement_config(plan, config)
    board = plan['pcb']
    require(not board.get('routes') and not board.get('vias') and not board.get('placements'),
            'Expected a fresh design intent. Put fixed components in placement.fixed.')
    apply_policy(board, config)
    auto_place.check_pin_roles(plan, config)
    board['placements'] = auto_place.place(plan, config)
    if 'goals' in plan:
        sketch = auto_place.project(plan,config,board['placements'])
        plan['goal_pad_sizes'] = links.pad_sizes(plan,sketch)
    validate(plan)
    return plan


def _solve(placed, pads, config):
    """Use the same pin-pair constraints during retries and after selection."""
    settings = dict(config['routing'], footprints=config['footprints'], pad_layers=config['pad_layers'])
    if 'goals' not in placed:
        return auto_route.route(placed,pads,settings), {}
    def measure(solution):
        return links.measure(placed,pads,solution['routes'],hints=config['pad_layers'])
    solution = auto_route.route(placed,pads,settings,verify_solution=measure)
    return solution, {'links':measure(solution)}


def trial(placed, config):
    """Only aggregate metrics may leave the prediction stage, never traces."""
    pcb = placed['pcb']
    pads = auto_place.project(placed, config, pcb['placements'])
    solution, checks = _solve(placed,pads,config)
    report = metrics(solution, placed)
    report.update(checks)
    return report


def _variations(intent, config):
    """One change at a time, restricted to explicitly offered choices."""
    yield 'baseline', config
    search = intent.get('goals',{}).get('search',{})
    placement_cfg = {**config.get('placement',{}), **config}
    fixed = placement_cfg.get('fixed',{})
    refs = {p['ref'] for p in intent['parts']}
    rotations = placement_cfg.get('rotations',{})
    for ref in search.get('rotate',[]):
        require(isinstance(ref,str) and ref in refs and ref not in fixed,
                f'cannot vary unknown or fixed part {ref}')
        angles = rotations.get(ref,[0,90,180,270])
        for angle in dict.fromkeys(angles):
            yield f'rotate {ref} {angle}', dict(config, rotations={**rotations,ref:[angle]})
    for pair in search.get('earlier',[]):
        order = list(placement_cfg.get('order',[]))
        require(isinstance(pair,list) and len(pair)==2 and pair[0]!=pair[1]
                and all(r in order and r not in fixed for r in pair),
                f'earlier expects two movable parts in placement.order: {pair}')
        move,anchor = pair
        require(order.index(move)>order.index(anchor),f'{move} already placed before {anchor}')
        order.remove(move)
        order.insert(order.index(anchor),move)
        yield f'{move} before {anchor}', dict(config,order=order)


def select_trial(intent, config):
    """Route candidate predictions and compare the declared functional paths."""
    specs = links.check_spec(intent)
    if 'search' not in intent.get('goals',{}):
        placed = placement(intent,config)
        return placed, trial(placed,config)
    reports, poses, winner, best, baseline = [], {}, None, None, None
    for name,variant in _variations(intent,config):
        try:
            placed = placement(intent,variant)
            if name=='baseline':
                baseline = placed['pcb']['placements']
            key = json.dumps(placed['pcb']['placements'],sort_keys=True)
            if key in poses:
                reports.append(dict(name=name,same_placement_as=poses[key]))
                continue
            poses[key] = name
            result = trial(placed,variant)
        except ValueError as exc:
            reports.append(dict(name=name,rejected=str(exc)))
            continue
        score = math.fsum(s['path_weight']*r['trace_mil'] for s,r in zip(specs,result['links'])
                          if 'path_weight' in s)
        require(math.isfinite(score), 'nonfinite weighted path score')
        total = sum(result['length_mil'].values())
        rank = (score, result['via_count'], total, result['segments'])
        reports.append(dict(name=name,weighted_mil=score,total_mil=total,vias=result['via_count'],
                            segments=result['segments'],links=result['links']))
        if best is None or rank<best:
            winner,best = (name,placed,result),rank
    require(winner is not None,'No valid candidate: '+' | '.join(
        r['name']+' '+r['rejected'] for r in reports if 'rejected' in r))
    name,placed,result = winner
    result.update(selected=name,candidates=reports)
    final = placed['pcb']['placements']
    result['moved_refs'] = {ref:dict(before=baseline.get(ref) if baseline else None,after=pose)
                            for ref,pose in final.items() if not baseline or baseline[ref]!=pose}
    if result['moved_refs']:
        result['review_designators'] = sorted(set(result['moved_refs']) & placed['pcb'].get('designators',{}).keys())
        result['review_labels'] = bool(placed['pcb'].get('labels'))
    return placed,result


def routing(placed, config, measured):
    require(not measured.get('predicted'), 'Read the real layout.json first')
    plan = deepcopy(placed)
    config = links.placement_config(plan,config)
    apply_policy(plan['pcb'], config)
    validate(plan)
    auto_place.check_pin_roles(plan, config)
    check = auto_place.verify_layout(placed, config, measured)
    if 'goals' in placed:
        predicted = auto_place.project(placed,config,placed['pcb']['placements'])
        require(placed.get('goal_pad_sizes') == links.pad_sizes(placed,predicted),
                'Functional pad envelopes changed since placement')
    solution, checks = _solve(placed,measured,config)
    plan['pcb'].update(solution)
    validate(plan)
    check['copper'] = check_copper(plan['pcb'], measured)
    check['metrics'] = metrics(solution, plan)
    check.update(checks)
    return plan, check


def metrics(solution, plan):
    tracks, vias = solution['routes'], solution['vias']
    length = {}
    by_net = {name:dict(paths=0, vias=0, widths_mil=set(), length_mil={}, pour_layers=set())
              for name in plan['rules']['groups']}
    for via in vias:
        by_net[via['net']]['vias'] += 1
    for pour in plan['pcb'].get('pours',[]):
        by_net[pour['net']]['pour_layers'].add(pour['layer'])
    for r in tracks:
        layer = str(r['layer'])
        span = sum(math.dist(a,b) for a,b in zip(r['points'],r['points'][1:]))
        length[layer] = length.get(layer,0.0) + span
        row = by_net[r['net']]
        row['paths'] += 1
        row['widths_mil'].add(r['width'])
        lengths = row['length_mil']
        lengths[layer] = lengths.get(layer,0.0) + span
    for row in by_net.values():
        row['length_mil'] = {k:round(v,3) for k,v in row['length_mil'].items()}
        for field in ('widths_mil','pour_layers'):
            row[field] = sorted(row[field])
    return dict(paths=len(tracks), segments=sum(len(r['points'])-1 for r in tracks),
                length_mil={k:round(v,3) for k,v in length.items()},
                via_count=len(vias), via_nets=sorted(set(v['net'] for v in vias)),by_net=by_net)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('intent',type=Path,help='No placements when placing. Use actual paused plan.json when routing.')
    parser.add_argument('config',type=Path,help='footprints, pad_layers, placement, routing')
    parser.add_argument('--layout',type=Path,help='route the actual paused layout instead of placing')
    parser.add_argument('--trial',action='store_true',help='estimate routability, never write predicted traces')
    parser.add_argument('--goals',type=Path,help='reviewed functional pin pairs and optional candidate search')
    parser.add_argument('--out',type=Path,required=True,help='new JSON plan')
    args=parser.parse_args()
    try:
        plan, digest = read_json(args.intent)
        cfg, cfg_hash = read_json(args.config)
        require(not args.out.exists(), 'Use a new output path')
        report={'input_sha256':digest, 'config_sha256':cfg_hash}
        if args.goals:
            require('goals' not in plan and not args.layout,'Supply goals only once, before placement')
            plan['goals'],report['goals_sha256'] = read_json(args.goals)
        if args.layout:
            require(not args.trial, 'Use --trial only before the layout stage')
            layout, report['layout_sha256'] = read_json(args.layout)
            result, report['measured'] = routing(plan, cfg, layout)
        elif args.trial:
            result,report['prediction_only'] = select_trial(plan,cfg)
        else:
            require('search' not in plan.get('goals',{}),'Use --trial to compare candidate routings')
            result = placement(plan,cfg)
        with args.out.open('x', encoding='utf8') as f:
            json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
        report.update(output=str(args.out), sha256=sha256(args.out.read_bytes()).hexdigest())
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (ValueError,KeyError,TypeError,AttributeError,IndexError,OSError,OverflowError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

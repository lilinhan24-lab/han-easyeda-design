"""Compare the projected schematic and PCB netlists, not routed copper."""
import argparse
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from math import isfinite
from zipfile import BadZipFile
import json
from pathlib import Path

if __package__:
    from .check_schematic import index_netlist, read_json, require, text
else:
    from check_schematic import index_netlist, read_json, require, text


def _electrical(document):
    require(isinstance(document, dict), "pcb: expected netlist object")
    clean, blank = deepcopy(document), []
    parts = clean.get("components")
    require(isinstance(parts, dict), "pcb: missing components")
    for uid, item in parts.items():
        require(isinstance(item, dict), f"pcb/{uid}: invalid component")
        pins = item.get("pinInfoMap")
        if isinstance(pins, dict) and "" in pins:
            pin = pins[""]
            require(isinstance(pin, dict) and pin.get("number", "") == "" and pin.get("net") == ""
                    and all(v == "" for v in pin.values()),
                    f"pcb/{uid}: unnumbered pad has a net or inconsistent fields")
            blank.append(uid)
            del pins[""]
    indexed = index_netlist(clean, allow_no_nets=True)
    return clean, sorted(parts[k]["props"]["Designator"] for k in blank), indexed


def pcb_electrical(document):
    """Separate strictly empty rows, preserving all other data. This does not prove NPTH."""
    return _electrical(document)[:2]


def pcb_index(document):
    _, blank, indexed = _electrical(document)
    return (*indexed, blank)


def _round_npth(pad, label):
    # Only the proven, concentric round-hole representation is handled here.
    hole, land = pad.get("hole"), pad.get("defaultPad")
    require(pad.get("num") == "" and pad.get("netName") == "" and pad.get("plated") is False
            and pad.get("layerId") == 12 and not pad.get("specialPad")
            and pad.get("padType", "NORMAL") == "NORMAL"
            and all(pad.get(k, 0) == 0 for k in ("padOffsetX", "padOffsetY"))
            and isinstance(hole, dict) and hole.get("holeType") == "ROUND"
            and isinstance(land, dict) and land.get("padType") == "ELLIPSE",
            f"{label}: expected unnumbered, netless round NPTH")
    diameter, x, y = hole.get("width"), pad.get("centerX"), pad.get("centerY")
    require(all(type(v) in (int, float) and isfinite(v) for v in
                (diameter, x, y, hole.get("height"), land.get("width"), land.get("height")))
            and diameter > 0 and diameter == hole["height"] == land["width"] == land["height"],
            f"{label}: ambiguous NPTH dimensions or annular copper")
    return (x, y), diameter


def check_mechanical(project, ids, expected, *, pcb=None):
    """Prove declared empty-number NPTH counts against physical PAD_NET and bound pads."""
    if __package__:
        from .check_build import documents, parse
    else:
        from check_build import documents, parse
    require(isinstance(project, bytes) and isinstance(ids, dict)
            and all(text(ids.get(k)) for k in ("pcb", "board", "page", "schematic")),
            "expected EPRO2 bytes and target document IDs")
    require(isinstance(expected, dict) and all(text(k) and type(v) is int and v > 0
                                               for k, v in expected.items()), "invalid NPTH declaration")
    try:
        docs, footprints = documents(project, ids)
        board = docs.get("PCB", {})
        meta = list(board.get("META", {}).values())
        require("BOARD" in docs and len(meta) == 1 and meta[0].get("board") == ids["board"],
                "missing or unbound target PCB")
        require(not board.get("HOLE") and not board.get("PAD"), "unbound PCB hole or pad")
        parts = board.get("COMPONENT")
        require(parts, "no PCB components")
        attrs = {k: dict(v.get("attrs", {})) for k, v in parts.items()}
        seen = set()
        for attr in board.get("ATTR", {}).values():
            field = attr.get("key")
            if field not in ("Designator", "Footprint", "Unique ID"):
                continue
            key = attr["parentId"]
            require(key in attrs and (key, field) not in seen
                    and attrs[key].setdefault(field, attr.get("value")) == attr.get("value"),
                    f"orphan, conflicting or duplicate {field} on {key}")
            seen.add((key, field))

        if pcb is not None:
            require(text(ids.get("project")) and pcb.get("projectId") == ids["project"],
                    "PCB export projectId mismatch")
            exported, pins, _, blank = pcb_index(pcb)
            require(blank == sorted(expected), "exported blank references differ from declarations")

        refs, identities, sources = set(), set(), {}
        for key, item in attrs.items():
            ref, fp, identity = (item.get(k) for k in ("Designator", "Footprint", "Unique ID"))
            require(text(key) and text(ref) and ref not in refs and text(identity)
                    and identity not in identities, f"{key}: missing or reused PCB identity")
            refs.add(ref)
            identities.add(identity)
            source = footprints.get(fp)
            require(text(fp) and source and source.get("PAD") and not source.get("HOLE"),
                    f"{ref}: missing footprint pads or additional HOLE")
            if pcb is not None:
                require(ref in exported and exported[ref].get("Unique ID") == identity
                        and exported[ref].get("Footprint") == fp, f"{ref}: export binding mismatch")
            for local, pad in source["PAD"].items():
                require(text(local) and isinstance(pad, dict), f"{ref}: invalid footprint PAD")
                sources[key, local] = pad

        counts, evidence, centers, endpoints = defaultdict(int), [], set(), {}
        for code, body in board.get("PAD_NET", {}).items():
            link = parse(code)
            require(isinstance(link, list) and len(link) == 4 and link[0] == "PAD_NET",
                    "malformed PAD_NET identity")
            _, key, number, local = link
            require((key, local) in sources, f"orphan or duplicate PAD_NET {code}")
            pad = sources.pop((key, local))
            ref = attrs[key]["Designator"]
            net = body.get("padNet")
            require(number == pad.get("num") and (number == "" or text(number))
                    and (net == "" or text(net)), f"{ref}: PAD_NET number or network mismatch")
            if number:
                require(not (pad.get("hole") and pad.get("plated") is False),
                        f"{ref}.{number}: numbered NPTH requires review")
                label = f"{ref}.{number}"
                require(endpoints.setdefault(label, net) == net, f"{label}: conflicting physical nets")
                continue
            label = f"{ref}/{local}"
            require(ref in expected and net == ""
                    and all(record.get(field, "") == "" for record in (pad, body)
                            for field in ("net", "netName", "padNet")),
                    f"{label}: undeclared or connected blank pad")
            center, diameter = _round_npth(pad, label)
            require((key, center) not in centers, f"{label}: overlapping NPTH centers")
            centers.add((key, center))
            counts[ref] += 1
            evidence.append(dict(ref=ref, component=key, footprint=attrs[key]["Footprint"],
                                 pad=local, center_mil=list(center), diameter_mil=diameter,
                                 number=number, net=net, layer=12, plated=False))
        require(not sources, "missing PAD_NET for bound footprint pad(s)")
        require(counts == expected, f"NPTH counts {dict(counts)} differ from {expected}")
        if pcb is not None:
            require(refs == exported.keys() and endpoints == pins,
                    "exported references or numbered nets differ from physical PAD_NET")
        return dict(status="match", scope="declared component NPTH in EPRO2 only, drill file not checked",
                    project_sha256=sha256(project).hexdigest(), pcb=ids["pcb"], counts=dict(counts),
                    pads=evidence, export_checked=pcb is not None, numbered_endpoints=len(endpoints))
    except (BadZipFile, KeyError, TypeError, AttributeError, IndexError, OverflowError, RuntimeError) as exc:
        raise ValueError(f"invalid mechanical evidence: {exc}") from exc


def check(sch, pcb):
    require(isinstance(sch, dict) and isinstance(pcb, dict), "expected two netlist objects")
    s_id, p_id = sch.get("projectId"), pcb.get("projectId")
    errors, review = [], []
    if text(s_id) and text(p_id):
        require(s_id == p_id, "conflicting projectId, check export batch")
    else:
        review.append(dict(issue="unverified_project", sch=s_id, pcb=p_id))

    sch_parts, sch_pins, _ = index_netlist(sch, allow_no_nets=True)
    pcb_parts, pcb_pins, actual, blank = pcb_index(pcb)
    if blank:
        review.append(dict(issue="unnumbered_empty_pads", refs=blank))
    excluded = {ref for ref in sch_parts.keys() - pcb_parts.keys()
                if sch_parts[ref].get("Convert to PCB") == "no"}
    for ref in sorted(sch_parts.keys() - pcb_parts.keys() - excluded):
        errors.append(dict(issue="missing_part", ref=ref))
    for ref in sorted(pcb_parts.keys() - sch_parts.keys()):
        errors.append(dict(issue="extra_part", ref=ref))

    shared = sch_parts.keys() & pcb_parts.keys()
    for side, parts in (("sch", sch_parts), ("pcb", pcb_parts)):
        uid_map = defaultdict(list)
        for ref, part in parts.items():
            uid = part.get("Unique ID")
            if text(uid):
                uid_map[uid].append(ref)
        for uid, refs in sorted(uid_map.items()):
            if len(refs) > 1:
                review.append(dict(issue="reused_id", side=side, uid=uid, refs=sorted(refs)))
    for ref in sorted(shared):
        if sch_parts[ref].get("Convert to PCB") == "no":
            errors.append(dict(issue="forbidden_transfer", ref=ref))
        for field in ("Unique ID", "Footprint", "Value"):
            a, b = sch_parts[ref].get(field), pcb_parts[ref].get(field)
            if not text(a) or not text(b):
                review.append(dict(issue="unverified_field", ref=ref, field=field, sch=a, pcb=b))
            elif a != b:
                errors.append(dict(issue="field_difference", ref=ref, field=field, sch=a, pcb=b))

    projected = {ep: n for ep, n in sch_pins.items() if ep.split(".")[0] not in excluded}
    common = projected.keys() & pcb_pins.keys()
    empty_refs = shared - {ep.split(".")[0] for ep in common} - set(blank)
    if empty_refs:
        review.append(dict(issue="no_shared_numbered_pins", refs=sorted(empty_refs)))
    if not common:
        review.append(dict(issue="no_comparable_pins"))
    for ep in sorted(projected.keys() - pcb_pins.keys()):
        errors.append(dict(issue="missing_pin", endpoint=ep, sch=projected[ep]))
    for ep in sorted(pcb_pins.keys() - projected.keys()):
        errors.append(dict(issue="extra_pin", endpoint=ep, pcb=pcb_pins[ep]))

    # A name change is isolated only when the complete sets of numbered endpoints match.
    expected = defaultdict(set)
    for ep, net in projected.items():
        if net:
            expected[net].add(ep)
    by_group = {frozenset(pins): net for net, pins in actual.items()}
    renamed = {}
    for net, pins in sorted(expected.items()):
        new = by_group.get(frozenset(pins))
        if new and net != new:
            renamed[net] = new
            review.append(dict(issue="renamed_net", sch=net, pcb=new, endpoints=sorted(pins)))

    forward, reverse = defaultdict(set), defaultdict(set)
    for ep in sorted(common):
        a, b = projected[ep], pcb_pins[ep]
        if bool(a) != bool(b):
            errors.append(dict(issue="connection_state", endpoint=ep, sch=a, pcb=b))
        elif a and b:
            forward[a].add(b)
            reverse[b].add(a)
            if a != b and renamed.get(a) != b:
                errors.append(dict(issue="endpoint_net_difference", endpoint=ep, sch=a, pcb=b))
    for name, peers in sorted(forward.items()):
        if len(peers) > 1:
            errors.append(dict(issue="split_net", sch=name, pcb=sorted(peers)))
    for name, peers in sorted(reverse.items()):
        if len(peers) > 1:
            errors.append(dict(issue="merged_nets", sch=sorted(peers), pcb=name))

    counts = dict(sch_refs=len(sch_parts), pcb_refs=len(pcb_parts), shared_refs=len(shared),
                  sch_numbered=len(sch_pins), projected_numbered=len(projected),
                  pcb_numbered=len(pcb_pins), shared_numbered=len(common),
                  both_unconnected=sum(not projected[e] and not pcb_pins[e] for e in common),
                  projected_nets=len(expected), pcb_nets=len(actual), unnumbered_empty=len(blank))
    return dict(status="different" if errors else "review" if review else "match",
                scope="exported_endpoint_groups_only", counts=counts, differences=errors,
                review=review, sch_only_non_transfer=sorted(excluded), routed_copper_checked=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sch", type=Path, required=True)
    parser.add_argument("--pcb", type=Path, required=True)
    args = parser.parse_args()
    try:
        sch, s_hash = read_json(args.sch)
        pcb, p_hash = read_json(args.pcb)
        result = check(sch, pcb)
        result["sha256"] = dict(sch=s_hash, pcb=p_hash)
    except (OSError, ValueError, RecursionError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "match" else 1


if __name__ == "__main__":
    raise SystemExit(main())

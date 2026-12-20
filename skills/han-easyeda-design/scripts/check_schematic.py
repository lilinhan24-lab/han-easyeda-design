"""Read-only endpoint and property checks on EasyEDA Pro JSON netlists."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

_NOT_SUPPLIED = object()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and value and value == value.strip()


def identifier(value):
    return text(value) and "." not in value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def read_json(path):
    raw = Path(path).read_bytes()
    document = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    return document, sha256(raw).hexdigest()


def validate_rules(rules):
    require(isinstance(rules, dict), "expected a JSON rule object")
    require(set(rules) <= {"scope", "source", "groups", "parts", "no_connect"}, "unknown rule key")
    for key in ("scope", "source"):
        require(text(rules.get(key)), f"missing rule {key}")
    groups = rules.get("groups", {})
    no_connect = rules.get("no_connect", [])
    require(isinstance(no_connect, list), "no_connect must be a list")
    require(isinstance(groups, dict) and (groups or no_connect),
            "expected at least one group or no_connect endpoint")
    claimed = set()

    def claim(owner, endpoint):
        require(text(endpoint) and endpoint.count(".") == 1
                and all(map(identifier, endpoint.split("."))),
                f"{owner}: invalid endpoint {endpoint!r}")
        require(endpoint not in claimed, f"{owner}: repeated endpoint {endpoint}")
        claimed.add(endpoint)

    for name, group in groups.items():
        require(text(name) and isinstance(group, dict), f"invalid group: {name!r}")
        require(set(group) <= {"required", "allow"}, f"{name}: unknown group option")
        required = group.get("required")
        allow = group.get("allow", [])
        require(isinstance(required, list) and len(required) >= 2,
                f"{name}: expected at least two required endpoints")
        require(allow == "*" or isinstance(allow, list), f"{name}: invalid allow")
        for endpoint in required + ([] if allow == "*" else allow):
            claim(name, endpoint)
    for endpoint in no_connect:
        claim("no_connect", endpoint)

    parts = rules.get("parts", {})
    require(isinstance(parts, dict), "invalid parts object")
    for ref, fields in parts.items():
        require(identifier(ref) and isinstance(fields, dict) and fields,
                f"{ref}: empty or invalid property rule")
        for key, expected in fields.items():
            options = expected if isinstance(expected, list) else [expected]
            require(text(key) and options and all(map(text, options)),
                    f"{ref}.{key}: expected a string or list of nonempty strings")


def index_netlist(document, *, allow_no_nets=False):
    components = document.get("components") if isinstance(document, dict) else None
    require(isinstance(components, dict) and components, "missing or empty components")
    parts, pins, members = {}, {}, defaultdict(set)
    for uid, component in components.items():
        require(isinstance(component, dict), f"{uid}: invalid component")
        props = component.get("props")
        require(isinstance(props, dict), f"{uid}: missing props")
        ref = props.get("Designator")
        require(identifier(ref) and ref not in parts, f"{uid}: missing or duplicate ref {ref!r}")
        parts[ref] = props
        pinmap = component.get("pinInfoMap")
        require(isinstance(pinmap, dict), f"{ref}: missing pinInfoMap")
        for number, pin in pinmap.items():
            label = f"{ref}.{number}"
            require(identifier(number) and isinstance(pin, dict), f"{label}: invalid pin")
            require(pin.get("number", number) == number, f"{label}: pin number mismatch")
            net = pin.get("net")
            require(net == "" or text(net), f"{label}: missing or invalid net field")
            pins[label] = net
            if net:
                members[net].add(label)
    require(members or allow_no_nets, "no connected pins in netlist")
    return parts, pins, members


def pin_coverage(pins, members, groups, no_connect):
    """Count direct pin assertions, not incidental group membership or value checks."""
    required = {ep for group in groups.values() for ep in group["required"]}
    optional = {ep for group in groups.values() if group.get("allow") != "*"
                for ep in group.get("allow", [])}
    asserted = required.union(no_connect)
    remaining = {ep: pins[ep] for ep in sorted(pins.keys() - asserted)}
    return {
        "listed": len(pins),
        "required": len(required),
        "no_connect": len(no_connect),
        "asserted_present": len(asserted.intersection(pins)),
        "missing_asserted": sorted(asserted.difference(pins)),
        "unasserted_count": len(remaining),
        "unasserted": remaining,
        "optional_present": sorted(optional.intersection(pins)),
        "unasserted_singletons": [ep for ep, net in remaining.items()
                                  if net and len(members[net]) == 1],
    }


def readback_pins(receipt, project):
    """Read CLI pins, inspectSch, sheetProgress or inspectSheetSet without trusting the netlist."""
    require(isinstance(receipt, dict) and receipt, "missing or invalid pin readback")
    if "pages" in receipt:
        sheets = receipt["pages"]
        require("pins" not in receipt and isinstance(sheets, list) and sheets,
                "expected a nonempty sheet list without top-level pins")
    elif "pins" in receipt:
        sheets = [receipt]
    else:
        sheets = [{"pins": receipt}]
    owners, refs, pages = {}, set(), set()
    identity = None
    for sheet in sheets:
        require(isinstance(sheet, dict) and isinstance(sheet.get("pins"), dict),
                "missing readback pin map")
        page = sheet.get("page")
        local = None
        if "pages" in receipt or any(k in sheet for k in ("page", "placements", "board", "project")):
            require(text(page) and page not in pages, f"missing or duplicate readback page {page!r}")
            pages.add(page)
            pair = (sheet.get("project"), sheet.get("board"))
            require(all(map(text, pair)) and (identity is None or pair == identity),
                    f"{page}: missing or mixed readback project/board")
            require(not project or pair[0] == project, f"{page}: netlist and readback project mismatch")
            identity = pair
            parts = sheet.get("placements")
            require(isinstance(parts, list) and all(isinstance(p, dict) for p in parts),
                    f"{page}: invalid readback placements")
            local = [p.get("ref") for p in parts]
        elif "refs" in sheet:
            local = sheet["refs"]
            require(isinstance(local, list), "invalid readback refs")
        if local is not None:
            for ref in local:
                require(identifier(ref) and ref not in refs, f"{page}: invalid or duplicate ref {ref!r}")
                refs.add(ref)
            local = set(local)
        for ep, xy in sheet["pins"].items():
            require(text(ep) and ep.count(".") == 1 and all(map(identifier, ep.split(".")))
                    and ep not in owners and (local is None or ep.split(".")[0] in local),
                    f"{page}: invalid, duplicate or misplaced pin {ep!r}")
            require(isinstance(xy, list) and len(xy) == 2
                    and all(type(v) is int or (type(v) is float and isfinite(v)) for v in xy),
                    f"{page}: invalid pin coordinates for {ep}")
            owners[ep] = page
    if "partCount" in receipt:
        require(type(receipt["partCount"]) is int and receipt["partCount"] == len(refs),
                "partCount disagrees with readback placements")
    require(owners, "empty pin readback")
    return owners


def check(document, rules, *, pin_inventory=_NOT_SUPPLIED):
    """Different named groups must never share a physical net, even on open groups."""
    validate_rules(rules)
    groups = rules.get("groups", {})
    no_connect = rules.get("no_connect", [])
    parts, pins, members = index_netlist(document, allow_no_nets=not groups)
    results = []
    owners = defaultdict(set)
    for name, group in groups.items():
        for endpoint in group["required"]:
            if pins.get(endpoint):
                owners[pins[endpoint]].add(name)

    for name, group in groups.items():
        expected = group["required"]
        observed = {pin: pins.get(pin) for pin in expected}
        nets = {net for net in observed.values() if net}
        errors = {}
        missing = [pin for pin, net in observed.items() if not net]
        if missing:
            errors["missing_or_unconnected"] = missing
        if len(nets) > 1:
            errors["split"] = sorted(nets)
        shared = {net: sorted(owners[net] - {name}) for net in sorted(nets)
                  if len(owners[net]) > 1}
        if shared:
            errors["merged_with"] = shared
        allow = group.get("allow", [])
        if allow != "*":
            # A named tap can be absent or floating. An open group elsewhere
            # must not hide that tap being wired to a different net.
            wrong = {ep: pins[ep] for ep in allow if pins.get(ep) and pins[ep] not in nets}
            if wrong:
                errors["optional_net_mismatch"] = wrong
            extra = {net: sorted(members[net].difference(expected, allow))
                     for net in sorted(nets)}
            if any(extra.values()):
                errors["unexpected_endpoints"] = {n: v for n, v in extra.items() if v}
        results.append({"group": name, "observed": observed, "errors": errors})

    for endpoint in no_connect:
        net = pins.get(endpoint)
        errors = {}
        if net is None:
            errors["missing_pin"] = endpoint
        elif net:
            peers = sorted(members[net] - {endpoint})
            if peers:
                errors["connected_to"] = peers
            else:
                errors["single_pin_net_review"] = net
        results.append({"no_connect": endpoint, "observed": net, "errors": errors})

    for ref, fields in rules.get("parts", {}).items():
        for field, expected in fields.items():
            actual = parts.get(ref, {}).get(field)
            choices = expected if isinstance(expected, list) else [expected]
            errors = {} if actual in choices else {"expected": expected}
            results.append({"ref": ref, "field": field, "observed": actual, "errors": errors})
    coverage = pin_coverage(pins, members, groups, no_connect)
    if pin_inventory is not _NOT_SUPPLIED:
        pin_pages = readback_pins(pin_inventory, document.get("projectId"))
        # Check both directions. A pin absent from both the rules and export would
        # otherwise give perfect coverage. Explicit optional taps have known scope.
        missing = pin_pages.keys() - pins.keys()
        unknown = set(coverage["unasserted"]) - set(coverage["optional_present"])
        differences = {"missing_in_netlist": sorted(missing),
                       "missing_in_readback": sorted(pins.keys() - pin_pages.keys()),
                       "unclassified": sorted(unknown & pin_pages.keys())}
        results.append({"pin_inventory": len(pin_pages),
                        "missing_in_netlist_pages": {ep: pin_pages[ep] for ep in sorted(missing) if pin_pages[ep]},
                        "errors": {k: v for k, v in differences.items() if v}})
    failed = sum(bool(item["errors"]) for item in results)
    return {"scope": rules["scope"], "source": rules["source"],
            "status": "fail" if failed else "pass", "checked": len(results),
            "failed": failed, "checks": results,
            "coverage": coverage}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--netlist", required=True, type=Path)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--pin-readback", type=Path,
                        help="Check all exported pins against independent CLI pin readback and explicit intent")
    args = parser.parse_args()
    try:
        document, netlist_hash = read_json(args.netlist)
        rules, rules_hash = read_json(args.rules)
        if args.pin_readback:
            receipt, digest = read_json(args.pin_readback)
            result = check(document, rules, pin_inventory=receipt)
            result["pin_readback_sha256"] = digest
        else:
            result = check(document, rules)
        result.update(netlist_sha256=netlist_hash, rules_sha256=rules_hash)
    except (OSError, ValueError, RecursionError) as error:
        print(json.dumps({"status": "invalid", "error": str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

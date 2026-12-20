"""Review explicitly identified, directly connected DC supplies on a schematic export."""

import argparse
from decimal import Decimal
import json
from math import isfinite
import re

if __package__:
    from .check_schematic import identifier, index_netlist, read_json, require, text, validate_rules
else:
    from check_schematic import identifier, index_netlist, read_json, require, text, validate_rules


def _validate(rules):
    require(isinstance(rules, dict) and set(rules) == {"scope", "source", "rails"},
            "expected scope, source and rails")
    require(isinstance(rules["rails"], dict), "expected a rails object")
    groups = {}
    for name, rail in rules["rails"].items():
        require(isinstance(rail, dict) and set(rail) <= {"sources", "loads", "other"}
                and isinstance(rail.get("other", []), list), f"{name}: invalid rail")
        required = list(rail.get("other", []))
        for role in ("sources", "loads"):
            ports = rail.get(role)
            require(isinstance(ports, dict) and ports, f"{name}: missing {role}")
            required.extend(ports)
            for ep, spec in ports.items():
                require(isinstance(spec, dict) and set(spec) <=
                        {"field", "window_v", "basis", "device", "return"}, f"{ep}: invalid port")
                if "return" in spec:
                    ret = spec["return"]
                    require(text(ret) and ret.count(".") == 1 and all(map(identifier, ret.split("."))),
                            f"{ep}: invalid return endpoint")
                if "field" in spec:
                    require(text(spec["field"]), f"{ep}: invalid field")
                if "window_v" in spec:
                    v = spec["window_v"]
                    require(isinstance(v, list) and len(v) == 2 and
                            all(type(x) in (int, float) and isfinite(x) for x in v) and v[0] < v[1],
                            f"{ep}: expected distinct lower and upper operating limits in V")
                    require(text(spec.get("basis")) and text(spec.get("device")),
                            f"{ep}: operating window needs basis and expected DeviceName")
                else:
                    require("field" in spec and not {"device", "basis"}.intersection(spec),
                            f"{ep}: expected a field or a documented operating window")
        groups[name] = {"required": required}
    # The schematic checker rejects malformed and multiply claimed endpoints across all rails.
    validate_rules(dict(scope=rules["scope"], source=rules["source"], groups=groups))


def _declaration(value):
    """Only parse explicit V or mV. A singleton remains nominal, even if repeated."""
    if not isinstance(value, str):
        return None
    items = re.split("[~～]", value)
    if len(items) > 2:
        return None
    numbers = []
    for item in items:
        match = re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*(m?V)", item.strip())
        if not match:
            return None
        n = Decimal(match[1] + ("e-3" if match[2] == "mV" else ""))
        if not isfinite(n):
            return None
        numbers.append(n)
    if numbers[0] <= numbers[-1]:
        return numbers[0], numbers[-1]


def _port(ep, spec, parts, pins, errors, review):
    props = parts.get(ep.split(".")[0], {})
    item = dict(spec, net=pins.get(ep), observed_device=props.get("DeviceName"))
    declared = None
    if "field" in spec:
        item["raw"] = props.get(spec["field"])
        declared = _declaration(item["raw"])
        if declared is None:
            review.append(f"{ep}: missing_or_ambiguous_field")
    if "window_v" in spec:
        limits = tuple(Decimal(str(v)) for v in spec["window_v"])
        if item["observed_device"] != spec["device"]:
            errors.append(f"{ep}: device_mismatch")
            limits = None
        elif declared and (declared[1] < limits[0] or limits[1] < declared[0]):
            errors.append(f"{ep}: field_conflicts_with_window")
            limits = None
        elif declared and declared[0] < declared[1] and not (
                declared[0] <= limits[0] and limits[1] <= declared[1]):
            review.append(f"{ep}: window_extends_beyond_field")
    else:
        limits = declared
        if declared:
            review.append(f"{ep}: library_only")
    ret = spec.get("return")
    if ret is None:
        review.append(f"{ep}: return_unverified")
    else:
        item["return_net"] = pins.get(ret)
        if not pins.get(ret):
            errors.append(f"{ret}: missing_or_unconnected_return")
            limits = None
        elif pins[ret] == pins.get(ep):
            errors.append(f"{ep}: short_to_return")
            limits = None
    return item, limits


def _compare(source, load, a, b):
    if not a or not b or b[0] == b[1]:
        return "review", "missing_range"
    if a[1] < b[0] or b[1] < a[0]:
        return "fail", "disjoint_voltage"
    guaranteed = "window_v" in source and "window_v" in load
    if a[0] < b[0] or a[1] > b[1]:
        return ("fail" if guaranteed else "review"), "outside_window"
    if a[0] == b[0] or a[1] == b[1]:
        return "review", "zero_margin"
    if not guaranteed:
        return "review", "library_only"
    if not source.get("return_net") or not load.get("return_net"):
        return "review", "return_unverified"
    return "pass", "within_window"


def check(document, rules):
    _validate(rules)
    parts, pins, members = index_netlist(document, allow_no_nets=True)
    rails = rules["rails"]
    all_sources = {ep for rail in rails.values() for ep in rail["sources"]}
    checks = {}
    for name, rail in rails.items():
        errors, review, limits = [], [], {}
        row = checks[name] = dict(errors=errors, review=review, comparisons=[])
        for role in ("sources", "loads"):
            row[role] = {}
            for ep, spec in rail[role].items():
                row[role][ep], limits[ep] = _port(ep, spec, parts, pins, errors, review)

        observed = {ep: pins.get(ep) for ep in [*rail["sources"], *rail["loads"], *rail.get("other", [])]}
        row["observed"] = observed
        errors.extend(f"{ep}: missing_or_unconnected" for ep, net in observed.items() if not net)
        nets = set(filter(None, observed.values()))
        if len(nets) > 1:
            errors.append("split_rail")
        row["unclassified"] = {net: sorted(members[net] - observed.keys()) for net in sorted(nets)}
        if any(row["unclassified"].values()):
            review.append("unclassified_endpoints")
        for net in sorted(nets):
            sources = all_sources & members[net]
            if sources - rail["sources"].keys():
                errors.append(f"{net}: merged_rails")
            if len(sources) > 1:
                review.append(f"{net}: multiple_sources {sorted(sources)}")
                continue
            if not sources or not sources.issubset(rail["sources"]):
                continue
            src, = sources
            source = row["sources"][src]
            for ep, load in row["loads"].items():
                if load["net"] != net:
                    continue
                if (source.get("return_net") and load.get("return_net")
                        and source["return_net"] != load["return_net"]):
                    errors.append(f"{src} -> {ep}: different_returns")
                    continue
                status, reason = _compare(source, load, limits[src], limits[ep])
                row["comparisons"].append(dict(source=src, load=ep, status=status, reason=reason))
                if status != "pass":
                    (errors if status == "fail" else review).append(f"{src} -> {ep}: {reason}")
        row["status"] = "fail" if errors else "review" if review else "pass"
    states = {r["status"] for r in checks.values()}
    return dict(scope=rules["scope"], source=rules["source"], rails=checks,
                status="fail" if "fail" in states else "review" if "review" in states else "pass")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--netlist", required=True)
    parser.add_argument("--rules", required=True)
    args = parser.parse_args()
    try:
        document, netlist_hash = read_json(args.netlist)
        rules, rules_hash = read_json(args.rules)
        result = check(document, rules)
        result.update(netlist_sha256=netlist_hash, rules_sha256=rules_hash)
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, OverflowError, RecursionError) as error:
        print(json.dumps(dict(status="invalid", error=str(error))))
        return 2
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

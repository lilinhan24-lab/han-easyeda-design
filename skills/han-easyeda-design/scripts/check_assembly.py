"""Read-only variant check for grouped per-board BOM and placement exports."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from math import isfinite
from zipfile import BadZipFile

if __package__:
    from .check_land_pattern import read_pcb
    from .check_schematic import read_json, require, text
else:
    from check_land_pattern import read_pcb
    from check_schematic import read_json, require, text


def manifest(plan):
    require(isinstance(plan, dict) and set(plan) == {"scope", "source", "groups"},
            "plan requires scope, source and groups")
    require(text(plan["scope"]) and text(plan["source"]), "missing scope or source")
    groups = plan["groups"]
    require(isinstance(groups, list) and groups, "expected nonempty groups")
    entries = {}
    for n, row in enumerate(groups, 1):
        require(isinstance(row, dict) and {"refs", "include"} <= row.keys()
                <= {"refs", "include", "manufacturer", "mpn"}, f"group {n}: invalid keys")
        mode = row["include"]
        require(mode in ("both", "bom", "cpl", "dnp", "mechanical"), f"group {n}: invalid include")
        for key in ("manufacturer", "mpn"):
            if key in row:
                require(mode in ("both", "bom") and text(row[key]), f"group {n}: invalid {key}")
        refs = row["refs"]
        require(isinstance(refs, list) and refs, f"group {n}: expected references")
        for ref in refs:
            require(text(ref) and "," not in ref and ref not in entries,
                    f"group {n}: blank, grouped or duplicate reference {ref!r}")
            entries[ref] = row
    return entries


def table(raw, kind, *, with_headers=False):
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    data = raw.decode(encoding)
    require(data.strip() and "\x00" not in data, f"{kind}: empty or unsupported encoding")
    delimiter = "\t" if "\t" in data.splitlines()[0] else ","
    reader = csv.reader(StringIO(data, newline=""), delimiter=delimiter, strict=True)
    headers = next(reader)
    required = {"Designator", "Quantity"} if kind == "bom" else {"Designator", "Mid X", "Mid Y"}
    require(required <= set(headers) and len(headers) == len(set(headers)) and all(map(text, headers)),
            f"{kind}: missing {sorted(required-set(headers))}, blank or duplicate header")
    records = []
    for fields in reader:
        n = reader.line_num
        require(len(fields) == len(headers), f"{kind} line {n}: column count mismatch")
        records.append((n, dict(zip(headers, (v.strip() for v in fields)))))
    return (headers, records) if with_headers else records


NUMBER = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(mm|mil)?", re.I)
SIDES = {"t": 1, "top": 1, "b": 2, "bottom": 2}


def coordinate(value, unit):
    m = NUMBER.fullmatch(value)
    if not m or not isfinite(number := float(m[1])):
        return None
    suffix = m[2].lower() if m[2] else unit
    return number * (0.0254 if suffix == "mil" else 1) if suffix else None


def placement_check(row, loc, body, tolerance, unit, errors, review, offsets):
    # Mid is a placement centroid, Ref is a footprint anchor. They may differ.
    for axis in ("Mid X", "Mid Y"):
        if coordinate(row[axis], "mm") is None:
            errors.append(dict(loc, issue="invalid_coordinate", field=axis, actual=row[axis]))
    layer = SIDES.get(row.get("Layer", "").lower())
    if "Layer" in row and layer is None:
        review.append(dict(loc, issue="unknown_layer", actual=row["Layer"]))
    rotation = row.get("Rotation", "").removesuffix("°").strip()
    try:
        angle = float(rotation)
    except ValueError:
        angle = None
    if "Rotation" in row and (angle is None or not isfinite(angle)):
        errors.append(dict(loc, issue="invalid_rotation", actual=rotation))
        angle = None
    elif angle is not None and abs(angle) > 360:
        review.append(dict(loc, issue="unusual_rotation", actual=angle))
    if body is None:
        return
    expected_layer = body["layerId"]
    require(type(expected_layer) is int and expected_layer in (1, 2), "invalid PCB side")
    require(all(type(body[k]) in (int, float) and isfinite(body[k]) for k in ("x", "y", "angle")),
            "invalid PCB pose")
    if layer is not None and layer != expected_layer:
        errors.append(dict(loc, issue="layer", expected=expected_layer, actual=layer))
    if expected_layer == 2:
        review.append(dict(loc, issue="bottom_transform_unverified"))
    elif angle is not None and abs((angle - body["angle"] + 180) % 360 - 180) > 1e-6:
        errors.append(dict(loc, issue="rotation", expected=body["angle"], actual=angle))
    for axis in ("X", "Y"):
        key = "Ref " + axis
        if key not in row:
            continue
        actual = coordinate(row[key], unit)
        mid = coordinate(row["Mid " + axis], unit)
        if actual is not None and mid is not None and abs(mid - actual) > tolerance + 1e-10:
            offsets.append(dict(loc, axis=axis, mid_mm=mid, ref_mm=actual))
        expected = body[axis.lower()] * .0254
        if actual is None:
            review.append(dict(loc, issue="invalid_ref_or_unit", field=key, actual=row[key]))
        elif abs(expected - actual) > tolerance + 1e-10:
            errors.append(dict(loc, issue="anchor", field=key, expected_mm=expected, actual_mm=actual))


def populated(row, loc, errors, review):
    flags = {}
    for key in ("DNP", "Mounted"):
        if key not in row:
            continue
        value = row[key].casefold()
        if value in ("1", "y", "yes", "true", key.casefold()):
            flags[key] = key == "Mounted"
        elif value in ("0", "n", "no", "false"):
            flags[key] = key != "Mounted"
        else:
            review.append(dict(loc, issue="unknown_mount_flag", field=key, actual=row[key]))
    if len(set(flags.values())) > 1:
        errors.append(dict(loc, issue="contradictory_mount_flags", fields=flags))
        return None
    return next(iter(flags.values()), None)


def check(plan, bom, cpl, *, project=None, pcb_id=None, tol_mm=.0005, unit=None):
    require(type(tol_mm) in (int, float) and isfinite(tol_mm) and tol_mm >= 0, "invalid tolerance in mm")
    require(unit in (None, "mm", "mil"), "invalid bare coordinate unit")
    require(project is not None or pcb_id is None, "--pcb-id requires --project")
    placements, binding = {}, None
    if project is not None:
        binding, placements, _ = read_pcb(project, pcb_id)
    entries = manifest(plan)
    errors, review, counts, indexed = [], [], {}, {}
    headers, offsets = {}, []
    if project is not None and placements.keys() - entries.keys():
        review.append(dict(issue="outside_manifest", refs=sorted(placements.keys() - entries.keys())))
    for kind, raw in (("bom", bom), ("cpl", cpl)):
        expected = {ref for ref, row in entries.items() if row["include"] in (kind, "both")}
        headers[kind], rows = table(raw, kind, with_headers=True)
        if kind == "cpl" and project is not None and expected:
            missing = {"Layer", "Rotation", "Ref X", "Ref Y"} - set(headers[kind])
            if missing:
                review.append(dict(file=kind, issue="missing_pose_columns", fields=sorted(missing)))
        seen = defaultdict(list)
        indexed[kind] = {}
        for n, row in rows:
            loc = {"file": kind, "line": n}
            refs = [r.strip() for r in row["Designator"].split(",")]
            require(all(refs) and (kind == "bom" or len(refs) == 1), f"{kind} line {n}: invalid designator")
            mounted = populated(row, dict(loc, refs=refs), errors, review)
            if kind == "bom":
                require(re.fullmatch("[0-9]+", row["Quantity"]), f"bom line {n}: invalid quantity")
                if int(row["Quantity"]) != len(refs):
                    errors.append(dict(loc, issue="quantity", refs=refs, quantity=int(row["Quantity"])))
                missing = [k for k in ("Manufacturer", "Manufacturer Part") if not row.get(k)]
                if missing:
                    review.append(dict(loc, issue="missing_identity", fields=missing, refs=refs))
            for ref in refs:
                seen[ref].append(n)
                indexed[kind].setdefault(ref, (n, row))
                spec = entries.get(ref, {})
                if kind == "cpl":
                    if project is not None and ref not in placements:
                        errors.append(dict(loc, issue="not_in_pcb", ref=ref))
                    placement_check(row, dict(loc, ref=ref), placements.get(ref, (None, None))[1],
                                    tol_mm, unit, errors, review, offsets)
                if mounted is False and ref in expected:
                    target = review if spec["include"] == "bom" else errors
                    target.append(dict(loc, issue="marked_not_mounted", ref=ref))
                if ref not in expected:
                    errors.append(dict(loc, issue="extra", ref=ref, include=spec.get("include", "unlisted")))
                elif kind == "bom":
                    for key, field in (("mpn", "Manufacturer Part"), ("manufacturer", "Manufacturer")):
                        if key in spec and row.get(field) and row[field] != spec[key]:
                            errors.append(dict(loc, issue="identity", ref=ref, field=field,
                                               expected=spec[key], actual=row[field]))
        for ref in sorted(expected - seen.keys()):
            errors.append(dict(file=kind, issue="missing", ref=ref))
        for ref, lines in seen.items():
            if len(lines) > 1:
                errors.append(dict(file=kind, issue="duplicate", ref=ref, lines=lines))
        counts[kind] = dict(rows=len(rows), distinct=len(seen), expected=len(expected))

    common = set(headers["bom"]) & set(headers["cpl"])
    unavailable = {field: [k for k in headers if field not in headers[k]]
                   for field in ("Footprint", "Value") if field not in common}
    for ref in sorted(indexed["bom"].keys() & indexed["cpl"].keys()):
        bn, b = indexed["bom"][ref]
        cn, c = indexed["cpl"][ref]
        for field in ("Footprint", "Value"):
            if field in common and b[field] != c[field]:
                review.append(dict(issue="compare_fields", ref=ref, field=field, bom_line=bn,
                                   cpl_line=cn, bom=b.get(field), cpl=c.get(field)))
    return dict(scope=plan["scope"], source=plan["source"], counts=counts, errors=errors,
                review=review, status="fail" if errors else "pending" if review else "pass",
                missing_comparison_columns=unavailable,
                mount_columns={k: [f for f in ("DNP", "Mounted") if f in h] for k, h in headers.items()},
                placement=dict(pcb=binding, requested=project is not None, tolerance_mm=tol_mm,
                               bare_unit=unit, mid_ref_offsets=offsets,
                               scope=("Ref anchor, side and top rotation only, not machine setup"
                                      if project is not None else "field syntax only")),
                production_release=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("plan", "bom", "cpl"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--project", type=Path, help="same-batch .epro2 placement reference")
    parser.add_argument("--pcb-id", help="PCB document UUID, required for multi-PCB packages")
    parser.add_argument("--tol-mm", type=float, default=.0005, help="allowed Ref axis rounding in mm")
    parser.add_argument("--unit", choices=("mm", "mil"), help="unit for bare Ref and Mid values")
    args = parser.parse_args()
    try:
        plan, digest = read_json(args.plan)
        bom, cpl = args.bom.read_bytes(), args.cpl.read_bytes()
        project = args.project.read_bytes() if args.project else None
        result = check(plan, bom, cpl, project=project, pcb_id=args.pcb_id,
                       tol_mm=args.tol_mm, unit=args.unit)
        result["sha256"] = dict(plan=digest, bom=sha256(bom).hexdigest(), cpl=sha256(cpl).hexdigest())
        if project is not None:
            result["sha256"]["project"] = sha256(project).hexdigest()
    except (OSError, ValueError, csv.Error, BadZipFile, KeyError, TypeError, AttributeError,
            RuntimeError, OverflowError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

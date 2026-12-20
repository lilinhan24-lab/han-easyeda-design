"""Compare verified top-side SMD land requirements with .efoo or a component in .epro2."""
import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import zipfile

if __package__:
    from .check_schematic import read_json, require, text, unique_object
else:
    from check_schematic import read_json, require, text, unique_object

EXPANSIONS = {"topSolderExpansion", "topPasteExpansion"}
FIELDS = {"centerX", "centerY", "defaultPad"}


def read_pcb(raw, pcb_id=None):
    """Read the selected PCB's own identities without imposing SCH or role constraints."""
    require(pcb_id is None or text(pcb_id), "invalid PCB UUID")
    with zipfile.ZipFile(BytesIO(raw)) as z:
        members = [x for x in z.infolist() if x.filename.lower().endswith(".epru")]
        require(len(members) == 1, "expected one EPRU member")
        document = z.read(members[0])
    parts, attrs, matches = {}, {}, []
    selected = False
    for line in document.decode("utf-8-sig").splitlines():
        if not line.strip():
            continue
        h, sep, b = line.partition("||")
        require(sep, "invalid project record")
        head = json.loads(h, object_pairs_hook=unique_object)
        kind = head["type"]
        if kind == "DOCHEAD":
            doc = json.loads(b.removesuffix("|"), object_pairs_hook=unique_object)
            selected = doc["docType"] == "PCB" and (pcb_id is None or doc["uuid"] == pcb_id)
            if selected:
                require(not matches and text(doc["uuid"]), "ambiguous PCB, specify --pcb-id")
                matches.append(doc["uuid"])
        elif selected and kind in ("COMPONENT", "ATTR"):
            item = json.loads(b.removesuffix("|"), object_pairs_hook=unique_object)
            if kind == "COMPONENT":
                uid = head.get("id")
                require(text(uid) and uid not in parts, f"invalid or duplicate component {uid}")
                parts[uid] = item
            elif item.get("key") in ("Designator", "Unique ID", "Footprint"):
                field, parent = item["key"], item["parentId"]
                values = attrs.setdefault(parent, {})
                require(field not in values, f"{parent}: duplicate {field}")
                values[field] = item.get("value")
    require(matches and parts, "no selected PCB or empty PCB")
    require(all(k in parts for k, v in attrs.items() if "Designator" in v), "orphan Designator")
    indexed, identities = {}, set()
    for uid, body in parts.items():
        values, embedded = attrs.get(uid, {}), body.get("attrs", {})
        require(isinstance(embedded, dict), f"invalid component attributes {uid}")
        for field in ("Designator", "Unique ID", "Footprint"):
            if field in embedded:
                require(values.setdefault(field, embedded[field]) == embedded[field],
                        f"{uid}: conflicting {field}")
        ref, identity = values.get("Designator"), values.get("Unique ID")
        require(text(ref) and ref not in indexed, f"{uid}: missing/duplicate PCB designator {ref}")
        require(text(identity) and identity not in identities, f"{ref}: missing/duplicate Unique ID")
        identities.add(identity)
        indexed[ref] = (values.get("Footprint"), body)
    return matches[0], indexed, document


def pads_from_source(raw, ref=None, pcb_id=None):
    return _bound_pads(raw, ref, pcb_id)[1:]


def _bound_pads(raw, ref, pcb_id):
    if ref is not None:
        pcb_id, parts, raw = read_pcb(raw, pcb_id)
        require(text(ref) and ref in parts, f"missing PCB designator {ref}")
        fp = parts[ref][0]
        require(text(fp), f"{ref}: missing PCB footprint binding")
    else:
        require(pcb_id is None, "--pcb-id requires a project and --ref")
        fp = None
    active, matches, pads = False, [], {}
    for row in raw.decode("utf-8-sig").splitlines():
        if not row.strip():
            continue
        h, sep, b = row.partition("||")
        require(sep, "invalid source record")
        t = json.loads(h, object_pairs_hook=unique_object)["type"]
        if t == "DOCHEAD":
            d = json.loads(b.removesuffix("|"), object_pairs_hook=unique_object)
            # Standalone footprint editor exports can be tagged PCB.
            active = (d["docType"] == "FOOTPRINT" and d["uuid"] == fp if ref
                      else d["docType"] in ("FOOTPRINT", "PCB"))
            if active:
                matches.append(d["uuid"])
        elif active and t == "PAD":
            pad = json.loads(b.removesuffix("|"), object_pairs_hook=unique_object)
            num = pad.get("num")
            require(text(num) and num not in pads, "needs unique numbered pads, no mechanical holes")
            require(pad["layerId"] == 1 and not pad.get("hole") and not pad.get("specialPad")
                    and all(pad.get(k, 0) == 0 for k in ("padOffsetX", "padOffsetY")),
                    f"{num}: expected unshifted top SMD pad")
            pads[num] = pad
    require(len(matches) == 1 and text(matches[0]) and pads, "ambiguous or empty footprint")
    return pcb_id, matches[0], pads


def finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def compare(expected, actual, tolerance):
    require(finite(tolerance) and tolerance >= 0, "invalid tolerance in mil")
    require(isinstance(expected, dict) and expected and all(map(text, expected)), "empty expected lands")
    diffs = []
    for num, want in expected.items():
        require(isinstance(want, dict) and FIELDS <= want.keys() <= FIELDS | EXPANSIONS | {"padAngle"},
                f"{num}: invalid pad specification")
        shape = want["defaultPad"]
        require(isinstance(shape, dict) and shape.get("padType") == "RECT"
                and set(shape) <= {"padType", "width", "height", "radius"}
                and shape.get("radius", 0) == 0, f"{num}: only plain rectangular pads supported")
        dimensions = {k: want[k] for k in ("centerX", "centerY")}
        dimensions.update({k: want[k] for k in EXPANSIONS if k in want})
        dimensions.update({k: shape[k] for k in ("width", "height")})
        angle = want.get("padAngle", 0)
        require(all(map(finite, dimensions.values())) and min(shape["width"], shape["height"]) > 0
                and finite(angle), f"{num}: invalid pad dimensions")
        if num not in actual:
            continue
        got = actual[num]
        land = got["defaultPad"]
        require(isinstance(land, dict), f"{num}: invalid actual pad")
        def delta(key, a, b):
            diffs.append({"number": num, "field": key, "expected": a, "actual": b})
        if land.get("padType") != "RECT" or land.get("radius", 0) != 0:
            delta("shape", shape, land)
        # Omitted angle uses the same zero convention as check_build. Null is not zero.
        actual_angle = got.get("padAngle", 0)
        if not finite(actual_angle) or (actual_angle - angle) % 360:
            delta("padAngle", angle, actual_angle)
        for key, value in sorted(dimensions.items()):
            v = (land if key in ("width", "height") else got).get(key)
            if not finite(v) or abs(v-value) > tolerance:
                delta(key, value, v)
    return {"status": "review" if diffs or expected.keys() != actual.keys() else "match",
            "expected": len(expected), "found": len(actual), "tolerance_mil": tolerance,
            "angle_defaulted_zero": sorted(k for k, v in actual.items() if "padAngle" not in v),
            "missing": sorted(expected.keys()-actual.keys()), "extra": sorted(actual.keys()-expected.keys()),
            "by_field": dict(Counter(row["field"] for row in diffs)), "differences": diffs,
            "scope": "local top rectangular SMD pads and specified expansion fields only; verify Gerber separately"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path)
    ap.add_argument("--expected", type=Path, required=True)
    ap.add_argument("--ref", help="required for .epro2, omit for .efoo")
    ap.add_argument("--pcb-id", help="PCB document UUID, required for multi-PCB packages")
    ap.add_argument("--tol-mil", type=float, required=True, help="serialization allowance in mil")
    args = ap.parse_args()
    try:
        raw = args.source.read_bytes()
        archive = zipfile.is_zipfile(BytesIO(raw))
        require((archive and text(args.ref)) or
                (not archive and args.source.suffix.lower() == ".efoo" and args.ref is None),
                "provide --ref for project packages, only .efoo can be checked standalone")
        selected, fp, pads = _bound_pads(raw, args.ref, args.pcb_id)
        expected, digest = read_json(args.expected)
        result = compare(expected, pads, args.tol_mil)
        result.update(footprint=fp, ref=args.ref, pcb=selected,
                      source_sha256=sha256(raw).hexdigest(), expected_sha256=digest)
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, RuntimeError,
            AttributeError, OverflowError, StopIteration) as error:
        print(json.dumps({"status": "invalid", "error": str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "match" else 1


if __name__ == "__main__":
    raise SystemExit(main())

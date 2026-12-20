"""Read-only grid audit on EDA Pro .esch pages or one .epro2 snapshot."""
import argparse
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
from pathlib import Path
import zipfile

if __package__:
    from .check_schematic import require, text, unique_object, read_json
else:
    from check_schematic import require, text, unique_object, read_json


def finite(value):
    return type(value) in (int, float) and isfinite(value)


def grid_spec(step, origin):
    require(finite(step) and step > 0, "grid step must be finite and positive")
    require(isinstance(origin, (tuple, list)) and len(origin) == 2 and all(map(finite, origin)),
            "expected grid origin [x, y]")
    return step, tuple(origin)


def on_grid(point, grid):
    step, origin = grid
    require(len(point) == 2 and all(map(finite, point)), "invalid schematic coordinates")
    for value, offset in zip(point, origin):
        ratio = (value - offset) / step
        require(isfinite(ratio) and abs(ratio) < 2**52, "unresolvable grid step")
        if abs(ratio - round(ratio)) > 1e-8:
            return False
    return True


def scan_pins(readback, pages, anchors, grid):
    """Match CLI sheetProgress/inspectSheetSet to stored anchors, then check supplied pins."""
    require(isinstance(readback, dict), "expected CLI sheet readback")
    sheets = readback.get("pages", [readback])
    require(isinstance(sheets, list) and sheets and all(isinstance(s, dict) for s in sheets),
            "expected CLI sheet list")
    for field in ("project", "board"):
        if any(field in s for s in sheets):
            require(text(sheets[0].get(field)) and all(s.get(field) == sheets[0][field] for s in sheets),
                    f"mixed or missing readback {field}")
    checked, refs, reported, issues = 0, set(), set(), []
    for sheet in sheets:
        page = sheet["page"]
        require(page in pages and page not in reported, f"wrong or repeated readback page {page}")
        reported.add(page)
        parts, pins = sheet["placements"], sheet["pins"]
        require(isinstance(parts, list) and isinstance(pins, dict), f"{page}: invalid placements/pins")
        local_refs, ids = set(), set()
        for part in parts:
            ref, uid, x, y = (part[k] for k in ("ref", "id", "x", "y"))
            require(text(ref) and ref not in refs and text(uid) and uid not in ids,
                    f"{page}: missing or repeated part {ref}/{uid}")
            require(finite(x) and finite(y) and anchors.get((page, uid)) == (x, -y),
                    f"{page}/{ref}: component ID or readback anchor differs from source")
            refs.add(ref)
            local_refs.add(ref)
            ids.add(uid)
        require(pins or not parts, f"{page}: no pin coordinates supplied for placed parts")
        pages[page]["pins_checked"] = len(pins)
        for name, point in sorted(pins.items()):
            ref, sep, number = name.rpartition(".")
            require(sep and text(number) and ref in local_refs and isinstance(point, list)
                    and len(point) == 2 and all(map(finite, point)), f"{page}: invalid pin {name}")
            # The editor reports Y upward. The file's Y axis points downward.
            stored = (point[0], -point[1])
            if not on_grid(stored, grid):
                issues.append({"page": page, "pin": name, "point": stored})
            checked += 1
    require(reported == pages.keys() and checked, "incomplete page set or empty pin readback")
    if "partCount" in readback:
        require(type(readback["partCount"]) is int and readback["partCount"] == len(refs),
                "readback part count mismatch")
    return checked, issues


def scan(sources, step, origin=(0, 0), drc=None, *, pin_readback=None):
    grid = grid_spec(step, origin)
    pages, issues, seen, wire_groups = {}, defaultdict(set), set(), set()
    tombstones, anchors = set(), {}
    for name, content in sources:
        page = None
        before = len(pages)
        for row in content.splitlines():
            if not row.strip():
                continue
            head, sep, raw = row.partition("||")
            h = json.loads(head, object_pairs_hook=unique_object)
            require(sep and isinstance(h, dict), "invalid record in " + name)
            kind, uid = h["type"], h.get("id")
            if kind == "DOCHEAD":
                doc = json.loads(raw.removesuffix("|"), object_pairs_hook=unique_object)
                page = doc["uuid"] if doc["docType"] == "SCH_PAGE" else None
                if page is not None:
                    require(text(page) and page not in pages, f"duplicate or missing page {page}")
                    pages[page] = {"components": 0, "wire_segments": 0, "file": name}
                continue
            if page is None or kind not in ("WIRE", "LINE", "COMPONENT"):
                continue
            key = (page, kind, uid)
            require(text(uid) and key not in seen and key not in tombstones,
                    f"invalid or duplicate {kind} {uid}")
            # Standalone ticketed deletion in exported snapshots. Never infer
            # ordering for a stream containing two records with the same key.
            if raw == "|" and type(h.get("ticket")) is int:
                tombstones.add(key)
                continue
            seen.add(key)
            a = json.loads(raw.removesuffix("|"), object_pairs_hook=unique_object)
            require(isinstance(a, dict), f"invalid {kind} {uid}")
            if kind == "COMPONENT":
                pages[page]["components"] += 1
                points = [(a["x"], a["y"])]
                anchors[page, uid] = points[0]
            elif kind == "LINE" and text(a.get("lineGroup")):
                pages[page]["wire_segments"] += 1
                uid, kind = a["lineGroup"], "WIRE"
                wire_groups.add((page, kind, uid))
                points = [(a[p + "X"], a[p + "Y"]) for p in ("start", "end")]
            else:
                continue
            for point in points:
                if not on_grid(point, grid):
                    issues[page, kind, uid].add(point)
        require(len(pages) > before, f"no schematic pages in {name}")
    require(pages and any(v["components"] or v["wire_segments"] for v in pages.values()),
            "nothing to check")
    require(wire_groups.issubset(seen), f"unknown wire groups: {sorted(wire_groups - seen)[:4]}")
    require(all(t != "WIRE" or (p, t, u) in wire_groups for p, t, u in seen),
            "wire without a supported line group")
    rows = [{"page": p, "kind": k, "id": u, "points": sorted(v)}
            for (p, k, u), v in sorted(issues.items())]
    unchecked = ["net flags/ports", "junctions", "no-connect markers", "pin inventory completeness"]
    pins_checked, pin_issues = 0, []
    if pin_readback is None:
        unchecked.append("pin coordinates")
    else:
        pins_checked, pin_issues = scan_pins(pin_readback, pages, anchors, grid)
    result = {"step": step, "origin": origin, "pages": pages, "unchecked": unchecked,
              "ignored_tombstones": len(tombstones), "pins_checked": pins_checked,
              "pin_issues": pin_issues, "status": "off_grid" if rows or pin_issues else "on_grid",
              "count": len(rows), "issues": rows}
    if drc is not None:
        require(isinstance(drc, list), "expected SCH DRC list")
        native = set()
        for finding in drc:
            if finding["rule"] != "NETOBJECTONGRID":
                continue
            require(finding["primitives"], "empty grid DRC record")
            for obj in finding["primitives"]:
                pair = (obj["sheet"], obj["primitiveId"])
                require(all(map(text, pair)), "invalid DRC object")
                native.add(pair)
        actual = {(p, u) for p, _, u in issues}
        result.update(drc_only=sorted(native - actual), scan_only=sorted(actual - native))
        if actual != native:
            result["status"] = "review"
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sources", type=Path, nargs="+")
    ap.add_argument("--step", required=True, type=float, help="actual schematic grid step, editor units")
    ap.add_argument("--origin", nargs=2, type=float, default=[0, 0], help="stored file coordinates")
    ap.add_argument("--drc", type=Path, help="optional SCH DRC list for these same sheets")
    ap.add_argument("--pin-readback", type=Path, help="optional sheetProgress or inspectSheetSet JSON")
    args = ap.parse_args()
    try:
        sources, hashes = [], {}
        for path in args.sources:
            raw = path.read_bytes()
            hashes[str(path)] = sha256(raw).hexdigest()
            if zipfile.is_zipfile(BytesIO(raw)):
                with zipfile.ZipFile(BytesIO(raw)) as z:
                    entries = [e for e in z.infolist() if e.filename.lower().endswith(".epru")]
                    require(len(entries) == 1, "expected one EPRU per archive")
                    raw = z.read(entries[0])
            sources.append((path.name, raw.decode("utf-8-sig")))
        drc = None
        if args.drc:
            drc, hashes["drc"] = read_json(args.drc)
            require(isinstance(drc, list), "expected SCH DRC list")
        readback = None
        if args.pin_readback:
            readback, hashes["pin_readback"] = read_json(args.pin_readback)
            require(isinstance(readback, dict), "expected a CLI sheet readback object")
        result = scan(sources, args.step, args.origin, drc, pin_readback=readback)
        result["sha256"] = hashes
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, OverflowError, RuntimeError, AttributeError) as error:
        print(json.dumps({"status": "invalid", "error": str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "on_grid" else 1


if __name__ == "__main__":
    raise SystemExit(main())

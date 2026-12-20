"""Compare a component role register with the union of two exported netlists."""

import argparse
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

if __package__:
    from .check_schematic import read_json, require, text, unique_object
else:
    from check_schematic import read_json, require, text, unique_object


def inventory(document, side):
    require(isinstance(document, dict), f"{side}: expected a netlist object")
    parts = document.get("components")
    require(isinstance(parts, dict) and parts, f"{side}: missing or empty components")
    result = {}
    for uid, item in parts.items():
        props = item.get("props") if isinstance(item, dict) else None
        require(isinstance(props, dict), f"{side}/{uid}: missing props")
        ref = props.get("Designator")
        require(text(ref), f"{side}/{uid}: missing or blank Designator")
        require(ref not in result, f"{side}: duplicate Designator {ref}")
        result[ref] = props
    return result


def source_objects(raw):
    """Read a single-board EPRU with one or more pages in memory, scoped by document and parent."""
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        members = [f for f in archive.infolist() if f.filename.lower().endswith(".epru")]
        require(len(members) == 1, "expected one EPRU member")
        lines = archive.read(members[0]).decode("utf-8-sig").splitlines()
    docs, symbols, components = {}, {}, {}
    attrs = defaultdict(dict)
    pages, owners = set(), {}
    kind = uid = None
    for line in lines:
        if not line.strip():
            continue
        header, sep, content = line.partition("||")
        head = json.loads(header, object_pairs_hook=unique_object)
        require(sep and isinstance(head, dict), "invalid EPRU header")
        item = head.get("type")
        # Only consume records from relevant documents. CONFIG can end with an empty META.
        if not (item == "DOCHEAD" or (kind in ("SYMBOL", "SCH", "PCB", "SCH_PAGE") and item == "META" and content.removesuffix("|"))
                or (kind in ("SCH_PAGE", "PCB") and item in ("COMPONENT", "ATTR"))):
            continue
        body = json.loads(content.removesuffix("|"), object_pairs_hook=unique_object)
        require(isinstance(body, dict), "invalid project record")
        if item == "DOCHEAD":
            kind, uid = body.get("docType"), body.get("uuid")
            if kind == "SCH_PAGE":
                require(text(uid) and uid not in pages, "missing or duplicate page UUID")
                pages.add(uid)
            elif kind in ("BOARD", "SCH", "PCB"):
                require(text(uid) and kind not in docs, f"missing ID or multiple {kind} documents")
                docs[kind] = uid
        elif item == "META":
            if kind == "SYMBOL":
                symbols[uid] = body.get("docType")
            else:
                require((kind, uid) not in owners, f"duplicate META for {kind}/{uid}")
                owners[kind, uid] = body.get("schematic" if kind == "SCH_PAGE" else "board")
        elif item == "COMPONENT":
            key = (kind, uid, head.get("id"))
            require(text(key[2]) and key not in components, f"invalid component {key}")
            data = body.get("attrs", {})
            require(isinstance(data, dict), f"{key}: invalid attrs")
            components[key] = data
        elif body.get("key") in {"Designator", "Convert to PCB", "Unique ID", "Device",
                                "Footprint", "Value", "Symbol", "Manufacturer Part"}:
            key = (kind, uid, body.get("parentId"))
            field = body["key"]
            require(field not in attrs[key], f"{key}: duplicate {field}")
            attrs[key][field] = body.get("value")
    require(len(docs) == 3 and pages, "incomplete single-board project")
    for side in ("SCH", "PCB"):
        require(owners.get((side, docs[side])) == docs["BOARD"], f"wrong board for {side}")
    require(all(owners.get(("SCH_PAGE", page)) == docs["SCH"] for page in pages),
            "missing or wrong schematic parent for page")
    docs["SCH_PAGE"] = sorted(pages) if len(pages) > 1 else next(iter(pages))
    require(all(k in components for k, p in attrs.items() if "Designator" in p),
            "orphan Designator attribute")
    sides = {"SCH_PAGE": {}, "PCB": {}}
    flags = []
    for key, data in components.items():
        side, document, parent = key
        fields = attrs[key]
        ref = fields.get("Designator")
        # A drawing frame has no part designator. Never exclude an anonymous part
        # merely because its Designator is missing.
        if (side == "SCH_PAGE" and ref is None and symbols.get(fields.get("Symbol")) == 20
                and not fields.get("Unique ID") and not data.get("Unique ID")
                and fields.get("Convert to PCB") in (None, "no")):
            continue
        if (side == "SCH_PAGE" and text(ref) and ref.startswith("#PWR")
                and symbols.get(fields.get("Symbol")) == 18 and "Convert to PCB" not in fields):
            flags.append(ref)
            continue
        require(text(ref), f"{key}: missing designator")
        require(ref not in sides[side],
                f"{key}: repeated designator {ref}, verify unit mapping before review")
        identity = fields.get("Unique ID", data.get("Unique ID"))
        require(text(identity) and data.get("Unique ID", identity) == identity,
                f"{key}/{ref}: missing or conflicting Unique ID")
        sides[side][ref] = {**fields, "Unique ID": identity, "parentId": parent, "document": document}
    return docs, sides, sorted(flags)


def check_board_list(boards, docs, project_id):
    require(isinstance(boards, list) and len(boards) == 1, "expected one board")
    board = boards[0]
    sch = board["schematic"]
    pages = sch["page"]
    require(isinstance(pages, list) and pages, "missing board pages")
    found = [p["uuid"] for p in pages]
    expected = docs["SCH_PAGE"]
    require(docs["BOARD"] == board["uuid"] and docs["SCH"] == sch["uuid"]
            and docs["PCB"] == board["pcb"]["uuid"]
            and sorted(found) == (expected if isinstance(expected, list) else [expected]),
            "board list and project UUIDs differ")
    require(all(p.get("parentSchematicUuid", sch["uuid"]) == sch["uuid"] for p in pages),
            "wrong page owner in board list")
    require(all(obj["parentProjectUuid"] == project_id for obj in (board, sch, board["pcb"])),
            "board list projectId mismatch")


def reconcile(sch_refs, pcb_refs, source):
    docs, sides, flags = source
    for kind, rows in sides.items():
        require(len({a["Unique ID"] for a in rows.values()}) == len(rows),
                f"{kind}: repeated source Unique ID")
    for side, refs in (("SCH_PAGE", sch_refs), ("PCB", pcb_refs)):
        for ref, props in refs.items():
            actual = sides[side].get(ref, {})
            field = "Footprint"
            if side == "SCH_PAGE":
                # A blank Value is valid for a connector/IC only with independent MPN evidence.
                missing = (None, "")
                field = ("Manufacturer Part" if props.get("Value") in missing
                         and actual.get("Value") in missing else "Value")
                mpn = props.get("Manufacturer Part")
                source_mpn = actual.get("Manufacturer Part")
                if mpn not in missing or source_mpn not in missing:
                    require(text(mpn) and mpn == source_mpn,
                            f"{side}/{ref}: project and export differ on Manufacturer Part")
            for field in ("Unique ID", "Device", field):
                require(text(props.get(field)) and props[field] == actual.get(field),
                        f"{side}/{ref}: project and export differ on {field}")
            if "Convert to PCB" in actual:
                require(actual["Convert to PCB"] == props.get("Convert to PCB"),
                        f"{side}/{ref}: conflicting Convert to PCB")
    for ref in sch_refs.keys() & pcb_refs.keys():
        require(sch_refs[ref]["Unique ID"] == pcb_refs[ref]["Unique ID"],
                f"{ref}: paired Unique ID mismatch")
    require(sides["PCB"].keys() == pcb_refs.keys(), "project and PCB export inventories differ")
    added = {}
    for ref in sorted(sides["SCH_PAGE"].keys() - sch_refs.keys()):
        obj = sides["SCH_PAGE"][ref]
        require(obj.get("Convert to PCB") == "no" and ref not in pcb_refs,
                f"{ref}: missing from schematic export without confirmed non-transfer")
        added[ref] = {k: obj[k] for k in ("parentId", "Unique ID", "Convert to PCB")}
    pages = docs["SCH_PAGE"]
    page_counts = dict.fromkeys(pages if isinstance(pages, list) else [pages], 0)
    for obj in sides["SCH_PAGE"].values():
        page_counts[obj["document"]] += 1
    report = {"documents": docs, "page_counts": page_counts, "sch_exported": len(sch_refs), "pcb_exported": len(pcb_refs),
              "sch_added": len(added), "source_only": added, "power_symbols": flags}
    sch_refs.update(added)
    report["sch_only"] = sorted(sch_refs.keys() - pcb_refs.keys())
    report["pcb_only"] = sorted(pcb_refs.keys() - sch_refs.keys())
    report["transfer_differences"] = {
        ref: props.get("Convert to PCB", "unknown") for ref, props in sch_refs.items()
        if (ref not in pcb_refs and props.get("Convert to PCB") != "no")
        or (ref in pcb_refs and props.get("Convert to PCB") == "no")}
    return report


def check_roles(schematic, pcb, register, source=None):
    sch_refs = inventory(schematic, "sch")
    pcb_refs = inventory(pcb, "pcb")
    if "projectId" in schematic or "projectId" in pcb:
        require(text(schematic.get("projectId")) and schematic["projectId"] == pcb.get("projectId"),
                "missing or different projectId, verify the paired exports")
    project = {}
    if source is not None:
        require(text(schematic.get("projectId")), "paired projectId required in project mode")
        project["project"] = reconcile(sch_refs, pcb_refs, source)
    observed = sch_refs.keys() | pcb_refs.keys()
    require(isinstance(register, dict) and set(register) == {"scope", "entries"},
            "role register requires scope and entries")
    require(text(register["scope"]), "missing register scope")
    entries = register["entries"]
    require(isinstance(entries, list) and entries, "missing or empty entries")

    rows = defaultdict(list)
    pending, mismatch = [], []
    fields = {"role", "targets", "basis", "layout", "verify", "location", "status"}
    for number, entry in enumerate(entries, 1):
        label = f"entry {number}"
        require(isinstance(entry, dict), f"{label}: expected an object")
        require(set(entry) <= fields | {"refs", "reason"}, f"{label}: unknown field")
        for key in sorted(fields):
            require(text(entry.get(key)), f"{label}: missing or blank {key}")
        refs = entry.get("refs")
        require(isinstance(refs, list) and refs and all(map(text, refs)), f"{label}: invalid refs")
        require(entry["location"] in ("sch", "pcb", "both"), f"{label}: invalid location")
        require(entry["status"] in ("recorded", "pending"), f"{label}: invalid status")
        if entry["status"] == "pending":
            require(text(entry.get("reason")), f"{label}: pending needs a reason")
            pending.append({"entry": number, "refs": refs, "reason": entry["reason"]})
        else:
            require("reason" not in entry, f"{label}: reason requires pending status")
        for ref in refs:
            rows[ref].append(number)
            if ref not in observed:
                continue
            location = "both" if ref in sch_refs and ref in pcb_refs else (
                "sch" if ref in sch_refs else "pcb")
            if entry["location"] != location:
                mismatch.append({"ref": ref, "entry": number, "expected": entry["location"],
                                 "observed": location})

    missing = sorted(observed - rows.keys())
    extra = sorted(rows.keys() - observed)
    duplicate = {ref: indices for ref, indices in rows.items() if len(indices) > 1}
    # This comparison describes an export discrepancy, not its electrical cause.
    transfer = {ref: props["Convert to PCB"] for ref, props in sch_refs.items()
                if props.get("Convert to PCB") in ("yes", "no")
                and (props["Convert to PCB"] == "yes") != (ref in pcb_refs)}
    status = "recorded"
    if pending or transfer:
        status = "pending"
    if missing or extra or duplicate or mismatch:
        status = "fail"
    return {
        **project,
        "status": status, "scope": register["scope"], "bom_checked": False,
        "counts": {"sch": len(sch_refs), "pcb": len(pcb_refs), "union": len(observed),
                   "listed": len(observed & rows.keys()), "entries": len(entries),
                   "pending_refs": len({r for group in pending for r in group["refs"]})},
        "sch_only": sorted(sch_refs.keys() - pcb_refs.keys()),
        "pcb_only": sorted(pcb_refs.keys() - sch_refs.keys()),
        "missing": missing, "extra": extra, "duplicate_rows": duplicate,
        "location_mismatch": mismatch, "transfer_differences": transfer, "pending": pending,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sch", "pcb"):
        parser.add_argument("--" + name, type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--roles", type=Path)
    mode.add_argument("--inventory-only", action="store_true", help="check inventories only, no role sign-off")
    parser.add_argument("--project", type=Path, help="paired single-board .epro2")
    parser.add_argument("--boards", type=Path, help="board list for the same project")
    args = parser.parse_args()
    try:
        schematic, sch_hash = read_json(args.sch)
        pcb, pcb_hash = read_json(args.pcb)
        hashes = {"sch": sch_hash, "pcb": pcb_hash}
        if args.roles:
            roles, hashes["roles"] = read_json(args.roles)
        source = None
        require(not args.boards or args.project, "--boards needs --project")
        if args.project:
            raw = args.project.read_bytes()
            hashes["project"] = sha256(raw).hexdigest()
            source = source_objects(raw)
            # This EPRU format stores document UUIDs, not the projectId in the exports.
            boards_file = args.boards or args.project.with_name(args.project.stem + "s.json")
            if args.boards or (args.project.stem.endswith("board") and boards_file.is_file()):
                boards, hashes["boards"] = read_json(boards_file)
                check_board_list(boards, source[0], schematic["projectId"])
        if args.inventory_only:
            require(source is not None, "--inventory-only needs --project")
            require(text(schematic.get("projectId")) and schematic["projectId"] == pcb.get("projectId"),
                    "missing or different projectId")
            report = reconcile(inventory(schematic, "sch"), inventory(pcb, "pcb"), source)
            pending = report["pcb_only"] or report["transfer_differences"]
            result = {"status": "review" if pending else "inventory_checked", "project": report,
                      "roles_checked": False, "pin_transfer_checked": False}
        else:
            result = check_roles(schematic, pcb, roles, source)
        if source:
            result["project"]["board_list_checked"] = "boards" in hashes
        result["sha256"] = hashes
    except (OSError, ValueError, RecursionError, zipfile.BadZipFile, KeyError, TypeError,
            IndexError, RuntimeError) as error:
        print(json.dumps({"status": "invalid", "error": str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["status"] in ("recorded", "inventory_checked") else 1


if __name__ == "__main__":
    raise SystemExit(main())

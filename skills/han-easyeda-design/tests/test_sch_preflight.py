"""Synthetic fixtures for the Pro page, land-pattern and layout preflights."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_land_pattern as land
import check_roles as roles
from check_sch_grid import scan
from design_plan import validate
from plan_board import apply_policy


def row(t, i, **attrs):
    return json.dumps(dict(type=t, id=i)) + "||" + json.dumps(attrs) + "|\n"


def doc(t, uid):
    return row("DOCHEAD", "", docType=t, uuid=uid)


def archive(second="U2", parent="s", frame_type=20):
    source = doc("SYMBOL", "frame") + row("META", "META", docType=frame_type)
    source += doc("BOARD", "b") + doc("SCH", "s") + row("META", "META", board="b")
    for page, ref in (("p1", "U1"), ("p2", second)):
        source += doc("SCH_PAGE", page) + row("META", "META", schematic=parent)
        source += row("COMPONENT", "border") + row("ATTR", "q", parentId="border", key="Symbol", value="frame")
        source += row("COMPONENT", "same-local-id")
        fields = {"Designator": ref, "Device": "dev", "Unique ID": ref, "Manufacturer Part": "X"}
        for k, v in fields.items():
            source += row("ATTR", k, parentId="same-local-id", key=k, value=v)
    source += doc("PCB", "pc") + row("META", "META", board="b")
    for ref in ["U1", "U2"]:
        source += row("COMPONENT", ref, attrs={"Unique ID": ref})
        for k, v in {"Designator": ref, "Device": "dev", "Footprint": "fp"}.items():
            source += row("ATTR", ref+k, parentId=ref, key=k, value=v)
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("test.epru", source)
    return stream.getvalue()


class Pages(unittest.TestCase):
    def setUp(self):
        self.src = roles.source_objects(archive())
        self.props = {r: {"Unique ID": r, "Device": "dev", "Manufacturer Part": "X",
                          "Footprint": "fp"} for r in ("U1", "U2")}

    def test_parent_scope_includes_page_and_board(self):
        report = roles.reconcile(self.props, self.props, self.src)
        self.assertEqual(report["page_counts"], {"p1": 1, "p2": 1})
        meta = {"parentProjectUuid": "project"}
        pages = [{"uuid": "p2"}, {"uuid": "p1"}]
        b = dict(meta, uuid="b", pcb=dict(meta, uuid="pc"), schematic=dict(meta, uuid="s", page=pages))
        roles.check_board_list([b], self.src[0], "project")
        pages[0]["uuid"] = "p1"
        with self.assertRaises(ValueError):
            roles.check_board_list([b], self.src[0], "project")

    def test_bad_sheet_frame_or_duplicate(self):
        for kw in ({"second": "U1"}, {"parent": "other"}, {"frame_type": 2}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                roles.source_objects(archive(**kw))

    def test_blank_value_requires_identity(self):
        for fields in ({"Manufacturer Part": ""}, {"Manufacturer Part": "Y"}, {"Value": "10k"}):
            sch = deepcopy(self.props)
            sch["U1"].update(fields)
            with self.assertRaises(ValueError):
                roles.reconcile(sch, self.props, self.src)

    def test_missing_transfer_is_named(self):
        del self.src[1]["PCB"]["U2"]
        report = roles.reconcile(self.props, {"U1": self.props["U1"]}, self.src)
        self.assertEqual(report["sch_only"], ["U2"])
        self.assertIn("U2", report["transfer_differences"])

    def test_source_only_must_not_reuse_uid(self):
        items = self.src[1]["SCH_PAGE"]
        items["X"] = {**items["U1"], "Convert to PCB": "no"}
        with self.assertRaisesRegex(ValueError, "repeated source"):
            roles.reconcile(self.props, self.props, self.src)


class Geometry(unittest.TestCase):
    def test_empty_ticket_record_is_not_live_geometry(self):
        page = doc("SCH_PAGE", "s")
        wire = row("WIRE", "w")
        line = row("LINE", "e", lineGroup="w", startX=0, startY=5, endX=5, endY=5)
        deleted = '{"type":"LINE","ticket":545,"id":"gone","firstTicket":501}|||\n'
        result = scan([("s", page + deleted + wire + line)], 5)
        self.assertEqual((result["status"], result["ignored_tombstones"]), ("on_grid", 1))
        self.assertEqual(result["pages"]["s"]["wire_segments"], 1)
        self.assertEqual(result["pins_checked"], 0)
        self.assertIn("pin coordinates", result["unchecked"])
        for bad in (deleted, wire + deleted, deleted + wire + line.replace('"e"', '"gone"'),
                    wire + line + deleted.replace('"LINE"', '"WIRE"').replace('"gone"', '"w"'),
                    wire + line + deleted.replace('"ticket":545,', ''),
                    wire + line + deleted.replace('|||', '||')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                scan([("s", page + bad)], 5)

    def test_deleted_wire_cannot_satisfy_a_live_line(self):
        sheet = doc("SCH_PAGE", "s") + '{"type":"WIRE","ticket":5,"id":"w"}|||\n'
        sheet += row("LINE", "e", lineGroup="w", startX=0, startY=5, endX=5, endY=5)
        with self.assertRaisesRegex(ValueError, "unknown wire"):
            scan([("s", sheet)], 5)

    def test_readback_finds_off_grid_pin_despite_valid_anchor(self):
        sheet = doc("SCH_PAGE", "s") + row("COMPONENT", "id", x=1, y=-2)
        readback = {"page": "s", "placements": [{"id": "id", "ref": "U1", "x": 1, "y": 2}],
                    "pins": {"U1.1": [6, 7], "U1.2": [11, 8]}}
        result = scan([("s", sheet)], 5, (1, -2), drc=[], pin_readback=readback)
        self.assertEqual(result["status"], "off_grid")
        self.assertEqual((result["count"], result["pins_checked"]), (0, 2))
        self.assertEqual(result["pin_issues"], [{"page": "s", "pin": "U1.2", "point": (11, -8)}])
        self.assertEqual((result["drc_only"], result["scan_only"]), ([], []))
        readback["pins"]["U1.2"][1] = 12
        other = {"page": "t", "placements": [{"id": "id", "ref": "U2", "x": 1, "y": 2}],
                 "pins": {"U2.1": [6, 7]}}
        sheets = [("s", sheet), ("t", sheet.replace('"s"', '"t"'))]
        result = scan(sheets, 5, (1, -2), pin_readback={"pages": [other, readback], "partCount": 2})
        self.assertEqual((result["status"], result["pins_checked"]), ("on_grid", 3))
        with self.assertRaises(ValueError):
            scan(sheets, 5, (1, -2), pin_readback=readback)
        for bad in ({"pages": [other, readback], "partCount": 3},
                    {"pages": [dict(other, board="other"), dict(readback, board="board")]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                scan(sheets, 5, (1, -2), pin_readback=bad)
        for bad in ({"page": "t"}, {"pages": [readback, readback]}, {"pins": {}},
                    {"pins": {"U1.1": [6, True]}}, {"pins": {"U2.1": [6, 7]}},
                    {"placements": [{"id": "id", "ref": "U1", "x": 1, "y": -2}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                scan([("s", sheet)], 5, (1, -2), pin_readback={**readback, **bad})

    def test_grid_counts_objects_not_segments_or_text(self):
        sheet = doc("SCH_PAGE", "s") + row("COMPONENT", "r", x=-3.5, y=5)
        sheet += row("ATTR", "a", x=3, y=4) + row("WIRE", "w")
        lines = "".join(row("LINE", str(x), lineGroup="w", startX=x, startY=0, endX=x+5, endY=0)
                        for x in (1, 6))
        drc = [{"rule": "NETOBJECTONGRID", "primitives": [{"sheet": "s", "primitiveId": u}]}
               for u in ("r", "w")]
        r = scan([("s", sheet+lines)], 5, drc=drc)
        self.assertEqual((r["count"], r["drc_only"], r["scan_only"]), (2, [], []))
        self.assertEqual(scan([("s", sheet+lines)], 5, drc=[])["status"], "review")
        self.assertEqual(scan([("s", sheet+lines)], .5)["status"], "on_grid")
        with self.assertRaisesRegex(ValueError, "unknown wire"):
            scan([("s", sheet+lines.replace('"w"', '"unbound"'))], .5)
        with self.assertRaises(ValueError):
            scan([("s", sheet)], 0)

    def test_orphan_label_and_trunk_with_real_branch(self):
        plan = json.loads((ROOT/"assets/rc-demo.json").read_text("utf-8-sig"))
        plan["wires"][0]["label"] = True
        plan["wires"].insert(0, {"net":"VIN", "points":[[320,370],[330,370]]})
        with self.assertRaisesRegex(ValueError, "no pin"):
            validate(plan)
        plan["wires"][1] = {"net":"VIN", "branch":True, "points":[[330,370], "J1.1", "R1.1"]}
        validate(plan)

    def test_grid_preflight_at_anchors_and_junctions(self):
        plan = json.loads((ROOT/"assets/rc-demo.json").read_text("utf-8-sig"))
        plan["sch_grid"] = {"step": 5}
        validate(plan)
        for name, key in (("parts", "x"), ("wires", None)):
            bad = deepcopy(plan)
            if key:
                bad[name][0][key] -= 1
            else:
                bad[name][1]["points"][1][0] += 1
            with self.assertRaisesRegex(ValueError, "off schematic grid"):
                validate(bad)

    def test_port_cannot_disappear_between_pause_and_routing(self):
        plan = json.loads((ROOT/"assets/rc-demo.json").read_text("utf-8-sig"))
        cfg = {"placement": {"edge_ports": {"J1": dict(outward=[0,-1], edge="left",
                                                        opening=[0,-120], max_inset=10)}}}
        apply_policy(plan["pcb"], cfg)
        validate(plan)
        with self.assertRaisesRegex(ValueError, "Missing edge_ports"):
            apply_policy(plan["pcb"], {})
        cfg["placement"]["edge_ports"]["J1"]["edge"] = "right"
        with self.assertRaisesRegex(ValueError, "constraints changed"):
            apply_policy(plan["pcb"], cfg)
        plan["pcb"]["placements"]["J1"][2] = 90
        with self.assertRaisesRegex(ValueError, "does not face"):
            validate(plan)

    def test_paste_defaults_and_changed_copper(self):
        shape = dict(padType="RECT", width=12, height=50)
        spec = {"1": dict(centerX=0, centerY=2, defaultPad=shape, topPasteExpansion=-1)}
        data = dict(num="1", layerId=1, padAngle=0, **spec["1"])
        fp = doc("PCB", "f") + row("PAD", "p", **data)
        _, pads = land.pads_from_source(fp.encode())
        self.assertEqual(land.compare(spec, pads, 0)["status"], "match")
        pads["1"]["topPasteExpansion"] = None
        self.assertEqual(land.compare(spec, pads, .001)["by_field"], {"topPasteExpansion": 1})
        pads["1"]["defaultPad"]["width"] = 8
        self.assertIn("width", land.compare(spec, pads, .001)["by_field"])
        with self.assertRaises(ValueError):
            land.pads_from_source((fp+row("PAD", "p2", **data)).encode())
        with self.assertRaises(ValueError):
            land.compare(spec, pads, -1)


if __name__ == "__main__":
    unittest.main()

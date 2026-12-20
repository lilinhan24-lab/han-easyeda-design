"""Read-only transfer regression. Pass --recheck to use locally archived exports."""
import argparse
from copy import deepcopy
from io import BytesIO
import json
from zipfile import ZipFile
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_transfer import check, check_mechanical, pcb_electrical, read_json

RECHECK = N647 = None


def part(ref, *nets):
    props = {"Designator": ref, "Value": "synthetic", "Unique ID": "id-" + ref,
             "Footprint": "fp-" + ref, "Convert to PCB": "yes"}
    pins = {str(i): {"number": str(i), "net": net} for i, net in enumerate(nets, 1)}
    return dict(props=props, pinInfoMap=pins)


IDS = dict(board="b", pcb="p", page="s", schematic="sch", project="proj")


def export():
    jack = part("J3", "P")
    jack["pinInfoMap"][""] = {"net":"", "number":""}
    return dict(projectId="proj", components={"id-J3":jack})


def package(*, pad=None, net="", extra=None):
    rows = []
    def row(kind, row_id, **body):
        rows.append(json.dumps(dict(type=kind, id=row_id))+"||"+json.dumps(body)+"|")
    row("DOCHEAD","",docType="BOARD",uuid="b")
    row("DOCHEAD","",docType="PCB",uuid="p")
    row("META","meta",board="b")
    row("COMPONENT","c",attrs={"Unique ID":"id-J3"})
    row("ATTR","d",parentId="c",key="Designator",value="J3")
    row("ATTR","f",parentId="c",key="Footprint",value="bad" if extra=="missing_fp" else "fp-J3")
    if extra=="attr":
        row("ATTR","d2",parentId="c",key="Designator",value="J3")
    if extra=="board_hole":
        row("HOLE","z",width=10)
    row("PAD_NET",json.dumps(["PAD_NET","c","1","pin"]),padNet="P")
    key = ["PAD_NET","c","","locator"]
    if extra!="lost_link":
        row("PAD_NET",json.dumps(key),padNet=net)
    if extra=="duplicate":
        row("PAD_NET",json.dumps(key,separators=(",",":")),padNet="")
    if extra=="orphan":
        row("PAD_NET",json.dumps(["PAD_NET","c","","lost"]),padNet="")
    row("DOCHEAD","",docType="FOOTPRINT",uuid="fp-J3")
    row("PAD","pin",num="1")
    attrs = dict(num="",netName="",layerId=12,plated=False,centerX=10,centerY=20,
                 defaultPad=dict(padType="ELLIPSE",width=20,height=20),
                 hole=dict(holeType="ROUND",width=20,height=20))
    row("PAD","locator",**{**attrs, **(pad or {})})
    if extra=="pad":
        row("PAD","second",**attrs)
    if extra=="hole":
        row("HOLE","second",width=10)
    with BytesIO() as buf:
        with ZipFile(buf, "w") as z:
            z.writestr("board.epru","\n".join(rows))
        return buf.getvalue()


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.sch = dict(projectId="p", components={"s1": part("U1", "P", "N", ""),
                                                   "s2": part("J3", "P", "N")})
        self.pcb = deepcopy(self.sch)
        self.jack = self.pcb["components"]["s2"]["pinInfoMap"]

    def test_match_and_explicit_non_transfer(self):
        obj = part("NOTE1", "P")
        obj["props"]["Convert to PCB"] = "no"
        self.sch["components"]["s3"] = obj
        r = check(self.sch, self.pcb)
        self.assertEqual(r["status"], "match")
        self.assertEqual(r["sch_only_non_transfer"], ["NOTE1"])
        self.assertEqual(r["counts"]["both_unconnected"], 1)
        self.assertFalse(r["routed_copper_checked"])
        self.pcb["components"]["s3"] = deepcopy(obj)
        self.assertEqual(check(self.sch, self.pcb)["differences"][0]["issue"], "forbidden_transfer")

    def test_swap_pins_unchanged_counts(self):
        self.jack["1"]["net"], self.jack["2"]["net"] = "N", "P"
        r = check(self.sch, self.pcb)
        self.assertEqual(r["status"], "different")
        self.assertEqual({e["issue"] for e in r["differences"]},
                         {"endpoint_net_difference", "merged_nets", "split_net"})
        self.assertEqual({e["endpoint"] for e in r["differences"] if "endpoint" in e},
                         {"J3.1", "J3.2"})

    def test_group_rename_only(self):
        for comp in self.pcb["components"].values():
            comp["pinInfoMap"]["1"]["net"] = "new"
        r = check(self.sch, self.pcb)
        self.assertEqual(r["status"], "review")
        self.assertEqual(r["differences"], [])
        self.assertEqual(r["review"], [dict(issue="renamed_net", sch="P", pcb="new",
                                            endpoints=["J3.1", "U1.1"])])

    def test_empty_net_and_missing_pin_differ(self):
        self.jack["1"]["net"] = ""
        self.jack.pop("2")
        self.jack["5"] = {"net": ""}
        self.pcb["components"]["s1"]["pinInfoMap"]["3"]["net"] = "P"
        r = check(self.sch, self.pcb)
        self.assertEqual({(e["issue"], e["endpoint"]) for e in r["differences"]},
                         {("connection_state", "J3.1"), ("missing_pin", "J3.2"),
                          ("extra_pin", "J3.5"), ("connection_state", "U1.3")})

    def test_fields_and_pairing(self):
        del self.pcb["projectId"]
        del self.pcb["components"]["s2"]["props"]["Unique ID"]
        r = check(self.sch, self.pcb)
        self.assertEqual(r["status"], "review")
        self.assertEqual({e["issue"] for e in r["review"]}, {"unverified_project", "unverified_field"})
        for field in ("Unique ID", "Footprint", "Value"):
            self.pcb["components"]["s2"]["props"][field] = "new"
        r = check(self.sch, self.pcb)
        self.assertEqual({e["field"] for e in r["differences"]}, {"Unique ID", "Footprint", "Value"})
        self.pcb["projectId"] = "other"
        with self.assertRaisesRegex(ValueError, "projectId"):
            check(self.sch, self.pcb)

    def test_missing_and_extra_ref(self):
        self.pcb["components"]["s2"] = part("J4", "P", "N")
        r = check(self.sch, self.pcb)
        self.assertEqual({e["issue"] for e in r["differences"]},
                         {"missing_part", "extra_part", "missing_pin", "extra_pin"})

    def test_unnumbered_pad_never_silent(self):
        self.jack[""] = {"net": "", "number": ""}
        r = check(self.sch, self.pcb)
        self.assertEqual(r["status"], "review")
        self.assertEqual(r["counts"]["pcb_numbered"], 5)
        self.assertEqual(r["review"][0]["refs"], ["J3"])
        self.jack[""]["net"] = "GND"
        with self.assertRaisesRegex(ValueError, "unnumbered"):
            check(self.sch, self.pcb)

    def test_clean_document_and_row_scope(self):
        self.jack[""] = {"number": "", "net": ""}
        self.pcb["extra"] = {"x": [1, 2]}
        before = deepcopy(self.pcb)
        clean, blank = pcb_electrical(self.pcb)
        self.assertEqual(blank, ["J3"])
        self.assertEqual(self.pcb, before)
        del before["components"]["s2"]["pinInfoMap"][""]
        self.assertEqual(clean, before)
        clean["extra"]["x"].clear()
        self.assertEqual(self.pcb["extra"]["x"], [1, 2])
        for field in ("name", "number", "net", "netName"):
            self.jack[""] = {"number": "", "net": "", field: "GND"}
            with self.assertRaises(ValueError):
                pcb_electrical(self.pcb)

    def test_component_mechanical_binding(self):
        report = check_mechanical(package(), IDS, {"J3":1}, pcb=export())
        self.assertEqual(report["status"], "match")
        self.assertEqual(report["counts"], {"J3":1})
        self.assertEqual(report["pads"][0]["pad"], "locator")
        self.assertEqual(report["numbered_endpoints"], 1)
        self.assertTrue(report["export_checked"])
        json.dumps(report)
        for declaration in ({}, {"J3":2}, {"J3":True}, {"J9":1}):
            with self.assertRaises(ValueError):
                check_mechanical(package(), IDS, declaration)

    def test_npth_is_not_a_blank_pad_waiver(self):
        for mutation in (dict(pad={"plated": True}), dict(pad={"netName": "GND"}),
                         dict(pad={"net": "GND"}),
                         dict(pad={"layerId":1}), dict(pad={"num":"2"}), dict(pad={"hole":None}),
                         dict(pad={"defaultPad":dict(padType="ELLIPSE",width=40,height=40)}),
                         dict(net="GND"), dict(extra="pad"), dict(extra="orphan"),
                         dict(extra="hole"), dict(extra="board_hole"), dict(extra="attr"),
                         dict(extra="duplicate"), dict(extra="missing_fp"), dict(extra="lost_link")):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check_mechanical(package(**mutation), IDS, {"J3":1})
        with self.assertRaises(ValueError):
            check_mechanical(package(), dict(IDS, board="other"), {"J3":1})
        with self.assertRaises(ValueError):
            check_mechanical(b"not a zip", IDS, {"J3":1})

    def test_stale_numbered_net_or_identity_cannot_be_waived(self):
        for field in ("Unique ID", "Footprint", "projectId", "net", "missing_blank"):
            pcb = export()
            jack = pcb["components"]["id-J3"]
            if field == "projectId":
                pcb["projectId"] = "other"
            elif field == "net":
                jack["pinInfoMap"]["1"]["net"] = "GND"
            elif field == "missing_blank":
                del jack["pinInfoMap"][""]
            else:
                jack["props"][field] = "other"
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_mechanical(package(), IDS, {"J3":1}, pcb=pcb)

    def test_n647_physical_and_exported_pin_counts(self):
        if N647 is None:
            self.skipTest("pass --n647 pointing to archived N647 trial")
        folder = N647 / "final-export"
        ids = read_json(N647 / "ids.json")[0]
        pcb = read_json(folder / "pcb-netlist.json")[0]
        project = (folder / "board.epro2").read_bytes()
        clean, blank = pcb_electrical(pcb)
        self.assertEqual(blank, ["J5","J6"])
        self.assertEqual(sum(len(o["pinInfoMap"]) for o in clean["components"].values()), 316)
        report = check_mechanical(project, ids, {"J5":2, "J6":2}, pcb=pcb)
        self.assertEqual(report["numbered_endpoints"], 316)
        self.assertEqual(len(report["pads"]), 4)
        self.assertEqual({p["diameter_mil"] for p in report["pads"]}, {25.5906})
        with self.assertRaises(ValueError):
            check_mechanical(project, ids, {"J5":1, "J6":1}, pcb=pcb)

    def test_real_exports_and_in_memory_swap(self):
        if RECHECK is None:
            self.skipTest("pass --recheck with archived netlists")
        sch, pcb = [read_json(RECHECK / f"final-{side}-netlist.json")[0] for side in ("sch", "pcb")]
        r = check(sch, pcb)
        self.assertEqual(r["status"], "review")
        self.assertEqual(r["counts"]["shared_numbered"], 202)
        self.assertEqual(r["counts"]["projected_nets"], 51)
        self.assertEqual(r["differences"], [])
        self.assertEqual(r["review"][0]["refs"], ["MH1", "MH2", "MH3", "MH4"])
        pins = next(x["pinInfoMap"] for x in pcb["components"].values() if x["props"]["Designator"] == "J3")
        pins["1"]["net"], pins["2"]["net"] = pins["2"]["net"], pins["1"]["net"]
        bad = check(sch, pcb)
        self.assertEqual(bad["status"], "different")
        self.assertEqual({e["endpoint"] for e in bad["differences"] if "endpoint" in e}, {"J3.1", "J3.2"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--recheck", type=Path)
    parser.add_argument("--n647", type=Path)
    args = parser.parse_args()
    RECHECK, N647 = args.recheck, args.n647
    unittest.main(argv=[sys.argv[0]])

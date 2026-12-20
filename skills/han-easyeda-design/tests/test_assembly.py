"""Read-only regression. --recheck points to the RP2040 R3/S1 export batch."""
import argparse
from io import BytesIO
import json
from zipfile import ZipFile
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_assembly import check, read_json

RECHECK = None
BOM = b'Designator,Quantity,Manufacturer,Manufacturer Part,Value\n"R1,R2",2,A,PN,10k\nJ1,1,B,JB,4P\n'
CPL = b'Designator,Mid X,Mid Y,Value\nR1,1,2,10k\nR2,2,3,10k\nP1,3,4,Pin\n'


def project(side=1):
    with BytesIO() as buf:
        with ZipFile(buf, "w") as z:
            head = {"docType":"PCB", "uuid":"b"}
            r1 = dict(x=100, y=-1, layerId=side, angle=270,
                      attrs={"Designator":"R1", "Unique ID":"id-1", "Footprint":"fp"})
            z.writestr("board.epru", '{"type":"DOCHEAD"}||' + json.dumps(head) + "|\n"
                       + '{"type":"COMPONENT","id":"r"}||' + json.dumps(r1) + "|\n")
        return buf.getvalue()


class AssemblyChecks(unittest.TestCase):
    def setUp(self):
        self.plan = dict(scope="one board", source="synthetic independent plan", groups=[
            dict(refs=["R1", "R2"], include="both", manufacturer="A", mpn="PN"),
            dict(refs=["J1"], include="bom"), dict(refs=["P1"], include="cpl"),
            dict(refs=["D1"], include="dnp"), dict(refs=["H1"], include="mechanical")])

    def test_distinct_purchasing_and_placement_scopes(self):
        r = check(self.plan, BOM, CPL)
        self.assertEqual(r["status"], "pass")
        self.assertFalse(r["production_release"])
        self.assertEqual(r["counts"]["bom"], dict(rows=2, distinct=3, expected=3))

    def test_duplicate_and_missing_despite_equal_totals(self):
        r = check(self.plan, BOM.replace(b"R1,R2", b"R1,R1"), CPL.replace(b"R2", b"R1"))
        self.assertEqual({(e["file"], e["issue"], e["ref"]) for e in r["errors"]},
                         {(side, kind, ref) for side in ("bom", "cpl")
                          for kind, ref in [("duplicate", "R1"), ("missing", "R2")]})
        self.assertEqual(r["status"], "fail")

    def test_exclusions_and_unknown(self):
        r = check(self.plan, BOM, CPL + b"H1,1,1,H\nD1,3,3,D\nX99,1,2,X\n")
        self.assertEqual([(e["line"], e["include"]) for e in r["errors"]],
                         [(5, "mechanical"), (6, "dnp"), (7, "unlisted")])

    def test_quantity_and_wrong_part(self):
        r = check(self.plan, BOM.replace(b",2,A,PN", b",1,A,Q"), CPL)
        self.assertEqual([e["issue"] for e in r["errors"]], ["quantity", "identity", "identity"])

    def test_missing_manufacturer_and_field_conflict(self):
        r = check(self.plan, BOM.replace(b"A,PN", b",PN"), CPL.replace(b"10k", b"1k", 1))
        self.assertEqual(r["status"], "pending")
        self.assertEqual([v["issue"] for v in r["review"]], ["missing_identity", "compare_fields"])

    def test_reject_bad_input(self):
        for broken in (BOM.replace(b"Manufacturer,", b"Quantity,"), b"", BOM.replace(b"R1,R2", b"R1,"),
                       BOM.replace(b",2,A", b",2.5,A"), BOM.replace(b",JB,", b",")):
            with self.assertRaises(ValueError):
                check(self.plan, broken, CPL)
        self.plan["groups"].append(dict(refs=["J1"], include="both"))
        with self.assertRaises(ValueError):
            check(self.plan, BOM, CPL)

    def test_only_common_descriptive_columns_are_compared(self):
        cpl = b"Designator,Mid X,Mid Y,Footprint\nR1,1,2,0603\nR2,2,3,0805\nP1,3,4,SMD\n"
        result = check(self.plan, BOM, cpl)
        self.assertEqual((result["status"], result["review"]), ("pass", []))
        self.assertEqual(result["missing_comparison_columns"], {"Value":["cpl"], "Footprint":["bom"]})

    def test_population_flags_and_exclusions(self):
        def run(dnp="No", mounted="Yes", bom_only="No"):
            bom = ('Designator,Quantity,Manufacturer,Manufacturer Part,DNP,Mounted\n'
                   f'"R1,R2",2,A,PN,{dnp},{mounted}\nJ1,1,B,JB,{bom_only},Yes\n')
            return check(self.plan, bom.encode(), CPL)
        self.assertEqual(run()["status"], "pass")
        self.assertEqual(run("Yes")["errors"][0]["issue"], "contradictory_mount_flags")
        self.assertEqual([e["ref"] for e in run("DNP", "0")["errors"]], ["R1","R2"])
        self.assertEqual(run("?")["status"], "pending")
        self.assertEqual(run(bom_only="1")["status"], "fail")
        cpl = b"Designator,Mid X,Mid Y,Mounted\nR1,1,2,1\nR2,2,3,0\nP1,3,4,Y\n"
        self.assertEqual(check(self.plan, BOM, cpl)["errors"][0]["issue"], "marked_not_mounted")
        self.assertEqual(check(self.plan, BOM, CPL.replace(b"1,2",b"nan,2"))["status"],"fail")

    def test_pose_from_board(self):
        plan = dict(scope="one", source="fixture", groups=[dict(refs=["R1"], include="both")])
        bom = b"Designator,Quantity,Manufacturer,Manufacturer Part\nR1,1,A,PN\n"
        cpl = b"Designator,Mid X,Mid Y,Ref X,Ref Y,Layer,Rotation\nR1,7mm,8mm,2.5405mm,-1mil,T,-90\n"

        def run(data=cpl, side=1, **options):
            return check(plan, bom, data, project=project(side), pcb_id="b", **options)
        self.assertEqual(run()["status"], "pass")
        self.assertEqual(run()["placement"]["pcb"], "b")
        self.assertEqual([r["axis"] for r in run()["placement"]["mid_ref_offsets"]], ["X", "Y"])
        wrong = run(cpl.replace(b"2.5405mm,-1mil,T,-90", b"2.5406mm,-1mil,Bottom,90"))
        self.assertEqual({e["issue"] for e in wrong["errors"]}, {"anchor", "layer", "rotation"})
        self.assertEqual(run(cpl.replace(b",T,", b",B,"), side=2)["review"][0]["issue"],
                         "bottom_transform_unverified")
        self.assertEqual(run(cpl.replace(b"T,-90", b"Top,990"))["status"], "pending")
        self.assertEqual(run(cpl.replace(b"-90", b"inf"))["status"], "fail")
        self.assertEqual(run(cpl.replace(b",T,", b",?,"))["status"], "pending")
        self.assertEqual(run(b"Designator,Mid X,Mid Y\nR1,1,2\n")["review"][0]["issue"],
                         "missing_pose_columns")
        bare = cpl.replace(b"2.5405mm", b"100")
        self.assertEqual(run(bare)["status"], "pending")
        self.assertEqual(run(bare, unit="mil")["status"], "pass")
        self.assertEqual(run(cpl.replace(b"R1", b"X1"))["errors"][0]["issue"], "not_in_pcb")
        for invalid in (-1, True, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                run(tol_mm=invalid)
        with self.assertRaises(ValueError):
            check(plan, bom, cpl, project=project(), pcb_id="unknown")

    def test_rp2040_raw_and_checked(self):
        if RECHECK is None:
            self.skipTest("pass --recheck to use archived exports")
        plan, _ = read_json(ROOT / "tests" / "rp2040-assembly.json")
        def run(bom, cpl):
            return check(plan, (RECHECK / bom).read_bytes(), (RECHECK / cpl).read_bytes(),
                         project=(RECHECK / "final-board.epro2").read_bytes())
        raw = run("final-bom.csv", "final-cpl.csv")
        self.assertEqual(raw["status"], "fail")
        self.assertEqual({e["ref"] for e in raw["errors"]}, {"R2", "MH1", "MH2", "MH3", "MH4"})
        self.assertEqual(sum(e["issue"] == "missing_identity" for e in raw["review"]), 13)
        checked = run("checked-bom.csv", "final-filtered-cpl.csv")
        self.assertEqual(checked["status"], "pass")
        self.assertEqual(checked["counts"]["cpl"]["distinct"], 29)
        self.assertFalse(checked["production_release"])
        self.assertEqual([(row["ref"], row["axis"]) for row in checked["placement"]["mid_ref_offsets"]],
                         [("J1", "Y")])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--recheck", type=Path)
    RECHECK = parser.parse_args().recheck
    unittest.main(argv=[sys.argv[0]])

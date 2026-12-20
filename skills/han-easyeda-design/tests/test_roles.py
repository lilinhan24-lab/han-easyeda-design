"""Offline role coverage tests, optionally including RP2040 netlist pairs."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = None
RECHECK = None
sys.path.insert(0, str(ROOT / "scripts"))
from check_roles import check_roles, read_json, source_objects, reconcile


def netlist(*refs):
    return {"components": {str(i): {"props": {"Designator": ref}} for i, ref in enumerate(refs)}}


def record(location, *refs):
    return {"refs": list(refs), "location": location, "role": "sample function",
            "targets": "pins 1/2", "basis": "sample drawing", "layout": "connector edge",
            "verify": "pin map", "status": "recorded"}


class Coverage(unittest.TestCase):
    def setUp(self):
        self.sch = netlist("D1", "D2", "NOTE")
        self.pcb = netlist("D1", "D2", "MH1")
        self.rows = [record("both", "D1", "D2"), record("sch", "NOTE"), record("pcb", "MH1")]
        self.register = {"scope": "synthetic test", "entries": self.rows}

    def inspect_register(self):
        return check_roles(self.sch, self.pcb, self.register)

    def test_union_contains_pcb_only_and_schematic_only(self):
        result = self.inspect_register()
        self.assertEqual(result["status"], "recorded")
        self.assertEqual(result["counts"]["listed"], 4)
        self.assertEqual(result["pcb_only"], ["MH1"])
        self.assertEqual(result["sch_only"], ["NOTE"])
        self.assertFalse(result["bom_checked"])

    def test_omissions_extras_and_repeats_independent_of_totals(self):
        self.rows[0]["refs"] = ["D1", "D1"]
        result = self.inspect_register()
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["missing"], ["D2"])
        self.assertEqual(result["duplicate_rows"], {"D1": [1, 1]})
        self.rows[0]["refs"] = ["D1", "D2"]
        self.rows.append(record("both", "D2", "GHOST"))
        result = self.inspect_register()
        self.assertEqual(result["extra"], ["GHOST"])
        self.assertEqual(result["duplicate_rows"], {"D2": [1, 4]})

    def test_misclassified_location(self):
        self.rows[2]["location"] = "both"
        result = self.inspect_register()
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["location_mismatch"][0]["ref"], "MH1")

    def test_pending_is_never_recorded(self):
        self.rows[0].update(status="pending", reason="trace both local returns")
        result = self.inspect_register()
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["counts"]["pending_refs"], 2)
        self.rows[0]["reason"] = " "
        with self.assertRaises(ValueError):
            self.inspect_register()

    def test_ambiguous_or_empty_input(self):
        for invalid in (None, {}, netlist(), netlist(""), netlist("D1", "D1"),
                        {"components": {"key": {}}}, {"projectId": "other", **self.pcb}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                check_roles(self.sch, invalid, self.register)
        for invalid in ({}, {"scope": "x", "entries": []}, {"scope": "", "entries": self.rows}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                check_roles(self.sch, self.pcb, invalid)

    def test_bad_fields(self):
        for key in self.rows[0]:
            for value in (None, "", " ", []):
                invalid = deepcopy(self.register)
                invalid["entries"][0][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    check_roles(self.sch, self.pcb, invalid)

    def test_archive_pairs(self):
        if EVIDENCE is None:
            self.skipTest("set --evidence for RP2040 paired exports")
        labels = ["PCB1", "SBREV1", "VARIANT1"]
        for sch, pcb, transfer in (("eda-schematic", "eda-pcb", labels),
                                   ("repair-final-sch", "repair-final-pcb", [])):
            with self.subTest(sch=sch):
                run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/check_roles.py"),
                                      "--sch", str(EVIDENCE / (sch + "-netlist.json")),
                                      "--pcb", str(EVIDENCE / (pcb + "-netlist.json")),
                                      "--roles", str(ROOT / "tests/rp2040-roles.json")],
                                     capture_output=True, text=True, check=False)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                report = json.loads(run.stdout)
                self.assertEqual(report["status"], "pending")
                self.assertEqual(report["counts"], {"sch": 37, "pcb": 34, "union": 37,
                                                    "listed": 37, "entries": 25, "pending_refs": 4})
                self.assertEqual(report["sch_only"], labels)
                self.assertEqual(sorted(report["transfer_differences"]), transfer)
                self.assertEqual({ref for row in report["pending"] for ref in row["refs"]},
                                 {"C11", "C15", "C16", "C17"})
                for key in ("pcb_only", "extra", "missing", "duplicate_rows", "location_mismatch"):
                    self.assertFalse(report[key])


class PartIdentity(unittest.TestCase):
    def test_model_missing_on_one_side_despite_matching_value(self):
        base = {"Device": "d", "Unique ID": "u", "Value": "10k", "document": "page"}
        key = "Manufacturer Part"
        for actual, exported in ((None, "R10K"), ("R10K", None), ("", "R10K"),
                                 ("R10K", ""), ("R10K", "R100"), (" ", " ")):
            with self.subTest(source=actual, export=exported):
                src = dict(base)
                net = dict(base)
                if actual is not None:
                    src[key] = actual
                if exported is not None:
                    net[key] = exported
                source = ({"SCH_PAGE": "page"}, {"SCH_PAGE": {"R1": src}, "PCB": {}}, [])
                with self.assertRaisesRegex(ValueError, "R1.*Manufacturer Part"):
                    reconcile({"R1": net}, {}, source)
        for part in (base, {**base, key: "R10K"}):
            source = ({"SCH_PAGE": "page"}, {"SCH_PAGE": {"R1": part}, "PCB": {}}, [])
            self.assertEqual(reconcile({"R1": part}, {}, source)["sch_exported"], 1)


class ProjectCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if RECHECK is None:
            raise unittest.SkipTest("set --recheck for paired source and filtered netlists")
        cls.sch_path = RECHECK / "final-sch-netlist.json"
        cls.pcb_path = RECHECK / "final-pcb-netlist.json"
        cls.project = RECHECK / "final-board.epro2"
        cls.roles = ROOT / "tests/rp2040-roles.json"
        cls.sch, _ = read_json(cls.sch_path)
        cls.pcb, _ = read_json(cls.pcb_path)
        cls.register, _ = read_json(cls.roles)
        cls.source = source_objects(cls.project.read_bytes())

    def test_project_cli(self):
        args = [sys.executable, "-B", str(ROOT / "scripts/check_roles.py"),
                "--sch", str(self.sch_path), "--pcb", str(self.pcb_path), "--roles", str(self.roles)]
        without = subprocess.run(args, capture_output=True, text=True, check=False)
        labels = ["PCB1", "SBREV1", "VARIANT1"]
        self.assertEqual(json.loads(without.stdout)["extra"], labels)
        run = subprocess.run(args + ["--project", str(self.project)],
                             capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], "pending")
        source = result["project"]
        self.assertTrue(source["board_list_checked"])
        self.assertEqual((source["sch_exported"], source["pcb_exported"], source["sch_added"]),
                         (34, 34, 3))
        self.assertEqual(sorted(source["source_only"]), labels)
        self.assertTrue(all(v["Convert to PCB"] == "no" for v in source["source_only"].values()))
        self.assertEqual(len(source["power_symbols"]), 40)
        self.assertEqual(result["counts"]["union"], 37)
        self.assertEqual(result["counts"]["pending_refs"], 4)
        self.assertFalse(result["extra"] or result["missing"] or result["location_mismatch"])

    def test_reject_missing_or_contradictory_transfer_evidence(self):
        for convert in (None, "yes"):
            source = deepcopy(self.source)
            obj = source[1]["SCH_PAGE"]["PCB1"]
            if convert is None:
                obj.pop("Convert to PCB")
            else:
                obj["Convert to PCB"] = convert
            with self.subTest(convert=convert), self.assertRaisesRegex(ValueError, "PCB1"):
                check_roles(self.sch, self.pcb, self.register, source)
        source = deepcopy(self.source)
        source[1]["PCB"]["R3"]["Unique ID"] = "different"
        with self.assertRaisesRegex(ValueError, "R3"):
            check_roles(self.sch, self.pcb, self.register, source)

    def test_other_omissions_remain_visible(self):
        sch = deepcopy(self.sch)
        parts = sch["components"]
        parts.pop(next(k for k, v in parts.items() if v["props"]["Designator"] == "U3"))
        with self.assertRaisesRegex(ValueError, "U3"):
            check_roles(sch, self.pcb, self.register, self.source)
        register = deepcopy(self.register)
        next(e for e in register["entries"] if "PCB1" in e["refs"])["refs"].remove("PCB1")
        result = check_roles(self.sch, self.pcb, register, self.source)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["missing"], ["PCB1"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--recheck", type=Path)
    options, rest = parser.parse_known_args()
    EVIDENCE = options.evidence
    RECHECK = options.recheck
    unittest.main(argv=[sys.argv[0], *rest], verbosity=2)

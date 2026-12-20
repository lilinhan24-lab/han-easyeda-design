"""Offline unit tests. Pass --evidence DIRECTORY to include archived RP2040 exports."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "tests" / "rp2040-checks.json"
EVIDENCE = None
sys.path.insert(0, str(ROOT / "scripts"))
from check_schematic import check, read_json, unique_object


def component(ref, *nets):
    return {"props": {"Designator": ref},
            "pinInfoMap": {str(i): {"net": net} for i, net in enumerate(nets, 1)}}


class BasicChecks(unittest.TestCase):
    def setUp(self):
        self.doc = {"components": {"a": component("P1", "s", "g"),
                                   "b": component("D1", "s", "g"),
                                   "c": component("TP1", "s")}}
        self.rules = {"scope": "two nets", "source": "synthetic test",
                      "groups": {"signal": {"required": ["P1.1", "D1.1"], "allow": ["TP1.1"]},
                                 "return": {"required": ["P1.2", "D1.2"]}}}

    def test_optional_tap_and_unexpected_pin(self):
        self.assertEqual(check(self.doc, self.rules)["status"], "pass")
        self.doc["components"].pop("c")
        self.assertEqual(check(self.doc, self.rules)["status"], "pass")
        self.doc["components"]["tap"] = component("TP2", "s")
        item = check(self.doc, self.rules)["checks"][0]
        self.assertEqual(item["errors"], {"unexpected_endpoints": {"s": ["TP2.1"]}})

    def test_optional_pin_cannot_escape_to_open_group_or_unlisted_net(self):
        self.rules["groups"]["return"]["allow"] = "*"
        for net in ("g", "unknown"):
            with self.subTest(net=net):
                self.doc["components"]["c"] = component("TP1", net)
                result = check(self.doc, self.rules)
                self.assertEqual(result["status"], "fail")
                self.assertEqual(result["failed"], 1)
                self.assertEqual(result["checks"][0]["errors"]["optional_net_mismatch"],
                                 {"TP1.1": net})
                self.assertEqual(result["coverage"]["unasserted_count"], 1)

    def test_optional_pin_can_be_absent_empty_or_on_renamed_group(self):
        self.rules["groups"]["return"]["allow"] = "*"
        for part in ("a", "b"):
            self.doc["components"][part]["pinInfoMap"]["1"]["net"] = "new"
        for net in (None, "", "new"):
            with self.subTest(net=net):
                if net is None:
                    self.doc["components"].pop("c")
                else:
                    self.doc["components"]["c"] = component("TP1", net)
                result = check(self.doc, self.rules)
                self.assertEqual(result["status"], "pass")
                self.assertEqual(result["coverage"]["asserted_present"], 4)
                self.assertEqual(result["coverage"]["optional_present"],
                                 [] if net is None else ["TP1.1"])

    def test_optional_pin_cannot_define_a_group_on_its_own(self):
        for part in ("a", "b"):
            self.doc["components"][part]["pinInfoMap"]["1"]["net"] = ""
        errors = check(self.doc, self.rules)["checks"][0]["errors"]
        self.assertIn("missing_or_unconnected", errors)
        self.assertEqual(errors["optional_net_mismatch"], {"TP1.1": "s"})

    def test_open_groups_still_forbid_merges(self):
        for group in self.rules["groups"].values():
            group["allow"] = "*"
        for component_data in self.doc["components"].values():
            for pin in component_data["pinInfoMap"].values():
                pin["net"] = "shared"
        result = check(self.doc, self.rules)
        self.assertEqual(result["failed"], 2)
        for item in result["checks"]:
            self.assertIn("merged_with", item["errors"])

    def test_empty_and_missing_pins_cannot_form_a_net(self):
        for key in ("a", "b"):
            self.doc["components"][key]["pinInfoMap"]["1"]["net"] = ""
        errors = check(self.doc, self.rules)["checks"][0]["errors"]
        self.assertEqual(errors["missing_or_unconnected"], ["P1.1", "D1.1"])
        self.doc["components"]["a"]["pinInfoMap"].pop("1")
        self.assertEqual(check(self.doc, self.rules)["status"], "fail")

    def test_reject_ambiguous_data(self):
        for bad in ({}, {"components": {}}, {"components": {"u": component("U1", "")}},
                    {"components": {"a": component("U1", "x"), "b": component("U1", "y")}},
                    {"components": {"a": {"props": {"Designator": "U1"}}}}):
            with self.subTest(document=bad), self.assertRaises(ValueError):
                check(bad, self.rules)
        with self.assertRaises(ValueError):
            json.loads('{"x":1,"x":2}', object_pairs_hook=unique_object)
        pin = self.doc["components"]["a"]["pinInfoMap"]["1"]
        for bad_pin in ({"number": "5", "net": "s"}, {}, {"net": None}, {"net": "  "}):
            pin.clear()
            pin.update(bad_pin)
            with self.subTest(pin=bad_pin), self.assertRaises(ValueError):
                check(self.doc, self.rules)

    def test_reject_invalid_rules(self):
        for bad in ({}, {"signal": {}}, {"x": {"required": ["P1.1", "P1.1"]}},
                    {"x": {"required": ["P1.1", "D1.1"], "alow": "*"}},
                    {"x": {"required": ["P1.1", "D1.1"], "allow": ["D1.1"]}}):
            with self.subTest(groups=bad), self.assertRaises(ValueError):
                check(self.doc, dict(self.rules, groups=bad))
        with self.assertRaises(ValueError):
            check(self.doc, dict(self.rules, parts={"D1": {"Value": []}}))

    def test_missing_field_fails(self):
        self.rules["parts"] = {"D1": {"manufacturer_pn": "X"}}
        self.assertEqual(check(self.doc, self.rules)["failed"], 1)

    def test_coverage_distinguishes_optional_unconstrained_missing_and_nc(self):
        self.doc["components"]["ic"] = component("U1", "", "signal_only", "", "g")
        self.rules["groups"]["return"]["allow"] = "*"
        self.rules["no_connect"] = ["U1.1"]
        self.rules["parts"] = {"U1": {"Designator": "U1"}}
        result = check(self.doc, self.rules)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["checked"], 4)
        coverage = result["coverage"]
        self.assertEqual(coverage["listed"], 9)
        self.assertEqual(coverage["required"], 4)
        self.assertEqual(coverage["no_connect"], 1)
        self.assertEqual(coverage["asserted_present"], 5)
        self.assertEqual(coverage["unasserted_count"], 4)
        self.assertEqual(coverage["unasserted"],
                         {"TP1.1": "s", "U1.2": "signal_only", "U1.3": "", "U1.4": "g"})
        self.assertEqual(coverage["optional_present"], ["TP1.1"])
        self.assertEqual(coverage["unasserted_singletons"], ["U1.2"])
        self.doc["components"]["a"]["pinInfoMap"].pop("1")
        self.doc["components"]["ic"]["pinInfoMap"].pop("1")
        missing = check(self.doc, self.rules)
        self.assertEqual(missing["coverage"]["missing_asserted"], ["P1.1", "U1.1"])
        self.assertEqual(missing["coverage"]["asserted_present"], 3)
        self.assertEqual(missing["failed"], 2)

    def test_nc_only_and_missing_endpoint_are_distinct(self):
        rules = {"scope": "U1 spare", "source": "fixture", "no_connect": ["U1.1"]}
        doc = {"components": {"u": component("U1", "")}}
        result = check(doc, rules)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["checks"], [{"no_connect": "U1.1", "observed": "", "errors": {}}])
        doc["components"]["u"]["pinInfoMap"].clear()
        result = check(doc, rules)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["checks"][0]["errors"], {"missing_pin": "U1.1"})
        self.assertIsNone(result["checks"][0]["observed"])

    def test_nc_on_open_group_and_singleton_require_different_actions(self):
        self.rules["no_connect"] = ["U1.1", "U1.2"]
        self.rules["groups"]["signal"]["allow"] = "*"
        self.doc["components"]["u"] = component("U1", "s", "NC")
        result = check(self.doc, self.rules)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["failed"], 2)
        nc = {item["no_connect"]: item for item in result["checks"] if "no_connect" in item}
        self.assertEqual(nc["U1.1"]["observed"], "s")
        self.assertEqual(nc["U1.1"]["errors"], {"connected_to": ["D1.1", "P1.1", "TP1.1"]})
        self.assertEqual(nc["U1.2"]["errors"], {"single_pin_net_review": "NC"})

    def test_reject_conflicting_and_ill_formed_nc(self):
        for nc in ("U1.1", None, ["U1"], ["U1.1", "U1.1"], ["TP1.1"], ["D1.2"], [1]):
            with self.subTest(no_connect=nc), self.assertRaises(ValueError):
                check(self.doc, dict(self.rules, no_connect=nc))
        with self.assertRaises(ValueError):
            check(self.doc, dict(self.rules, no_connect=[], groups={}))


class ReadbackChecks(unittest.TestCase):
    def setUp(self):
        self.doc = {"projectId": "proj", "components": {
            "a": component("J1", "BOOT"), "b": component("U1", "BOOT"),
            "c": component("R1", "BOOT", "GND"), "d": component("J2", "GND")}}
        self.rules = {"scope": "board", "source": "expected pinout", "groups": {
            "boot": {"required": ["J1.1", "U1.1", "R1.1"]},
            "return": {"required": ["R1.2", "J2.1"]}}}
        self.pins = {"J1.1": [0, 0], "U1.1": [10, 0], "R1.1": [20, 0],
                     "R1.2": [30, 0], "J2.1": [40, 0]}

    def test_same_pin_omitted_in_rules_and_export(self):
        self.rules["groups"]["boot"]["required"].remove("R1.1")
        self.doc["components"]["c"]["pinInfoMap"].pop("1")
        local = check(self.doc, self.rules)
        self.assertEqual((local["status"], local["coverage"]["unasserted_count"]), ("pass", 0))
        result = check(self.doc, self.rules, pin_inventory=self.pins)
        self.assertEqual((result["status"], result["failed"]), ("fail", 1))
        self.assertEqual(result["checks"][-1]["errors"], {"missing_in_netlist": ["R1.1"]})

    def test_open_group_does_not_supply_intent_for_unknown_branch(self):
        self.rules["groups"]["boot"]["allow"] = "*"
        self.doc["components"]["tap"] = component("TP1", "BOOT")
        self.pins["TP1.1"] = [2, 3]
        self.assertEqual(check(self.doc, self.rules)["status"], "pass")
        result = check(self.doc, self.rules, pin_inventory=self.pins)
        self.assertEqual(result["checks"][-1]["errors"], {"unclassified": ["TP1.1"]})
        self.rules["groups"]["boot"]["allow"] = ["TP1.1"]
        self.assertEqual(check(self.doc, self.rules, pin_inventory=self.pins)["status"], "pass")

    def test_missing_in_readback_and_check_against_inspect_receipt(self):
        report = {"refs": ["J1", "J2", "R1", "U1"], "pins": self.pins, "overlap": {}, "drc": []}
        self.assertEqual(check(self.doc, self.rules, pin_inventory=report)["status"], "pass")
        del self.pins["R1.1"]
        result = check(self.doc, self.rules, pin_inventory=report)
        self.assertEqual(result["checks"][-1]["errors"], {"missing_in_readback": ["R1.1"]})

    def sheets(self):
        return {"partCount": 4, "pages": [
            {"page": page, "board": "board", "project": "proj",
             "placements": [{"ref": ref} for ref in refs],
             "pins": {ep: xy for ep, xy in self.pins.items() if ep.split(".")[0] in refs}}
            for page, refs in (("p1", ["J1", "U1"]), ("p2", ["R1", "J2"]))]}

    def test_missing_whole_page_has_pin_and_sheet_evidence(self):
        for key in ("c", "d"):
            del self.doc["components"][key]
        del self.rules["groups"]["return"]
        self.rules["groups"]["boot"]["required"].remove("R1.1")
        report = self.sheets()
        self.assertEqual(check(self.doc, self.rules, pin_inventory=report["pages"][0])["status"], "pass")
        result = check(self.doc, self.rules, pin_inventory=report)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["checks"][-1]["missing_in_netlist_pages"],
                         {"J2.1": "p2", "R1.1": "p2", "R1.2": "p2"})

    def test_reject_mixed_or_ambiguous_readbacks(self):
        self.assertEqual(check(self.doc, self.rules, pin_inventory=self.sheets())["status"], "pass")
        for field, value in (("project", "other"), ("board", "other"), ("page", "p1"),
                             ("placements", [{"ref": "J1"}]), ("pins", {"U1.2": [1, 2]})):
            report = self.sheets()
            report["pages"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(self.doc, self.rules, pin_inventory=report)
        self.doc["projectId"] = "wrong"
        with self.assertRaisesRegex(ValueError, "project"):
            check(self.doc, self.rules, pin_inventory=self.sheets())

    def test_invalid_or_partial_receipt_cannot_disable_check(self):
        report = self.sheets()
        report["pages"].pop()
        for bad in (None, {}, {"pins": {}}, report, {"bad": [1, 2]}, {"J1.1": [0, True]},
                    {"J1.1": [1, float("nan")]}, {"J1.1": [1]}, {"pages": [], "pins": self.pins}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check(self.doc, self.rules, pin_inventory=bad)

    def test_readback_cli_hash_and_failure(self):
        with TemporaryDirectory() as d:
            files = [Path(d) / f for f in ("sch.json", "rules.json", "readback.json")]
            del self.pins["U1.1"]
            for path, value in zip(files, (self.doc, self.rules, self.sheets())):
                path.write_text(json.dumps(value), encoding="utf8")
            run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/check_schematic.py"),
                                  "--netlist", str(files[0]), "--rules", str(files[1]),
                                  "--pin-readback", str(files[2])], capture_output=True, text=True)
            self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result["pin_readback_sha256"], read_json(files[2])[1])
            self.assertEqual(result["checks"][-1]["errors"], {"missing_in_readback": ["U1.1"]})


class ArchivedRP2040(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if EVIDENCE is None:
            raise unittest.SkipTest("set --evidence for original, repaired and fault exports")
        cls.rules, _ = read_json(RULES)
        cls.original, cls.digest = read_json(EVIDENCE / "eda-schematic-netlist.json")

    def setUp(self):
        self.doc = deepcopy(self.original)
        self.parts = {part["props"]["Designator"]: part for part in self.doc["components"].values()}

    def move(self, net, *endpoints):
        for endpoint in endpoints:
            ref, number = endpoint.split(".")
            self.parts[ref]["pinInfoMap"][number]["net"] = net

    def failed_groups(self):
        return {item["group"]: item["errors"] for item in check(self.doc, self.rules)["checks"]
                if "group" in item and item["errors"]}

    def test_cli_exports(self):
        for file, code in (("eda-schematic-netlist.json", 0), ("repair-final-sch-netlist.json", 0),
                           ("fault-r3-netlist.json", 1), ("eda-schematic-restored.json", 0),
                           ("eda-schematic-drc.json", 2)):
            with self.subTest(file=file):
                run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/check_schematic.py"),
                                      "--netlist", str(EVIDENCE / file), "--rules", str(RULES)],
                                     capture_output=True, text=True, check=False)
                self.assertEqual(run.returncode, code, run.stdout + run.stderr)
                result = json.loads(run.stdout)
                if code == 2:
                    self.assertIn("components", result["error"])
                    continue
                self.assertEqual(result["checked"], 85)
                self.assertEqual(result["coverage"]["listed"], 202)
                self.assertEqual(result["coverage"]["required"], 201)
                self.assertEqual(result["coverage"]["no_connect"], 1)
                self.assertEqual(result["coverage"]["asserted_present"], 202)
                self.assertEqual(result["coverage"]["unasserted_count"], 0)
                self.assertEqual(result["coverage"]["missing_asserted"], [])
                self.assertEqual(result["failed"], 2 if code else 0)
                failures = [(i["ref"], i["field"], i["observed"])
                            for i in result["checks"] if "ref" in i and i["errors"]]
                self.assertEqual(failures, [("R3", "Value", "270"), ("R3", "resistance", "270")]
                                 if code else [])

    def test_stale_export_is_identical_to_original(self):
        _, stale_digest = read_json(EVIDENCE / "fault-r3-netlist-initial-stale.json")
        self.assertEqual(self.digest, stale_digest)

    def test_gpio_header_swap_was_outside_legacy_scope(self):
        legacy = deepcopy(self.rules)
        legacy.pop("no_connect")
        legacy["groups"] = {k: v for k, v in legacy["groups"].items()
                            if not k.startswith("gpio") and k not in {"run", "swd", "swclk"}}
        self.move("GPIO1", "J3.4")
        self.move("GPIO0", "J3.6")
        old = check(self.doc, legacy)
        self.assertEqual((old["checked"], old["status"]), (51, "pass"))
        self.assertEqual(old["coverage"]["asserted_present"], 135)
        self.assertEqual(old["coverage"]["unasserted_count"], 67)
        self.assertEqual(old["coverage"]["unasserted"]["J1.4"], "")
        failed = self.failed_groups()
        self.assertEqual(set(failed), {"gpio0", "gpio1"})
        self.assertEqual(failed["gpio0"]["split"], ["GPIO0", "GPIO1"])
        self.assertIn("J3.6", failed["gpio0"]["unexpected_endpoints"]["GPIO0"])
        self.assertIn("J3.4", failed["gpio1"]["unexpected_endpoints"]["GPIO1"])

    def test_usb_id_accidentally_connected_to_gpio0(self):
        self.move("GPIO0", "J1.4")
        result = check(self.doc, self.rules)
        self.assertEqual(result["failed"], 2)
        self.assertEqual(self.failed_groups()["gpio0"]["unexpected_endpoints"], {"GPIO0": ["J1.4"]})
        failures = [i for i in result["checks"] if "no_connect" in i and i["errors"]]
        self.assertEqual(failures, [{"no_connect": "J1.4", "observed": "GPIO0",
                                     "errors": {"connected_to": ["J3.4", "U3.2"]}}])

    def test_usb_merges_at_either_side(self):
        for side, endpoints in (("connector", ("J1.2", "R4.1", "J1.3", "R3.1")),
                                ("chip", ("R4.2", "U3.46", "R3.2", "U3.47"))):
            with self.subTest(side=side):
                self.move("short", *endpoints)
                failed = self.failed_groups()
                self.assertEqual(set(failed), {f"usb_{side}_dm", f"usb_{side}_dp"})
                for errors in failed.values():
                    self.assertIn("merged_with", errors)
                self.setUp()

    def test_qspi_boot_branch_detached(self):
        self.move("BOOT_ALONE", "R1.1", "U3.56")
        self.assertIn("split", self.failed_groups()["flash_cs"])

    def test_crystal_load_grounded_at_both_ends(self):
        self.move("GND", "C2.1")
        failed = self.failed_groups()
        self.assertIn("split", failed["crystal_in"])
        self.assertIn("unexpected_endpoints", failed["ground"])

    def test_independent_part_field_faults(self):
        props = self.parts["R3"]["props"]
        for key, wrong in (("Value", "270"), ("resistance", "270"), ("manufacturer_pn", "FAKE_270")):
            with self.subTest(field=key):
                original = props[key]
                props[key] = wrong
                failed = [i for i in check(self.doc, self.rules)["checks"] if i["errors"]]
                self.assertEqual([(i["ref"], i["field"]) for i in failed], [("R3", key)])
                props[key] = original

    def test_equivalent_labels_no_fault(self):
        self.move("renamed", "J1.2", "R4.1")
        self.parts["R3"]["props"]["Value"] = "27R"
        self.assertEqual(check(self.doc, self.rules)["status"], "pass")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path)
    options, rest = parser.parse_known_args()
    EVIDENCE = options.evidence
    unittest.main(argv=[sys.argv[0], *rest], verbosity=2)

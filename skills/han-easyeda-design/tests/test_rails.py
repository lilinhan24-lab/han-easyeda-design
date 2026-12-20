"""Offline rail checks. Optionally replay the reviewed board with --netlist PATH."""

import argparse
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_rails import check, main, read_json


def example(required_key):
    doc = (ROOT / "references" / "rail-checks.md").read_text(encoding="utf-8")
    samples = (json.loads(s.split("```")[0]) for s in doc.split("```json")[1:])
    selected, = [s for s in samples if required_key in s]
    return selected


def part(ref, device, pins):
    return {"props": {"Designator": ref, "DeviceName": device},
            "pinInfoMap": {k: {"net": v} for k, v in pins.items()}}


class Rails(unittest.TestCase):
    def setUp(self):
        self.reg = part("REG", "REG-A", {"1": "g", "2": "x"})
        self.mem = part("MEM", "MEM-B", {"4": "g", "8": "x"})
        self.doc = {"components": {"a": self.reg, "b": self.mem}}
        self.rail = example("sources")
        self.source = self.rail["sources"]["REG.2"]
        self.load = self.rail["loads"]["MEM.8"]
        self.rules = dict(scope="test", source="synthetic", rails={"logic": self.rail})

    def result(self, expected):
        result = check(self.doc, self.rules)
        self.assertEqual(result["status"], expected, result)
        return result["rails"]["logic"]

    def test_example_and_whole_net_rename(self):
        original = deepcopy(self.doc)
        self.result("pass")
        self.assertEqual(original, self.doc)
        for part_, pin in ((self.reg, "2"), (self.mem, "8")):
            part_["pinInfoMap"][pin]["net"] = "renamed"
        self.result("pass")

    def test_limits_are_inclusive_but_zero_margin_requires_review(self):
        for v, status, reason in (([2.6, 3.3], "fail", "outside_window"),
                                  ([3.1, 3.7], "fail", "outside_window"),
                                  ([1.7, 1.9], "fail", "disjoint_voltage"),
                                  ([2.7, 3.4], "review", "zero_margin"),
                                  ([3.1, 3.6], "review", "zero_margin")):
            with self.subTest(v=v):
                self.source["window_v"] = v
                self.assertEqual(self.result(status)["comparisons"][0]["reason"], reason)

    def test_fields_do_not_prove_an_operating_window(self):
        self.rail["sources"]["REG.2"] = {"field": "Out", "return": "REG.1"}
        self.rail["loads"]["MEM.8"] = {"field": "In", "return": "MEM.4"}
        self.mem["props"]["In"] = "2700mV～3.6V"
        for raw, reason in (("3.3V", "library_only"), ("3.1V~3.4V", "library_only"),
                            ("2700mV", "zero_margin"), ("1V~4V", "outside_window"),
                            ("-", "missing_range"), ("3.3 V typ", "missing_range"),
                            ("3V~2V", "missing_range"), (None, "missing_range")):
            with self.subTest(raw=raw):
                self.reg["props"]["Out"] = raw
                self.assertEqual(self.result("review")["comparisons"][0]["reason"], reason)
        self.reg["props"]["Out"] = "1.8V~1.8V"
        self.result("fail")
        self.mem["props"]["In"] = "3.3V"
        self.result("review")

    def test_device_and_library_contradictions(self):
        self.source["field"] = "Out"
        self.result("review")
        self.reg["props"]["Out"] = "3.3V"
        self.result("pass")
        self.reg["props"]["Out"] = "3.2V~3.4V"
        self.assertIn("REG.2: window_extends_beyond_field", self.result("review")["review"])
        self.reg["props"]["Out"] = "1.8V"
        self.assertIn("REG.2: field_conflicts_with_window", self.result("fail")["errors"])
        self.reg["props"]["DeviceName"] = "changed"
        self.assertIn("REG.2: device_mismatch", self.result("fail")["errors"])

    def test_missing_or_split_must_not_compare_unrelated_pins(self):
        for net in ("other", "", None):
            if net is None:
                self.mem["pinInfoMap"].pop("8")
            else:
                self.mem["pinInfoMap"]["8"]["net"] = net
            self.assertEqual(self.result("fail")["comparisons"], [])

    def test_reference(self):
        for net in ("other", "", "x"):
            self.mem["pinInfoMap"]["4"]["net"] = net
            self.result("fail")
        self.mem["pinInfoMap"]["4"]["net"] = "g"
        self.load.pop("return")
        self.assertEqual(self.result("review")["comparisons"][0]["reason"], "return_unverified")

    def test_extra_and_missing_branch(self):
        self.doc["components"]["tap"] = part("P", "tap", {"1": "x"})
        self.assertEqual(self.result("review")["unclassified"], {"x": ["P.1"]})
        self.rail["other"] = ["P.1"]
        self.result("pass")
        self.doc["components"].pop("tap")
        self.result("fail")

    def test_multiple_sources_and_accidentally_merged_rails(self):
        self.doc["components"]["alt"] = part("ALT", "REG-A", {"2": "x", "1": "g"})
        self.rail["sources"]["ALT.2"] = {**self.source, "return": "ALT.1"}
        self.assertEqual(self.result("review")["comparisons"], [])
        self.doc["components"]["m2"] = part("M2", "MEM-B", {"8": "x", "4": "g"})
        self.rules["rails"]["other"] = {"sources": {"ALT.2": self.rail["sources"].pop("ALT.2")},
                                        "loads": {"M2.8": {**self.load, "return": "M2.4"}}}
        self.assertIn("x: merged_rails", self.result("fail")["errors"])

    def test_invalid_intent(self):
        for v in ([3.3, 3.3], [3, 2], [True, 2], [1, float("inf")], [1], "3V"):
            with self.subTest(v=v), self.assertRaises(ValueError):
                self.source["window_v"] = v
                check(self.doc, self.rules)
        self.source["window_v"] = [3, 3.5]
        for change in ({"basis": ""}, {"device": ""}, {"typo": "Out"}, {"return": "?"}):
            self.rail["sources"]["REG.2"] = {**self.source, **change}
            with self.assertRaises(ValueError):
                check(self.doc, self.rules)
        self.rail["sources"]["REG.2"] = self.source
        self.rail["other"] = ["REG.2"]
        with self.assertRaises(ValueError):
            check(self.doc, self.rules)

    def test_cli_reads_strict_json_and_reports_exit_codes(self):
        argv = ["check_rails.py", "--netlist", "net", "--rules", "rules"]
        for value, status, code in (([3.1, 3.4], "pass", 0), ([3, 3.6], "review", 1),
                                    ([2, 3], "fail", 1), ([3, 3], "invalid", 2)):
            self.source["window_v"] = value
            inputs = [json.dumps(obj).encode() for obj in (self.doc, self.rules)]
            out = StringIO()
            with patch.object(sys, "argv", argv), patch.object(Path, "read_bytes", side_effect=inputs), redirect_stdout(out):
                self.assertEqual(main(), code)
            report = json.loads(out.getvalue())
            self.assertEqual(report["status"], status)
            if code != 2:
                self.assertEqual(len(report["netlist_sha256"]), 64)
                self.assertEqual(len(report["rules_sha256"]), 64)


def replay(path):
    doc, digest = read_json(path)
    row = check(doc, example("rails"))["rails"]["logic"]
    test = unittest.TestCase()
    test.assertEqual(row["status"], "fail")
    test.assertEqual({c["load"]: c["reason"] for c in row["comparisons"]},
                     {"U7.8": "disjoint_voltage", "BUZ1.1": "disjoint_voltage",
                      "U8.8": "zero_margin", "U3.19": "missing_range"})
    test.assertEqual(len(row["unclassified"]["VDD"]), 32)
    print(json.dumps(dict(netlist_sha256=digest, logic=row), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--netlist")
    args, rest = parser.parse_known_args()
    if args.netlist:
        replay(args.netlist)
    unittest.main(argv=[sys.argv[0], *rest])

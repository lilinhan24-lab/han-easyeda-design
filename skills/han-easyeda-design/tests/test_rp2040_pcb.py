"""Offline checks for audit_rp2040_pcb.py. Synthetic changes stay in memory."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import unittest

import audit_rp2040_pcb as audit

FIXTURE = audit.DEFAULT


class PcbChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if FIXTURE is None:
            raise unittest.SkipTest("provide --fixture or HAN_EASYEDA_FIXTURE for archived RP2040 inputs")
        root = FIXTURE / "original" / (audit.STEM + "_public")
        pcb = audit.sexpr((root / (audit.STEM + ".kicad_pcb")).read_bytes())
        cls.native = {audit.ref(f): f for f in audit.parts(pcb, "footprint")}
        cls.package = FIXTURE / "evidence" / "rp2040-repaired-final.epro2"
        cls.data = cls.package.read_bytes()
        if audit.hashlib.sha256(cls.data).hexdigest() != audit.ARCHIVE:
            raise ValueError("需要 2026-12-10 的原归档样本")

    def run_cli(self, *flags):
        result = subprocess.run(
            [sys.executable, "-B", audit.__file__, "--fixture", FIXTURE, "--json", *flags],
            capture_output=True, encoding="utf-8", check=False)
        doc = json.loads(result.stdout)
        self.assertEqual(result.returncode, doc["exit_code"], result.stderr)
        return doc

    def test_archived_failures_are_detected(self):
        doc = self.run_cli()
        self.assertEqual(doc["exit_code"], 1)
        checks = {r["check"]: r["status"] for r in doc["checks"]}
        for item in ("MH1 NPTH", "MH2 L1 铺铜", "MH3 L2 禁铺铜规则", "MH4 L2 铺铜",
                     "逐焊盘匹配与独立连接", "Track/Track", "最小线宽", "默认线宽", "USB_DIFF_90"):
            self.assertEqual(checks[item], "fail", item)
        for item in ("POURED", "焊盘网络分组", "过孔网络和几何", "走线中心线", "现有直线几何",
                     "USB_D+ 局部地铜覆盖", "USB_D- 局部地铜覆盖", "+3V3 内孔 1", "+3V3 内孔 2"):
            self.assertEqual(checks[item], "pass", item)
        self.assertEqual(checks["R2 DNP"], "unknown")

    def test_no_implicit_exports_with_explicit_project(self):
        doc = self.run_cli("--project", self.package)
        self.assertEqual(len(doc["inputs"]), 4)
        uncertain = [r["check"] for r in doc["checks"] if r["status"] == "unknown"]
        self.assertTrue(all(key in uncertain for key in audit.EXPORTS))
        bad = self.run_cli("--project", self.package.parent / "does-not-exist.epro2")
        self.assertEqual(bad["exit_code"], 2)

    def test_mechanical_correction_still_requires_refill(self):
        board = audit.Board(self.data)
        copper = audit.stored_copper(audit.Report(), board)
        cleared = copper.copy()
        for r in ("MH1", "MH2", "MH3", "MH4"):
            _, _, fp = board.components[r]
            fp["PAD"]["mock"] = dict(layerId=12, plated=False, centerX=0, centerY=0,
                                     hole=dict(holeType="ROUND", width=2.75/audit.MIL, height=2.75/audit.MIL))
            for layer in (1, 2):
                fp["REGION"][str(layer)] = dict(
                    regionType="PROHIBIT", layerId=layer, prohibitType=["COPPER"],
                    path=[["CIRCLE", 0, 0, 3/audit.MIL]])
            circle = audit.Point(audit.xy(self.native[r])).buffer(3, quad_segs=256)
            cleared = {k: v.difference(circle) for k, v in cleared.items()}
        for actual, fails in ((copper, 8), (cleared, 0)):
            report = audit.Report()
            audit.mounts(report, self.native, board, actual)
            self.assertEqual(len(report.rows), 20)
            self.assertEqual(sum(x["status"] == "fail" for x in report.rows), fails)
            self.assertFalse(any(x["status"] == "unknown" for x in report.rows))
        board.pcb["POURED"].clear()
        self.assertIsNone(audit.stored_copper(audit.Report(), board))

    def test_duplicate_numbers_match_by_type_and_position(self):
        board = audit.Board(self.data)
        for r, ids in {"J1": ("ie26", "ie28", "ie32", "ie33"), "U3": ("ie94",)}.items():
            for uid in ids:
                board.components[r][2]["PAD"][uid]["connectMode"] = None
        report = audit.Report()
        audit.pads(report, self.native, board, {})
        self.assertTrue(all(x["status"] == "pass" for x in report.rows))
        # One of the plated pads also numbered U3.57 must still be DIRECT.
        board.components["U3"][2]["PAD"]["ie93"]["connectMode"] = None
        report = audit.Report()
        audit.pads(report, self.native, board, {})
        self.assertTrue(any(x["status"] == "fail" and "ie93" in x["detail"] for x in report.rows))

    def test_usb_binding_needs_matching_defaults_and_polarity(self):
        pcb = audit.Board(self.data).pcb
        exports = {"rules": json.loads((FIXTURE / "evidence" / "repair-final-rules.json").read_bytes()),
                   "pcb_netlist": {"differentialPair": {"USB": ["USB_D+", "USB_D-"]}}}
        plus, minus = (pcb["NET"]['["NET","' + name + '"]'] for name in audit.USB)
        plus.update(differentialName="USB", isPositiveNet=True)
        minus.update(differentialName="USB", isPositiveNet=False)
        pcb["RULE_SELECTOR"]['["RULE_SELECTOR",["DIFF_PAIR","USB"]]'] = {
            "ruleKeyValue": {"DIFFER_ENTAIL": "differentialPair"}}
        context = pcb["RULE"]['["RULE","DIFFER_ENTAIL","differentialPair"]']["ruleContext"]
        api = exports["rules"]["config"]["Physics"]["Differential Pair"]["differentialPair"]["form"]
        context["stroWidth"]["content"][0]["stroDef"] = .8/audit.MIL
        context["spacing"]["content"][0]["spacDef"] = .15/audit.MIL
        api["strokeWidthTables"]["data"]["1"]["defaultValue"] = .8
        api["diffPairSpacingTables"]["data"]["1"]["defaultValue"] = .15
        for positive, width, status in ((True, .8, "pass"), (False, .8, "fail"), (True, .2, "fail")):
            plus["isPositiveNet"] = positive
            api["strokeWidthTables"]["data"]["1"]["defaultValue"] = width
            report = audit.Report()
            audit.usb_rule(report, pcb, {"diff_pair_width": .8, "diff_pair_gap": .15}, exports)
            self.assertEqual(report.rows[-1]["status"], status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=FIXTURE,
                        help="external archive root, defaults to HAN_EASYEDA_FIXTURE")
    args, remaining = parser.parse_known_args()
    FIXTURE = args.fixture
    unittest.main(argv=[sys.argv[0], *remaining])

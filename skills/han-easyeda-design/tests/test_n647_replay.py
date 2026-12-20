"""Offline replay of the 2026-12-13 four-page Pro design. No editor access."""
import argparse
from collections import Counter
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import auto_place
import check_build
import check_land_pattern as land
import check_roles as roles
import check_sch_grid
import check_stackup
from check_schematic import read_json, index_netlist

CASE = None


class FourPageArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if CASE is None:
            raise unittest.SkipTest("pass --fixture pointing to the original N647 trial")
        cls.export = CASE / "final-export"
        cls.raw = (cls.export / "board.epro2").read_bytes()

    def read(self, name):
        return read_json(CASE / name)[0]

    def test_page_binding_and_pin_coverage(self):
        sch, pcb = self.read("sch-final.json"), self.read("final-export/pcb-netlist.json")
        self.assertTrue(sch["projectId"] and sch["projectId"] == pcb["projectId"])
        r = roles.reconcile(roles.inventory(sch, "sch"), roles.inventory(pcb, "pcb"),
                            roles.source_objects(self.raw))
        self.assertEqual(sorted(r["page_counts"].values()), [2, 10, 15, 23])
        self.assertFalse(r["sch_only"] or r["pcb_only"] or r["transfer_differences"])
        props, pins, nets = index_netlist(sch)
        self.assertEqual((len(props), len(pins), len(nets), list(pins.values()).count("")), (50,316,38,134))
        self.assertEqual(pins, {part["props"]["Designator"]+"."+number: pin["net"]
                               for part in pcb["components"].values()
                               for number, pin in part["pinInfoMap"].items() if number})

    def test_grid_drc_correspondence(self):
        pages = [(p.name, p.read_text("utf-8-sig")) for p in CASE.glob("page?-pre.esch")]
        r = check_sch_grid.scan(pages, 5, drc=self.read("sch-drc.json"))
        self.assertFalse(r["drc_only"] or r["scan_only"])
        self.assertEqual(Counter(i["kind"] for i in r["issues"]), {"COMPONENT":23, "WIRE":67})
        import zipfile
        with zipfile.ZipFile(self.export / "board.epro2") as z:
            name, = [x for x in z.namelist() if x.endswith(".epru")]
            pages = [(name, z.read(name).decode("utf-8-sig"))]
        r = check_sch_grid.scan(pages, 5, drc=self.read("sch-check.json"))
        self.assertEqual((r["status"],len(r["pages"])), ("on_grid",4))

    def test_header_and_stencil_are_separate(self):
        intent = self.read("jcam-dims.json")
        old = land.pads_from_source((CASE / "jcam-before.efoo").read_bytes())[1]
        self.assertIn("width", land.compare(intent, old, .0001)["by_field"])
        for actual in [land.pads_from_source((CASE/"jcam-final.efoo").read_bytes())[1],
                       land.pads_from_source(self.raw, "JCAM")[1]]:
            report = land.compare(intent, actual, .0001)
            self.assertEqual((report["found"],report["by_field"]), (24, {"topPasteExpansion":22}))
            self.assertEqual(report["status"], "review")

    def test_port_before_and_after_turn(self):
        # This 1 mm maximum is a replay assumption specific to this test, not a design rule.
        spec = {"JPOWER":{"opening":[0, -3.6/.0254], "outward":[0,-1],
                          "edge":"right", "max_inset":1/.0254}}
        x,y,angle = self.read("positions.json")["JPOWER"]
        outline = self.read("layout-check.json")["outline"]
        with self.assertRaisesRegex(ValueError, "does not face"):
            auto_place.check_edge_ports(outline, {"JPOWER":[x/.0254,y/.0254,angle]}, spec)
        measured = self.read("final-export/draw-readback.json")["placements"]
        r = auto_place.check_edge_ports(outline, measured, spec)
        self.assertAlmostEqual(r["JPOWER"]["inset_mil"]*.0254, .95)

    def test_stack_cannot_be_verified_by_copper_count(self):
        target = (CASE/"stack-target.epcb").read_bytes()
        uid = self.read("ids.json")["pcb"]
        for saved in [self.raw,(CASE/"restart.epcb").read_bytes()]:
            r = check_stackup.check_stackup(target, saved, 4, uid)
            self.assertEqual(r["status"], "fail")
        fixed = (self.export/"N647-IMX335_3313.epro2").read_bytes()
        self.assertEqual(check_stackup.check_stackup(target,fixed,4,uid)["status"],"pass")

    def test_csi_geometry_and_margin_are_distinct(self):
        layout=self.read("layout-check.json")
        pins=['CSI_CKP','CSI_CKN','CSI_D0P','CSI_D0N','CSI_D1P','CSI_D1N']
        for margin in (0,.1):
            layout['reference_check']=dict(protect_return=pins,ground='GND',return_margin=margin/.0254)
            r=check_build.check_build(self.export,self.read('ids.json'),layout,
                                      self.read('final-export/draw-readback.json'))
            self.assertEqual(r['status'],'review')
            self.assertEqual(r['geometry_status'],'review' if margin else 'match')
            g=r['gerber']['pour_check']
            self.assertEqual(sum(layer['track_segments'] for layer in g['layers'].values()),429)
            self.assertEqual(sum(layer['regions'] for layer in g['layers'].values()),22)
            self.assertEqual(len(g['protected_paths']),64)
            self.assertEqual(g['reference_check'],'review' if margin else 'screened')
            if margin:
                fault,=[x for x in g['protected_paths'] if x['residual_mm2']>0]
                self.assertEqual((fault['net'],fault['route']),('CSI_D0P',24))
                self.assertEqual(fault['gaps'][0]['nearest_via']['net'],'CAM_SDA_1V8')

    def test_wire_equivalence_does_not_clear_stale_pour_receipt(self):
        for receipt,status in (("draw.json","review"),("final-export/draw-readback.json","match")):
            r = check_build.check_build(self.export,self.read("ids.json"),
                                        self.read("layout-check.json"),self.read(receipt))
            self.assertEqual(r["status"], status)
            self.assertEqual(bool(r["review"]), status=="review")
            for side in ("draw","saved"):
                audit = r["route_comparison"][side]
                self.assertEqual((audit["groups"],len(audit["event_deltas"])),(70,6))
                self.assertTrue(all(x["status"]=="equivalent" for x in audit["event_deltas"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, required=True)
    CASE = parser.parse_args().fixture
    unittest.main(argv=sys.argv[:1], verbosity=2)

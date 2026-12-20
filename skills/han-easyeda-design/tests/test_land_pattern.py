"""Small in-memory archives distinguish PCB lookup from a project-wide SCH audit."""
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_land_pattern as land


def record(kind, uid, **body):
    return (json.dumps(dict(type=kind, id=uid)) + "||" + json.dumps(body) + "|\n").encode()


def doc(kind, uid):
    return record("DOCHEAD", "", docType=kind, uuid=uid)


def archive(*documents):
    with BytesIO() as buf:
        with ZipFile(buf, "w") as z:
            z.writestr("board.epru", b"".join(documents))
        return buf.getvalue()


SPEC = {"1": dict(centerX=1, centerY=2, defaultPad=dict(padType="RECT", width=10, height=20))}
FP = doc("FOOTPRINT", "fp") + record("PAD", "p", layerId=1, num="1", **SPEC["1"])
PCB = (doc("PCB", "b1") + record("COMPONENT", "e1", attrs={"Unique ID": "id1"})
       + record("ATTR", "d", parentId="e1", key="Designator", value="J1")
       + record("ATTR", "f", parentId="e1", key="Footprint", value="fp"))


class LandChecks(unittest.TestCase):
    def test_omitted_rotation_recorded_not_null_or_nonzero(self):
        _, pads = land.pads_from_source(FP)
        report = land.compare(SPEC, pads, 0)
        self.assertEqual((report["status"], report["angle_defaulted_zero"]), ("match", ["1"]))
        self.assertEqual(land.compare({"1": dict(SPEC["1"], padAngle=90)}, pads, 0)["status"], "review")
        for value in (None, False, "0", 90, float("inf")):
            pads["1"]["padAngle"] = value
            self.assertEqual(land.compare(SPEC, pads, 0)["by_field"], {"padAngle": 1})
        pads["1"]["padAngle"] = -360
        self.assertEqual(land.compare(SPEC, pads, 0)["status"], "match")

    def test_multi_unit_schematic_has_no_effect_on_pcb_footprint(self):
        sch = doc("SCH_PAGE", "s") + b"".join(record("COMPONENT", uid,
            attrs={"Designator": "U1"}) for uid in ("a", "b"))
        fp, pads = land.pads_from_source(archive(sch, PCB, FP), "J1")
        self.assertEqual((fp, land.compare(SPEC, pads, 0)["status"]), ("fp", "match"))

    def test_multi_board_requires_exact_selection(self):
        second = doc("PCB", "b2") + record("COMPONENT", "e1",
            attrs={"Designator": "J1", "Unique ID": "id1", "Footprint": "other"})
        source = archive(PCB, second, FP)
        fp, _ = land.pads_from_source(source, "J1", "b1")
        self.assertEqual(fp, "fp")
        for pcb in (None, "b2", "foreign"):
            with self.assertRaises(ValueError):
                land.pads_from_source(source, "J1", pcb)
        with self.assertRaises(ValueError):
            land.pads_from_source(archive(PCB, PCB, FP), "J1", "b1")

    def test_ambiguous_or_broken_physical_identity_is_rejected(self):
        for extra in (record("COMPONENT", "e2", attrs={"Designator": "J1", "Unique ID": "id2"}),
                      record("COMPONENT", "e2", attrs={"Designator": "J2", "Unique ID": "id1"}),
                      record("ATTR", "u", parentId="e1", key="Unique ID", value="foreign"),
                      record("ATTR", "a", parentId="e1", key="Footprint", value="other"),
                      record("ATTR", "d2", parentId="e2", key="Designator", value="J2"),
                      FP):
            with self.assertRaises(ValueError):
                land.pads_from_source(archive(PCB, extra, FP), "J1")
        with self.assertRaises(ValueError):
            land.pads_from_source(archive(PCB.replace(b'"id1"',b'null'), FP), "J1")


if __name__ == "__main__":
    unittest.main()

"""Offline ngspice driver tests. Pass --exe and --model to replay TI runs too."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import analog_spice as spice


VALUES = {"R1": 30000, "R2": 10000, "R3": 51000, "R4": 51000,
          "C1": 4.7e-9, "C2": 2.2e-9, "C3": 1e-7, "C4": 1e-7, "C5": 1e-6}


def parse(kind, rows):
    text = spice.RUNS[kind][2] + "\n" + "\n".join(" ".join(map(str, r)) for r in rows)
    return spice._parse(kind, text, f"No. of Data Rows : {len(rows)}")


def pulse():
    # Independent 1 us grid, including both 5 us ramps.
    for i in range(7001):
        if i <= 1000 or i >= 4010:
            src = .25
        elif i < 1005:
            src = .25 + .14 * (i - 1000)
        elif i <= 4005:
            src = .95
        else:
            src = .95 - .14 * (i - 4005)
        yield [i * 1e-6, src, src * 4, src * 4]


class SpiceFixture(unittest.TestCase):
    def test_explicit_nodes_and_bias(self):
        dc = spice._deck("dc", VALUES, 5000, .8)
        ac = spice._deck("ac", VALUES, 0, .8)
        tran = spice._deck("tran", VALUES, 5000, .5)
        for text in (dc, ac, tran):
            for line in ("XU1 VIN FB VCC 0 AMP TLV9062", "XU2 LP VOUT VCC 0 VOUT TLV9062",
                         "R1 AMP FB 30000", "R2 FB 0 10000", "R3 AMP MID 51000",
                         "R4 MID LP 51000", "C1 MID VOUT 4.7e-09", "C2 LP 0 2.2e-09",
                         "C3 VCC 0 1e-07", "C4 VCC 0 1e-07", "C5 VCC 0 1e-06",
                         "VDD VCC 0 dc 5", ".temp 25", "RL VOUT 0 100k", "CL VOUT 0 20p",
                         "optran 1 0 0 0 0 0"):
                self.assertIn(line, text.splitlines())
        self.assertIn("Rs SRC VIN 5000", dc)
        self.assertIn("dc Vsrc 0.25 0.95 0.025", dc)
        self.assertIn("Vshort SRC VIN 0", ac)
        self.assertIn("Vsrc SRC 0 dc 0.575 ac 1", ac)
        self.assertIn("v(xu1.clamp)=2.3", ac)
        self.assertNotIn("PULSE", dc + ac)
        self.assertIn("v(xu1.clamp)=0.5", tran)
        self.assertIn("PULSE(0.25 0.95 1m 5u 5u 3m 8m)", tran)

    def test_untrusted_or_incomplete_inputs_never_launch(self):
        with TemporaryDirectory() as root, patch.object(subprocess, "run") as run:
            for case in (VALUES, {**VALUES, "R1": True}, {**VALUES, "C2": float("nan")},
                         {**VALUES, "C2": 0}, {**VALUES, "C1": "1n\n.end"}, {}, {**VALUES, "X": 1}):
                with self.assertRaises(ValueError):
                    spice.simulate(sys.executable, __file__, root, case)
            with self.assertRaises(ValueError):
                spice.simulate(sys.executable, __file__, root, VALUES, rs=-1)
            run.assert_not_called()
            self.assertFalse(list(Path(root).iterdir()))

    def test_reject_solver_warnings_even_with_zero_exit_code(self):
        for log in ("Warning: singular matrix", "Error: timestep too small", "dc simulation(s) aborted",
                    "Note: Transient op started", "DC solution failed"):
            with self.assertRaises(RuntimeError):
                spice._parse("dc", "", log)

    def test_sweep_and_table_integrity(self):
        dc = [[.25 + i / 40, 1, 1] for i in range(29)]
        ac = [[10 ** (i * .01), 12, 12] for i in range(601)]
        self.assertEqual(parse("dc", dc), dc)
        self.assertEqual(parse("ac", ac), ac)
        for bad in (dc[:-1], dc[::-1], dc[:1] + dc, [[.25, 1]] + dc[1:],
                    [[.25, float("inf"), 1]] + dc[1:]):
            with self.assertRaises(ValueError):
                parse("dc", bad)
        with self.assertRaises(ValueError):
            parse("ac", [[1.001, 12, 12]] + ac[1:])
        with self.assertRaises(ValueError):
            spice._parse("ac", "frequency db(v(vout)) db(v(amp))\n", "")
        with self.assertRaises(ValueError):
            spice._parse("dc", "v-sweep v(amp) v(vout)\n0.25 1 1", "No. of Data Rows : 29")

    def test_detect_pulse_and_initial_state_failures(self):
        trace = list(pulse())
        data = {"dc": [[.25, 1, 1], [.95, 3.8, 3.8]], "tran": parse("tran", trace)}
        spice._check_response(data)
        for bad in (trace[:-1], trace[:1001] + trace[1003:],
                    [[t, .25, a, b] for t, src, a, b in trace]):
            with self.assertRaises(ValueError):
                parse("tran", bad)
        data["tran"][0][-1] = .05
        with self.assertRaises(ValueError):
            spice._check_response(data)
        data["tran"] = [[t, s, a, 1] for t, s, a, _ in trace]
        with self.assertRaises(ValueError):
            spice._check_response(data)

    def test_isolation_and_error_log(self):
        def fake(args, *, cwd, **kwargs):
            self.assertEqual((cwd / ".spiceinit").read_text().strip(), "set ngbehavior=ps")
            self.assertEqual((cwd / "tlv9062.lib").read_bytes(), b"test fixture")
            self.assertFalse((cwd / "dc.csv").exists())
            (cwd / "dc.log").write_text("Compatibility modes selected: ps\n")
            return subprocess.CompletedProcess(args, 0, b"", b"Warning: singular matrix")

        with TemporaryDirectory() as root, patch.object(subprocess, "run", side_effect=fake):
            model = Path(root) / "model.lib"
            model.write_bytes(b"test fixture")
            out = Path(root) / "case"
            with patch.object(spice, "MODEL_SHA256", spice.sha256(model.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(RuntimeError, "singular matrix"):
                    spice.simulate(sys.executable, model, out, VALUES)
                with self.assertRaises(FileExistsError):
                    spice.simulate(sys.executable, model, out, VALUES)
            self.assertIn("Warning", (out / "dc.log").read_text())
            self.assertFalse((out / "tlv9062.lib").exists())


def replay(exe, model):
    with TemporaryDirectory() as root:
        a, b = [spice.simulate(exe, model, Path(root) / str(g), VALUES, guess=g) for g in (.8, .5)]
        case = unittest.TestCase()
        for kind in ("dc", "ac"):
            case.assertEqual(len(a[kind]), len(b[kind]))
            for left, right in zip(a[kind], b[kind]):
                for x, y in zip(left, right):
                    case.assertAlmostEqual(x, y, delta=1e-6)
        for result in (a, b):
            case.assertAlmostEqual(result["dc"][0][2], 1.000188, delta=1e-4)
            case.assertAlmostEqual(result["dc"][-1][2], 3.801419, delta=1e-4)
            case.assertAlmostEqual(result["ac"][300][2], 9.03583, delta=1e-3)
            case.assertAlmostEqual(max(r[-1] for r in result["tran"]), 3.94947, delta=.001)
        print("TI model replay passed at both initial guesses")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    if bool(args.exe) != bool(args.model):
        parser.error("Use --exe and --model together")
    if args.exe:
        replay(args.exe, args.model)
    unittest.main(argv=[sys.argv[0]])

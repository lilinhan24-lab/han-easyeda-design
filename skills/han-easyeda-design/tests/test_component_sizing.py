"""Analytic and independently calculated checks for passive component sizing."""
from copy import deepcopy
import itertools
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from component_sizing import evaluate


def resistor(ref, values, tol=0, budget=100):
    return dict(ref=ref, candidates_ohm=values, tol_pct=tol, max_power_mw=budget)


def led():
    return dict(kind="led_series", supply_v=[3.1, 3.5], forward_v=[1.8, 2.1],
                current_ma=[2, 5], **resistor("R5", [330, 390, 510], 1, 50))


def divider():
    return dict(kind="loaded_divider", supply_v=[5, 5], load_ohm=[10000, 10000],
                output_v=[2.45, 2.55], top=resistor("R1", [10000, 5000]),
                bottom=resistor("R2", [10000]))


class Sizing(unittest.TestCase):
    def test_led_limits_and_ranking_independence(self):
        request = led()
        original = deepcopy(request)
        out = evaluate(request)
        self.assertEqual(request, original)
        self.assertEqual(out["status"], "feasible")
        self.assertAlmostEqual(out["nominal_range_ohm"][0], 1700 / 5 / .99)
        self.assertAlmostEqual(out["nominal_range_ohm"][1], 1000 / 2 / 1.01)
        rows = out["candidates"]
        self.assertEqual([r["pass"] for r in rows], [False, True, False])
        self.assertEqual(rows[1]["values_ohm"], {"R5": 390})
        self.assertAlmostEqual(rows[1]["power_max_mw"]["R5"], 1000 * 1.7**2 / (390 * .99))
        self.assertGreater(rows[0]["current_ma"][1], 5)
        self.assertLess(rows[2]["current_ma"][0], 2)
        self.assertTrue(all(bool(r["reasons"]) != r["pass"] for r in rows))

    def test_max_power_can_remove_the_whole_led_interval(self):
        out = evaluate(dict(led(), max_power_mw=5))
        self.assertIsNone(out["nominal_range_ohm"])
        self.assertEqual(out["status"], "no_match")
        for row in out["candidates"]:
            self.assertTrue(any("power" in reason for reason in row["reasons"]))

    def test_no_forward_headroom_is_distinct_from_missing_stock(self):
        dark = evaluate(dict(led(), supply_v=[1.5, 1.7]))
        self.assertEqual(dark["candidates"][0]["current_ma"], [0, 0])
        self.assertIsNone(dark["nominal_range_ohm"])
        absent = evaluate(dict(led(), candidates_ohm=[330, 510]))
        self.assertEqual(absent["status"], "no_match")
        self.assertIsNotNone(absent["nominal_range_ohm"])
        self.assertNotEqual(dark["reason"], absent["reason"])

    def test_exact_decimal_thresholds_are_inclusive(self):
        out = evaluate(dict(led(), supply_v=[3.3, 3.3], forward_v=[1.8, 1.8],
                            current_ma=[5, 5], tol_pct=0, candidates_ohm=[300], max_power_mw=7.5))
        self.assertEqual(out["nominal_range_ohm"], [300, 300])
        self.assertTrue(out["candidates"][0]["pass"])

    def test_load_changes_which_divider_passes(self):
        first, second = evaluate(divider())["candidates"]
        self.assertFalse(first["pass"])
        self.assertAlmostEqual(first["output_v"][0], 5 / 3)
        self.assertTrue(second["pass"])
        self.assertEqual(second["values_ohm"], {"R1": 5000, "R2": 10000})
        self.assertEqual(second["input_current_ma"], [.5, .5])
        self.assertEqual(second["output_v"], [2.5, 2.5])
        out = evaluate(dict(divider(), max_input_ma=.49))
        self.assertEqual(out["status"], "no_match")

    def test_open_load_and_both_candidate_lists(self):
        out = evaluate(dict(divider(), load_ohm=[10000, None], bottom=resistor("R2",[5000,10000])))
        self.assertEqual(len(out["candidates"]), 4)
        self.assertEqual(out["status"], "no_match")
        self.assertEqual(out["candidates"][1]["output_v"][1], 2.5)
        self.assertGreater(out["candidates"][-1]["output_v"][1], 2.55)

    def test_top_power_extremum_inside_tolerance_band(self):
        spec = dict(divider(), supply_v=[10, 10], output_v=[0, 10], load_ohm=[2000, 2000],
                    top=resistor("R1", [1000], 20, 24.9), bottom=resistor("R2", [2000]))
        row, = evaluate(spec)["candidates"]
        self.assertFalse(row["pass"])
        self.assertEqual(row["power_max_mw"]["R1"], 25)
        self.assertEqual(row["peak_at_ohm"]["R1"], 1000)
        for r in [800, 1200]:
            self.assertLess(100000 * r / (r + 1000)**2, 24.9)

    def test_bottom_power_extremum_inside_tolerance_band(self):
        spec = dict(divider(), supply_v=[10, 10], output_v=[0, 10], load_ohm=[2000, 2000],
                    top=resistor("R1", [2000]), bottom=resistor("R2", [1000], 20, 6.22))
        row, = evaluate(spec)["candidates"]
        self.assertFalse(row["pass"])
        self.assertEqual(row["power_max_mw"]["R2"], 6.25)
        self.assertEqual(row["peak_at_ohm"]["R2"], 1000)

    def test_divider_encloses_independent_dc_sweep(self):
        for load_hi in [3600, None]:
            spec = dict(divider(), supply_v=[3, 4], output_v=[0, 4], load_ohm=[800, load_hi],
                        top=resistor("R1", [1200], 10), bottom=resistor("R2", [1800], 5))
            row, = evaluate(spec)["candidates"]
            volts, currents = [], []
            for v, rt, rb, rl in itertools.product([3,3.5,4], [1080,1200,1320],
                                                     [1710,1800,1890], [800,1000,load_hi]):
                vout = (v / rt) / (1/rt + 1/rb + (1/rl if rl else 0))
                volts.append(vout)
                currents.append(1000*(v-vout)/rt)
                self.assertLessEqual((v-vout)**2/rt*1000, row["power_max_mw"]["R1"]+1e-12)
                self.assertLessEqual(vout**2/rb*1000, row["power_max_mw"]["R2"]+1e-12)
            for i, fn in enumerate([min,max]):
                self.assertAlmostEqual(row["output_v"][i], fn(volts))
                self.assertAlmostEqual(row["input_current_ma"][i], fn(currents))

    def test_missing_ambiguous_or_nonphysical_input_is_rejected(self):
        cases = [dict(led(), tol_pct=x) for x in (False,100,-.01,float("nan"))]
        cases += [dict(led(), candidates_ohm=x) for x in ([100,100.0], [0], [True], [], ["390"])]
        cases += [dict(led(), current_ma=[0,2]), dict(led(), forward_v=[3,2]),
                  dict(led(), max_power_mw=float("inf")), dict(led(), spare=1), {},
                  dict(divider(), bottom=resistor("R1",[300])), dict(divider(), load_ohm=[0,10]),
                  dict(divider(), max_input_ma=-.1), dict(divider(), supply_v=[-1,1])]
        bad = led()
        del bad["forward_v"]
        for spec in cases + [bad]:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                evaluate(spec)

    def test_cli_exit_codes_and_duplicate_keys(self):
        exe = ROOT / "scripts" / "component_sizing.py"
        with TemporaryDirectory() as folder:
            src = Path(folder) / "input.json"
            for data, code in ((json.dumps(led()), 0), (json.dumps(dict(led(), candidates_ohm=[330])), 1),
                               (json.dumps(led())[:-1]+',"ref":"R2"}', 2)):
                src.write_text(data, encoding="utf-8-sig")
                result = subprocess.run([sys.executable, "-B", str(exe), str(src)],
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                doc = json.loads(result.stdout)
                self.assertEqual(doc["status"], ["feasible","no_match","invalid"][code])
                if code != 2:
                    self.assertEqual(len(doc["spec_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()

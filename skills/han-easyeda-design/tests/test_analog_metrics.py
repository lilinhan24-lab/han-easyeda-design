"""Synthetic sweeps have deliberately sparse samples and analytically known metrics."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from analog_metrics import measure


def synthetic():
    dc = [[.25 + .025*i, -9., 1.01 + .1*i] for i in range(29)]
    dc[14][-1] = 2.421  # worst error is in the interior, not at the endpoints
    ac = [[f, -9., 12. + db] for f, db in [
        (1, 0), (200, -.1), (800, -.9), (1000, -2.0103), (4000, -4.0103),
        (10000, -40), (20000, -35), (100000, -45), (1000000, -99)]]
    # Ring after first entry into BOTH bands. Last values differ from the DC endpoints.
    tran = [[t, .95 if .001 < t <= .004005 else .25, -9., v] for t, v in [
        (0, 1.01), (.001, 1.01), (.0013, 3.81), (.0015, 3.95), (.00162, 3.82),
        (.004, 3.8), (.004005, 3.81), (.0043, 1.01), (.0047, .926),
        (.004805, 1.02), (.007, 1.015)]]
    return dict(dc=dc, ac=ac, tran=tran)


class TestAnalogMetrics(unittest.TestCase):
    def setUp(self):
        self.b = json.loads((ROOT / "assets/analog-brief.json").read_text(encoding="utf-8"))
        self.data = synthetic()

    def test_last_reentry_and_dc_based_overshoot(self):
        original = deepcopy((self.data, self.b))
        got = measure(self.data, self.b)
        expected = dict(dc_mv=21, pass_db=.5, stop_db=35, cutoff_hz=2000, rise_pct=5,
                        fall_pct=3, rise_ms=.62, fall_ms=.8, min_v=.926, max_v=3.95)
        self.assertEqual(got.keys(), expected.keys())
        for k, value in expected.items():
            with self.subTest(metric=k):
                self.assertIs(type(got[k]), float)
                self.assertAlmostEqual(got[k], value, places=9)
        self.assertEqual(original, (self.data, self.b))

    def test_passband_peak_and_relative_reference(self):
        self.data["ac"][1][-1] = 12.8
        for row in self.data["ac"]:
            row[-1] -= 23.
        got = measure(self.data, self.b)
        self.assertAlmostEqual(got["pass_db"], .8)
        self.assertAlmostEqual(got["stop_db"], 35)

    def test_interpolate_both_stop_edges_and_ignore_out_of_band(self):
        for left, right, expected in [(-10, -30, 25), (-30, -20, 30)]:
            self.data["ac"][5:] = [[f, 0., 12. + db] for f, db in [
                (5000, left), (20000, -40), (50000, -40), (200000, right)]]
            self.assertAlmostEqual(measure(self.data, self.b)["stop_db"], expected)

    def test_stopband_amplification_never_relabelled_as_attenuation(self):
        self.data["ac"][5][-1] = 60
        self.assertEqual(measure(self.data, self.b)["stop_db"], -48)

    def test_no_overshoot(self):
        for row in self.data["tran"]:
            row[-1] = min(3.8, max(1.02, row[-1]))
        got = measure(self.data, self.b)
        self.assertEqual(got["rise_pct"], 0.)
        self.assertEqual(got["fall_pct"], 0.)

    def test_unsettled_at_either_window_end(self):
        for i, name in [(5, "rise"), (-1, "fall")]:
            data = synthetic()
            data["tran"][i][-1] = 2.5
            with self.subTest(window=name), self.assertRaisesRegex(ValueError, name):
                measure(data, self.b)

    def test_no_crossing(self):
        for row in self.data["ac"]:
            row[-1] = 12.
        with self.assertRaisesRegex(ValueError, "crossing"):
            measure(self.data, self.b)

    def test_incomplete_or_invalid_sweeps(self):
        for key in ("dc", "ac", "tran"):
            for case in ("short", "duplicate", "nonfinite", "missing_column"):
                data = synthetic()
                rows = data[key]
                if case == "short":
                    del rows[-2:]
                elif case == "duplicate":
                    rows[1][0] = rows[0][0]
                elif case == "nonfinite":
                    rows[1][-1] = float('nan')
                else:
                    rows[1].pop()
                with self.subTest(key=key, case=case), self.assertRaises(ValueError):
                    measure(data, self.b)


if __name__ == "__main__":
    unittest.main()


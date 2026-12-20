"""Run actual router retries on a small, two-pad offline example."""
from math import dist
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from auto_route import route


class RouteGoals(unittest.TestCase):
    def setUp(self):
        self.plan = dict(pcb=dict(layers=2, outline=[[0,0],[0,120],[200,120],[200,0]]))
        self.layout = dict(layers=2, pads=[
            dict(ref=ref, number="1", net="A", x=x, y=60, layer=1, w=20, h=20)
            for ref,x in (("C1",42), ("U1",158))])
        self.cfg = dict(width=8, clearance=6, edge=10, hole=12, diameter=24,
                        grid=5, retry_grids=[2.5], attempts=1, ground=None)

    def test_length_rejection_can_reach_finer_grid(self):
        spans = []
        def check(solution):
            track, = solution["routes"]
            spans.append(dist(*track["points"]))
            if spans[-1] > 117:
                raise ValueError("path too long")

        coarse = route(self.plan, self.layout, self.cfg)
        self.assertEqual(dist(*coarse["routes"][0]["points"]), 120)
        chosen = route(self.plan, self.layout, self.cfg, verify_solution=check)
        self.assertEqual(spans, [120,115])
        self.assertEqual(dist(*chosen["routes"][0]["points"]), 115)

    def test_same_grid_retry_excludes_rejected_candidates_even_when_optimizing(self):
        for optimize in (False, True):
            seen = []
            def check(solution):
                seen.append(solution)
                if len(seen) != 2:
                    raise ValueError("reject this attempt")
            chosen = route(self.plan, self.layout, dict(self.cfg,attempts=3,optimize=optimize),
                           verify_solution=check)
            self.assertEqual(len(seen), 3 if optimize else 2)
            self.assertIs(chosen, seen[1])
            self.assertEqual(dist(*chosen["routes"][0]["points"]), 120)

    def test_all_rejected_reports_both_grids(self):
        def check(solution):
            raise ValueError("functional path rejected")
        with self.assertRaisesRegex(ValueError, "grid 5 .*functional path rejected.*grid 2.5 .*functional path rejected"):
            route(self.plan, self.layout, self.cfg, verify_solution=check)

    def test_unexpected_errors_propagate(self):
        def check(solution):
            raise KeyError("missing input")
        with self.assertRaisesRegex(KeyError, "missing input"):
            route(self.plan, self.layout, self.cfg, verify_solution=check)


if __name__ == "__main__":
    unittest.main()

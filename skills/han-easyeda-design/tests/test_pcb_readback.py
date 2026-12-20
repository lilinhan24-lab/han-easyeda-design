"""Regression tests for editor angles and changed trial ordering."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from placement_trials import _pose
from route_trials import order_by_endpoints

class RoundTrip(unittest.TestCase):
    def test_orthogonal_float_noise(self):
        self.assertEqual(_pose([1,2,-90.00000000000001]),(1,2,270))
        with self.assertRaises(ValueError): _pose([1,2,89.999])
    def test_same_supply_different_destinations(self):
        p=('VDD','U1.1','DISPLAY.2')
        b=('VDD','DISPLAY.2','BUZ1.1')
        self.assertEqual(order_by_endpoints([b,p],[p,b],[p,b]), [p,b])
        for trial in ([p], [p,p], [p,b,b], [p,('VDD','DISPLAY.2','BUZ1.2')]):
            with self.assertRaises(ValueError):order_by_endpoints([p,b],[p,b],trial)
        with self.assertRaises(ValueError):order_by_endpoints([p],[p,b],[p])


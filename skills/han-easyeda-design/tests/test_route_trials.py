"""Offline selection of proposed routes, no EDA calls or board writes."""
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from route_trials import rank, trial_orders, corridors, main, tighten


def pad(id_,net,x,y,layer=1):
    return [id_,net,x,y,12,12,layer,'RECT']


def trial(traces,vias=()):
    return dict(R=traces,V=list(vias),issues=[],fails=[])


class RoutingTrials(unittest.TestCase):
    def setUp(self):
        self.pads=[pad("U.1","A",0,0),pad("J.1","A",100,0),pad("U.2","GND",0,-40)]
        self.line=["A",1,8,[(0,0),(100,0)]]
        self.flat=trial([self.line])

    def rank(self,items,**kw):
        return rank(self.pads,items,gap=5,critical=['A'],**kw)

    def test_visual_picks_neat_diagonals_even_when_longer(self):
        self.pads[1][2:4]=[200,100]
        long_diag=trial([["A",1,8,[(0,0),(100,100),(200,100)]]])
        aligned=trial([["A",1,8,[(0,0),(90,0),(110,20),(110,80),(130,100),(200,100)]]])
        result=self.rank({"short":long_diag,"neat":aligned,"open":self.flat},visual_nets=["A"])
        self.assertEqual(result["best"],"neat")
        self.assertGreater(result["rows"][0]["length_mm"],result["rows"][1]["length_mm"])
        self.assertNotIn("visual_order",result["rows"][2])
        self.assertFalse(result["rows"][2]["eligible"])
        with self.assertRaises(ValueError):
            self.rank({"x":aligned},visual_nets=["unknown"])

    def test_visual_tie_keeps_input_order(self):
        same=self.rank({"z":self.flat,"a":self.flat},visual_nets=["A"])
        self.assertEqual(same["best"],"z")

    def test_orders_and_retry(self):
        names=list("ABCD")
        orders=trial_orders(names,['C'],limit=4,failed=['B'])
        self.assertEqual(orders[0],list("CBAD"))
        self.assertEqual(len({tuple(o) for o in orders}),4)
        self.assertTrue(all(o[0]=='C' and set(o)==set(names) for o in orders))
        self.assertEqual(trial_orders(names,names),[names])
        for invalid in (['Z'],['A','A']):
            with self.assertRaises(ValueError):
                trial_orders(names,invalid)

    def test_top_and_bottom_corridors(self):
        rows=[self.line,['B',2,10,[(1,5),(1,10)]]]
        spec=dict(wire_width=10,gap=6,via_diameter=26,margin=3)
        self.assertEqual(list(corridors(rows,['A'],**spec)),[(0,0,100,0,18,2,1),(0,0,100,0,26,4,1)])
        self.assertEqual([o[5] for o in corridors(rows,['B'],**spec)],[1,4])
        with self.assertRaises(ValueError):
            list(corridors(rows,['A'],**dict(spec,margin=-1)))

    def test_reject_false_success_from_caller(self):
        batch={'open':trial([['A',1,8,[(0,0),(80,0)]]]),
               'narrow':trial([['A',1,7,[(0,0),(100,0)]]]),
               'no_trace':trial([]),'blocked':dict(self.flat,fails=['B']),
               'issue':dict(self.flat,issues=['C'])}
        result=self.rank(batch,min_widths={'A':8})
        self.assertIsNone(result['best'])
        by_name={r['name']:r for r in result['rows']}
        self.assertEqual(by_name['narrow']['narrow'],['A'])
        self.assertEqual(by_name['open']['opens']['A'],[['U.1'],['J.1']])
        self.assertEqual(by_name['no_trace']['missing'],['A'])

    def test_multilayer_requires_actual_connections(self):
        bridge=[['A',1,8,[(0,0),(50,0)]],['A',2,8,[(50,0),(100,0)]]]
        self.pads[1][6]=2
        batch={'cross':trial(bridge),'joined':trial(bridge,[('A',50,0,24,12)])}
        self.assertEqual(self.rank(batch)['best'],'joined')
        self.pads.append(pad('J.1','A',160,0,12))
        self.assertIsNone(self.rank(batch)['best'])
        self.pads[2]=pad('U.2','GND',50,0,12)
        self.assertTrue(self.rank(batch)['rows'][0]['clearance_errors'])

    def test_critical_void_can_outweigh_shorter_trace(self):
        self.pads.extend([pad("B.1","B",50,-20,2),pad("B.2","B",50,20,2)])
        crossing=['B',2,8,[(50,-20),(50,20)]]
        detour=['A',1,8,[(0,0),(40,40),(60,40),(100,0)]]
        batch={'direct':trial([self.line,crossing]),'detour':trial([detour,crossing])}
        before=deepcopy(batch)
        result=self.rank(batch)
        self.assertEqual(before,batch)
        self.assertEqual(result['best'],'detour')
        self.assertGreater(result['rows'][1]['critical_mm2']['A'],0)
        self.assertGreater(result['rows'][0]['length_mm'],result['rows'][1]['length_mm'])
        self.assertTrue(result['rows'][1]['eligible'])

    def test_collinear_and_identical(self):
        a=trial([['A',1,8,[(0,0),(30,0),(100,0)]]])
        result=self.rank({'b':self.flat,'a':a})
        self.assertEqual(result['best'],'a')
        self.assertEqual(result['rows'][0]['bends'],0)

    def test_nc_and_missing_evidence(self):
        self.pads.append(pad("J.2","",50,14))
        self.assertIsNone(self.rank({'a':self.flat})['best'])
        for kwargs in ({'critical':['Z']},{'min_widths':{'A':float('inf')}},{'gap':-2}):
            with self.assertRaises(ValueError):
                rank(self.pads,{'a':self.flat},**dict({'gap':4},**kwargs))
        self.pads[-1][-1]='OTHER'
        with self.assertRaises(ValueError):
            self.rank({'a':self.flat})

    def tighten(self,**kwargs):
        route=['A',1,8,[(0,0),(20,0),(40,20),(60,20),(80,0),(100,0)]]
        options=dict(editable=['A'], critical=[], gap=5, keepouts=[], holes=[],
                     outline=[[-30,-60],[120,-60],[120,70],[-30,70]],edge=5,
                     candidate=trial([route]))
        return tighten(self.pads,**dict(options,**kwargs))

    def test_shorten_preserving_approach(self):
        r=self.tighten()
        self.assertTrue(r["accepted"])
        self.assertEqual(r["changes"][0]["fewer_bends"],4)
        self.assertGreater(r["changes"][0]["saved_mm"],0)
        self.assertEqual(r["candidate"]["R"],[['A',1,8,[[0,0],[100,0]]]])
        self.assertEqual(r["before"]["critical_mm2"],r["after"]["critical_mm2"])
        with self.assertRaises(ValueError):
            self.tighten(critical=['A'])

    def test_holes_keepout_and_outline(self):
        for extra in (dict(holes=[[50,0,5]]),dict(keepouts=[[45,-8,55,8]]),
                      dict(outline=[[-30,-60],[45,-60],[45,8],[55,8],[55,-60],[120,-60],[120,70],[-30,70]])):
            self.assertFalse(self.tighten(**extra)["accepted"])
        self.pads.append(pad('U.3','',50,0))
        self.assertFalse(self.tighten()["accepted"])

    def test_same_net_t_and_via(self):
        r=['A',1,8,[(0,0),(20,0),(40,20),(60,20),(80,0),(100,0)]]
        for case in [trial([r,['A',1,8,[(50,20),(50,50)]]]),
                     trial([r],[['A',50,20,18,10]])]:
            original=deepcopy(case)
            self.assertFalse(self.tighten(candidate=case)["accepted"])
            self.assertEqual(case,original)

    def test_self_intersecting_route_is_not_simplified(self):
        loop=['A',1,8,[(0,0),(50,0),(70,20),(30,20),(50,0),(100,0)]]
        self.assertFalse(self.tighten(candidate=trial([loop]))["accepted"])

    def test_do_not_cut_another_nets_reference(self):
        self.pads.extend([pad("B.1","B",40,0,2),pad("B.2","B",60,0,2)])
        case=trial([['A',1,8,[(0,0),(20,0),(40,20),(60,20),(80,0),(100,0)]],
                    ['B',2,6,[(40,0),(60,0)]]])
        self.assertFalse(self.tighten(candidate=case,critical=["B"])["accepted"])

    def test_cli(self):
        for candidate,code in [(self.flat,0),(trial([]),1),({},2)]:
            args=['route_trials.py','p.json','t.json','--critical','A','--gap','5']
            raw=[json.dumps(v).encode() for v in (self.pads,candidate)]
            out=io.StringIO()
            with patch.object(sys,'argv',args),patch.object(Path,'read_bytes',side_effect=raw),redirect_stdout(out):
                self.assertEqual(main(),code)
            data=json.loads(out.getvalue())
            if code!=2:
                self.assertEqual(len(data['input_sha256']['t.json']),64)


if __name__=='__main__':
    unittest.main()

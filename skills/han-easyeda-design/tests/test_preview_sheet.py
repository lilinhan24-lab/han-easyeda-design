"""Local sheet preview uses the supplied coordinates and never edits EDA."""
from copy import deepcopy
import contextlib
import io
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from check_schematic import read_json
from preview_sheet import render,main


class PreviewSheet(unittest.TestCase):
    def setUp(self):
        self.plan=read_json(ROOT/'assets'/'rc-demo.json')[0]
        self.geometry={
            'pins':{'J1.1':[420,500],'J1.2':[420,490],'R1.1':[510,500],'R1.2':[550,500],
                    'C1.1':[620,430],'C1.2':[620,470],'J2.1':[720,500],'J2.2':[720,490]},
            'pin_names':{'J1.1':'SOURCE'},
            'body_boxes':{'R1':[520,496,540,504]}}

    def test_y_axis_and_junctions(self):
        before=deepcopy((self.plan,self.geometry))
        html=render(self.plan,self.geometry)
        self.assertEqual(before,(self.plan,self.geometry))
        svg=ET.fromstring(re.search('<svg .*?</svg>',html,re.S)[0])
        self.assertEqual(svg.find('.//{*}polyline').get('points'),'420,-500 510,-500')
        rect=svg.find('.//{*}rect[@class="body"]')
        self.assertEqual((rect.get('x'),rect.get('y'),rect.get('height')),('520','-504','8'))
        branches=svg.findall('.//{*}circle[@class="junction"]')
        self.assertEqual({(e.get('cx'),e.get('cy')) for e in branches},{('620','-500'),('620','-400')})
        self.assertEqual(len(svg.findall('.//{*}circle[@class="pin"]')),8)
        self.assertEqual(html.count('<option '),4)
        self.assertIn('J1.1 · SOURCE',html)
        self.assertIn('3 个器件缺少本体框',html)
        self.assertIn('离线预测',html)

    def test_no_inferred_shapes(self):
        html=render(self.plan,{'pins':self.geometry['pins']})
        self.assertNotIn('<rect class="body"',html)
        self.assertIn('4 个器件缺少本体框',html)

    def test_real_symbols_take_precedence_over_boxes(self):
        self.geometry['symbols']={'R1':[
            {'path':[[520,496],[540,496],[540,504],[520,504]],'closed':True},
            {'path':[[510,500],[520,500]],'closed':False},
            {'ellipse':[515,500,2.5,3]}],'C1':[]}
        self.geometry['body_boxes']['C1']=[616,445,624,455]
        html=render(self.plan,self.geometry)
        self.assertEqual(html.count('class="body"'),1)
        self.assertIn('<polygon points="520,-496 540,-496 540,-504 520,-504"/>',html)
        self.assertIn('<polyline points="510,-500 520,-500"/>',html)
        self.assertIn('<ellipse cx="515" cy="-500" rx="2.5" ry="3"/>',html)
        self.assertIn('1 个器件按库符号笔画投影',html)
        self.assertIn('1 个器件以虚框',html)
        self.assertIn('2 个器件缺少本体框',html)

    def test_render_pin_names_when_drawable(self):
        self.geometry['body_boxes']['R1']=[490,475,570,525]
        self.geometry['pins'].update({'R1.1':[480,500],'R1.2':[580,500]})
        self.geometry['pin_names']={'R1.1':'A&B','R1.2':'EXTREMELY_LONG_NAME'*20}
        html=render(self.plan,self.geometry)
        self.assertEqual(html.count('class="pinname"'),1)
        self.assertIn('A&amp;B</text>',html)
        self.assertIn('未定位的标注',html)
        self.assertIn('引脚名 R1.2 · EXTREMELY_LONG_NAME',html)

    def test_dense_pins_all_four_sides(self):
        # Ten-unit spacing reproduces a quarter-turned SWD header and TSSOP.
        plan=dict(view=[0,1000,0,600],parts=[dict(ref='U1',x=500,y=300)],wires=[])
        geometry=dict(body_boxes={'U1':[420,220,580,380]},pins={},pin_names={},
                      symbols={'U1':[dict(path=[[420,220],[580,220],[580,380],[420,380]],closed=True)]})
        for dx,dy in ((-1,0),(1,0),(0,1),(0,-1)):
            for i in range(-2,3):
                n=len(plan['wires'])+1
                pin=f'U1.{n}'
                x,y=500+100*dx+10*i*dy,300+100*dy+10*i*dx
                geometry['pins'][pin]=[x,y]
                geometry['pin_names'][pin]=f'PA{n}(SWD)'
                plan['wires'].append(dict(net=f'SWCLK{n}',points=[pin,[x+dx*60,y+dy*60]]))
        before=deepcopy((plan,geometry))
        html=render(plan,geometry)
        self.assertEqual(before,(plan,geometry))
        svg=ET.fromstring(re.search('<svg .*?</svg>',html,re.S)[0])
        for style,items in [('net',[w['net'] for w in plan['wires']]),
                            ('pinname',geometry['pin_names'].values()),
                            ('pinlabel',[str(n) for n in range(1,21)])]:
            nodes=svg.findall('.//{*}text[@class="'+style+'"]')
            self.assertCountEqual([node.text for node in nodes],items)
            self.assertTrue(any(node.get('transform') for node in nodes),style)
        self.assertNotIn('未定位的标注',html)

    def test_crowded_wire_and_value_listed_without_markup(self):
        net='X'*500+'<script>'
        self.plan['wires'][0]['net']=net
        self.plan['rules']['parts']['R1']['Value']='R'*500
        html=render(self.plan,self.geometry)
        self.assertIn('未定位的标注',html)
        self.assertIn('网名 '+'X'*500+'&lt;script&gt;',html)
        self.assertIn('元件值 R1 · '+'R'*500,html)
        self.assertEqual(html.count('<script>'),1)

    def test_optional_review_summary_is_explicit_and_escaped(self):
        self.assertNotIn('供电预算',render(self.plan,self.geometry))
        self.plan['review']=dict(
            rails=[dict(net='3V3',capacity_ma=32,load_ma=25.1,reserve_ma=5,remaining_ma=1.9)],
            signals=[dict(net='SWCLK',low_margin_v=0.6,high_margin_v=0.28,driver='J3.5',receiver='U1.20')],
            connectivity_only=['SWDIO','NRST'],pending=['<script>','上电时序','decoupling: regulator_stability'])
        html=render(self.plan,self.geometry)
        for item in ('供电预算','非实测','3V3','32 mA','25.1 mA','5 mA','1.9 mA',
                     'SWCLK','0.6 V','0.28 V','SWDIO','NRST','&lt;script&gt;','上电时序','稳压器稳定性'):
            self.assertIn(item,html)
        self.assertEqual(html.count('<script>'),1)
        self.plan['review']['rails'][0]['remaining_ma']=float('nan')
        with self.assertRaisesRegex(ValueError,'expected 4 finite numbers'):
            render(self.plan,self.geometry)

    def test_no_budget_inferred_from_pending_checks(self):
        self.plan['review']={'pending':['No new system-level rail or logic review in this layout pass.']}
        html=render(self.plan,self.geometry)
        self.assertIn('未重新核算系统供电和逻辑电平',html)
        self.assertNotIn('供电预算',html)

    def test_reject_invalid_or_raw_markup_symbols(self):
        for stroke in [{'path':[[1,2],['<script>',4]]},{'ellipse':[1,2,-3,4]},
                       {'path':[[1,2],[2,3]],'closed':'true'},{'svg':'<path/>'},
                       {'ellipse':[1,2,3,float('inf')]}]:
            self.geometry['symbols']={'R1':[stroke]}
            with self.subTest(stroke=stroke),self.assertRaisesRegex(ValueError,'R1'):
                render(self.plan,self.geometry)

    def test_untrusted_note_pin_and_net_are_only_text(self):
        raw='</title><script>alert("x")</script>'
        self.plan.update(scope=raw,notes=[dict(x=320,y=590,text=raw,size=12)])
        self.plan['wires'][0]['net']=raw
        self.geometry['pin_names']['J1.1']=raw
        html=render(self.plan,self.geometry)
        self.assertNotIn(raw,html)
        self.assertIn('&lt;script&gt;',html)
        self.assertEqual(html.count('<script>'),1)
        self.assertNotIn('<script src=',html)

    def test_missing_pin_or_unknown_part_fails(self):
        del self.geometry['pins']['R1.1']
        with self.assertRaisesRegex(ValueError,'missing pin R1.1'):
            render(self.plan,self.geometry)
        self.geometry['pins']['Q1.1']=[3,5]
        with self.assertRaisesRegex(ValueError,'unknown pin Q1.1'):
            render(self.plan,self.geometry)

    def test_invalid_box_and_nonfinite_data(self):
        for box in ([1,2,0,5],[0,float('nan'),1,2],[True,0,2,3]):
            self.geometry['body_boxes']['R1']=box
            with self.assertRaisesRegex(ValueError,'R1'):
                render(self.plan,self.geometry)

    def test_cli_uses_new_file_only(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            geo=Path(tmp)/'geo.json'
            geo.write_text(json.dumps(self.geometry),encoding='utf-8')
            out=Path(tmp)/'preview.html'
            argv=['preview_sheet.py',str(ROOT/'assets'/'rc-demo.json'),str(geo),'--out',str(out)]
            with patch.object(sys,'argv',argv),contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(),0)
                self.assertIn('SOURCE',out.read_text('utf-8'))
                self.assertEqual(main(),1)


if __name__=='__main__':
    unittest.main()

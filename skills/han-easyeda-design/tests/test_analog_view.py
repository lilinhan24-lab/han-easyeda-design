"""The waveform page reports the input records without running a simulator."""
import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import analog_view


def example():
    return dict(title='波形复核', model='合成测试', conditions='无实际工况',
                plots=[dict(title='小信号',x_label='频率 / Hz',y_label='增益 / dB',log_x=True,
                            traces=[dict(name='A',xy=[[1,-2.5],[10,-5],[100,-30]])])],
                checks=[{'metric':'下限','value':'-2.5 dB','limit':'≥ -2 dB','pass':False}])


def plotted(html):
    return json.loads(re.search(r'<script id="plot-data" type="application/json">(.*?)</script>',html)[1])


class AnalogView(unittest.TestCase):
    def test_roundtrip_and_scope(self):
        data=example()
        before=deepcopy(data)
        html=analog_view.render(data)
        self.assertEqual(data,before)
        self.assertEqual(plotted(html),data['plots'])
        self.assertIn('0 / 1 项通过',html)
        self.assertIn('-2.5 dB',html)
        self.assertNotIn('<script src=',html)
        self.assertNotIn('https://',html)

    def test_only_contract_fields_emitted(self):
        data=example()
        src=deepcopy(data['plots'])
        for row in (data,data['checks'][0],data['plots'][0],data['plots'][0]['traces'][0]):
            row['extra']='do not export'
        html=analog_view.render(data)
        self.assertNotIn('do not export',html)
        self.assertEqual(plotted(html),src)

    def test_untrusted_text_cannot_escape_json_or_markup(self):
        data=example()
        attack='</script><svg onload="alert(1)">&>\u2028'
        data['title']=data['model']=data['conditions']=data['checks'][0]['value']=attack
        data['plots'][0]['traces'][0]['name']=attack
        html=analog_view.render(data)
        self.assertEqual(html.count('</script>'),2)
        self.assertNotIn(attack,html)
        self.assertEqual(plotted(html),data['plots'])

    def test_unsafe_shapes(self):
        for xy in ([],[[]],[[1,None]],[[True,1]],[[1,float('nan')]],[[1,2,3]],[[1,float('inf')]],
                   [[0,1]],[[-4,1]],[[1,2**54]]):
            data=example()
            data['plots'][0]['traces'][0]['xy']=xy
            with self.assertRaises(ValueError):
                analog_view.render(data)

    def test_single_point_and_bidirectional_sweep_are_preserved(self):
        data=example()
        data['plots'][0].update(log_x=False,
            traces=[dict(name='一次',xy=[[0,0]]),dict(name='双向',xy=[[0,1],[1,2],[1,3],[0,2],[-1,0]])])
        data['checks']=[]
        html=analog_view.render(data)
        self.assertEqual(plotted(html),data['plots'])
        self.assertIn('未提供判据',html)

    def test_incoming_pass_is_never_recomputed(self):
        data=example()
        data['checks'][0]['pass']=True
        self.assertIn('1 / 1 项通过',analog_view.render(data))
        data['checks'][0]['pass']='false'
        with self.assertRaises(ValueError):
            analog_view.render(data)

    def test_full_size_record(self):
        data=example()
        curve=dict(name='A',xy=[[i+1,-0.1*i] for i in range(2000)])
        data['plots'][0]['traces']=[curve]*4
        data['plots']*=4
        self.assertEqual(plotted(analog_view.render(data)),data['plots'])

    def test_json_cli_refuses_duplicate_keys_and_overwrites(self):
        with TemporaryDirectory() as td:
            source,out=Path(td)/'source.json',Path(td)/'page.html'
            with patch.object(sys,'argv',['run',str(source),'--out',str(out)]), \
                    contextlib.redirect_stderr(io.StringIO()),contextlib.redirect_stdout(io.StringIO()):
                source.write_text('{"key":1,"key":2}',encoding='utf-8')
                self.assertEqual(analog_view.main(),1)
                self.assertFalse(out.exists())
                source.write_text(json.dumps(example()),encoding='utf-8-sig')
                self.assertEqual(analog_view.main(),0)
                original=out.read_bytes()
                self.assertEqual(analog_view.main(),1)
                self.assertEqual(out.read_bytes(),original)
                self.assertEqual(plotted(original.decode()),example()['plots'])


if __name__=='__main__':
    unittest.main()

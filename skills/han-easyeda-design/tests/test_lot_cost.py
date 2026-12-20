"""Purchase quantity, time and selection checks, without network or editor access."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from lot_cost import evaluate
from draft_circuit import draft


def offer(**kw):
    now=datetime.now(timezone.utc)
    data=dict(source='test fixture',currency='CNY',stock=3000,moq=10,step=5,
              checked_at=(now-timedelta(hours=1)).isoformat(),
              use_before=(now+timedelta(hours=1)).isoformat(),tiers=[[10,'0.021'],[20,'0.015']])
    return dict(data,**kw)


def regular():
    return dict(boards=7,bom=dict(R1='C11',R2='C11'),currency='CNY',offers={'C11':offer()})


def alternatives():
    brief=json.loads((ROOT/'assets'/'stm32-circuits.json').read_text('utf-8-sig'))[0]
    brief['spec']['candidates_ohm']=[1000,10000,11000]
    # 11 kΩ is more expensive alone, but the fixed position already buys it.
    lot=dict(boards=1,bom={'R2':'C11'},currency='CNY',
             offers={'C10':offer(ohm=10000,tiers=[[10,'0.012']]),'C11':offer(ohm=11000)},
             variants=[dict(values_ohm={'R1':r},codes={'R1':code})
                       for r,code in [(1000,'C1'),(10000,'C10'),(11000,'C11')]])
    return lot,brief


class Basket(unittest.TestCase):
    def test_replay_published_snapshot(self):
        source=(ROOT/'references/lot-cost.md').read_text('utf-8-sig')
        lot=json.loads(re.search(r'```json\s*(.*?)\s*```',source,re.S).group(1))
        when='2026-12-15T19:08:56+08:00'
        row=evaluate(lot,as_of=when)['rows'][0]
        self.assertEqual(Decimal(row['total']),Decimal('0.32'))
        self.assertEqual([item['excess'] for item in row['lines']],[94,97])
        self.assertEqual(evaluate(lot,as_of='2026-12-15T19:08:57+08:00')['status'],'blocked')
        lot['bom'].pop('R1')
        lot['variants']=[dict(values_ohm={'R1':r},codes={'R1':c}) for r,c in
                         [(1000,'C21190'),(10000,'C25804')]]
        spec=json.loads((ROOT/'assets/stm32-circuits.json').read_text('utf-8-sig'))[0]['spec']
        result=evaluate(lot,spec,as_of=when)
        self.assertEqual(result['rows'][0]['issue'],'electrical rejection')
        self.assertEqual(Decimal(result['rows'][1]['total']),Decimal('0.32'))
        self.assertEqual(result['quotes'],[])

    def test_merge_before_moq_rounding_and_tier(self):
        lot=regular()
        before=deepcopy(lot)
        row=evaluate(lot)['rows'][0]
        self.assertEqual(row['total'],'0.315')
        line=row['lines'][0]
        self.assertEqual((line['needed'],line['order'],line['excess']),(14,15,1))
        self.assertEqual(line['lower_cost_option'],dict(order=20,subtotal='0.300'))
        self.assertEqual(before,lot)
        lot['boards']=9
        row=evaluate(lot)['rows'][0]
        self.assertEqual(row['total'],'0.300')
        self.assertEqual(row['lines'][0]['tier'],20)

    def test_stock_after_rounding_and_moq(self):
        for stock in (14,0,None,True):
            lot=regular()
            lot['offers']['C11']['stock']=stock
            result=evaluate(lot)
            self.assertEqual(result['status'],'blocked')
            self.assertNotIn('total',result['rows'][0])
        lot=regular()
        lot.update(boards=1,offers={'C11':offer(moq=11,stock=15)})
        line=evaluate(lot)['rows'][0]['lines'][0]
        self.assertEqual(line['order'],15)
        self.assertNotIn('lower_cost_option',line)

    def test_no_partial_sum_for_missing_quote(self):
        lot=regular()
        lot['bom']['C1']='C9'
        row=evaluate(lot)['rows'][0]
        self.assertNotIn('total',row)
        self.assertEqual(row['lines'][1]['issue'],'no quote')

    def test_bad_currency_source_or_tiers(self):
        for invalid in (dict(currency='USD'),dict(source=' '),dict(step=0),dict(moq=True),
                        dict(tiers=[]),dict(tiers=[[11,'1']]),dict(tiers=[[10,'0'],[20,'3']]),
                        dict(tiers=[[10,0.5]]), dict(tiers=[[10,'1'],[10,'2']]),
                        dict(tiers=[[10,'NaN']]), dict(tiers=[[10,'1'],[5,'0.5']])):
            with self.subTest(invalid=invalid):
                lot=regular()
                lot['offers']['C11'].update(invalid)
                self.assertEqual(evaluate(lot)['status'],'blocked')

    def test_quote_time_requires_timezone_and_expires_at_end(self):
        lot=regular()
        lot['offers']['C11'].update(checked_at='2026-01-01T08:00:00+08:00',use_before='2026-01-02T00:00:00Z')
        for when,status in [('2025-12-31T23:59:59Z','blocked'),('2026-01-01T00:00:00Z','estimated'),
                            ('2026-01-02T00:00:00Z','blocked')]:
            self.assertEqual(evaluate(lot,as_of=when)['status'],status)
        lot['offers']['C11']['checked_at']='2026-01-01T08:00:00'
        self.assertEqual(evaluate(lot,as_of='2026-01-01T12:00:00Z')['status'],'blocked')

    def test_reject_bad_bom_properties(self):
        for kw in (dict(boards=0),dict(boards=True),dict(currency='¥'),dict(bom={}),
                   dict(bom={'R1':'C00'}),dict(bom={'R1':'C11','R2':None})):
            with self.assertRaises(ValueError):
                evaluate(dict(regular(),**kw))

    def test_cli_catches_duplicate_ref_and_does_not_write(self):
        with tempfile.TemporaryDirectory() as t:
            file=Path(t)/'lot.json'
            file.write_text('{"bom":{"R1":"C1","R1":"C2"}}',encoding='utf-8')
            r=subprocess.run([sys.executable,'-B',str(ROOT/'scripts/lot_cost.py'),str(file)],
                             capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertIn('duplicate JSON key',r.stdout)
            self.assertEqual(list(Path(t).iterdir()),[file])


class Selection(unittest.TestCase):
    def test_integration_ranks_merged_basket_and_skips_electrical_failure(self):
        lot,b=alternatives()
        result=evaluate(lot,b['spec'])
        self.assertEqual(result['status'],'estimated')
        self.assertEqual(result['rows'][0]['issue'],'electrical rejection')
        self.assertEqual(result['quotes'],[dict(values_ohm={'R1':10000},cost=.33),
                                           dict(values_ohm={'R1':11000},cost=.21)])
        self.assertEqual(draft(dict(b,quotes=result['quotes']))['checked']['values_ohm'],{'R1':11000})

    def test_replay_has_no_exportable_quotes(self):
        lot,b=alternatives()
        result=evaluate(lot,b['spec'],as_of=datetime.now(timezone.utc).isoformat())
        self.assertEqual(result['status'],'estimated')
        self.assertEqual(result['mode'],'replay')
        self.assertEqual(result['quotes'],[])

    def test_missing_or_unconfirmed_mapping_marks_partial(self):
        for defect in ('missing','value','offer','stock','time'):
            lot,b=alternatives()
            if defect=='missing': lot['variants'].pop()
            if defect=='value': lot['offers']['C10']['ohm']=1000
            if defect=='offer': lot['offers'].pop('C10')
            if defect=='stock': lot['offers']['C10']['stock']=1
            if defect=='time':
                lot['offers']['C10'].update(checked_at='2001-01-01T00:00:00Z',use_before='2002-01-01T00:00:00Z')
            with self.subTest(defect=defect):
                result=evaluate(lot,b['spec'])
                self.assertEqual(result['status'],'partial')
                self.assertEqual(len(result['quotes']),1)
                self.assertEqual(result['unquoted_feasible'],[2 if defect=='missing' else 1])

    def test_reject_duplicate_variant_and_fixed_overlap(self):
        lot,b=alternatives()
        with self.assertRaises(ValueError):
            evaluate(dict(lot,bom={'R1':'C10'}),b['spec'])
        lot['variants'].append(lot['variants'][1])
        with self.assertRaises(ValueError):
            evaluate(lot,b['spec'])

    def test_supplier_bound_to_model_and_capacity(self):
        spec=json.loads((ROOT/'assets/stm32-circuits.json').read_text('utf-8-sig'))[1]['spec']
        target={'supplier_parts':{'C1':'C14663'},'values_pf':{'C1':100000}}
        lot=dict(boards=1,currency='CNY',offers={'C14663':offer(pf=100000)},bom={},
                 variants=[dict(target,codes={'C1':'C14663'})])
        result=evaluate(lot,spec)
        self.assertEqual(result['quotes'],[dict(target,cost=.21)])
        lot['variants'][0]['codes']={'C1':'C123'}
        with self.assertRaisesRegex(ValueError,'supplier code'):
            evaluate(lot,spec)


if __name__=='__main__':
    unittest.main()

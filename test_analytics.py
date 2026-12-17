import unittest,json,datetime as dt
from analytics import flow_rows,replay,model_lab
from engine import IST
from intelligence import metrics
class AnalyticsTests(unittest.TestCase):
    def test_flow_no_missing_zero(self):
        self.assertEqual(flow_rows({'NSE_EQ|CASH':[{'time_stamp':'2026-12-16','buy_amount':100,'sell_amount':90},{'time_stamp':'2026-12-15','buy_amount':8}]},'NSE_EQ|CASH')[0]['net'],10)
        self.assertEqual(flow_rows(None,'NSE_EQ|CASH'),[])
    def test_replay_valid_and_stale(self):
        t=dt.datetime(2026,12,16,10,0,tzinfo=IST)
        key='NSE_FO|123';q={'exchFeedTime':t.isoformat(),'depth':{'buy':[{'price':9,'quantity':65}],'sell':[{'price':10,'quantity':65}]}}
        raw=json.dumps({'quotes':{key:q}})
        d=replay([(t.isoformat(),raw),((t+dt.timedelta(minutes=1)).isoformat(),raw)],key,65,35)
        self.assertEqual(len(d['events']),1);self.assertEqual(d['events'][0]['ask'],10)
    def test_low_sample_risk_metrics_not_fabricated(self):
        m=metrics([{'pnl':100}],30000);self.assertIsNone(m['trade_var95_rupees']);self.assertIsNone(m['trade_sharpe_like']);self.assertIsNone(m['mean_mfe'])
    def test_empty_model(self):
        self.assertEqual(model_lab([])['status'],'Insufficient history')

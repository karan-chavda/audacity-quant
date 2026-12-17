import unittest,datetime as dt
from suite import stats,compare,STRATEGIES
from engine import IST,MARKETS,UpstoxBroker
class SuiteTests(unittest.TestCase):
    def test_empty(self):self.assertIsNone(stats([])['win_rate']);self.assertEqual(compare([],'NIFTY')['status'],'Insufficient sessions')
    def test_winrate_not_profit(self):
        r=stats([.001]*8+[-.02]*2);self.assertEqual(r['win_rate'],80);self.assertLess(r['return_pct'],0);self.assertLess(r['wilson_low'],80)
    def test_bse_quote_route(self):
        b=UpstoxBroker();b.underlying=MARKETS['SENSEX'];seen={}
        def call(path,params,label):
            seen.update(params);return {'SENSEX':{'instrument_token':'BSE_FO|123','timestamp':dt.datetime.now(IST).isoformat(),'last_price':10}}
        b.call=call;self.assertIn('BSE_FO|123',b.quotes({'NFO':['BSE_FO|123']}));self.assertEqual(seen['instrument_key'],'BSE_FO|123')

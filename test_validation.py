import unittest,json,datetime as dt
from validation import replay_depth,signal
from engine import IST,DEFAULT
class ValidationTests(unittest.TestCase):
    def test_empty(self):
        x=replay_depth([],[],DEFAULT);self.assertEqual(x['closed'],0);self.assertIsNone(x['net_closed_pnl'])
    def test_no_future_candle(self):
        t=dt.datetime(2026,12,17,10,0,tzinfo=IST)
        rows=[[(t+dt.timedelta(minutes=i*5)).isoformat(),100,101,99,100] for i in range(35)]
        x=replay_depth([(t.isoformat(),json.dumps({'options':[]}))],rows,DEFAULT);self.assertEqual(x['entries'],0)
    def test_signal(self):
        self.assertEqual(signal({'trend':1,'breakout_up':1,'rsi':60}),'CE')
        self.assertIsNone(signal({'trend':0,'breakout_up':0,'breakout_down':0,'rsi':50}))

import unittest, tempfile, datetime as dt
from unittest.mock import patch
import engine
T=dt.datetime(2026,12,17,10,0,tzinfo=engine.IST)
class RiskTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.p=patch('engine.now',return_value=T); self.p.start()
        self.e=engine.Engine(self.tmp.name+'/ledger.sqlite3',broker=engine.Broker())
        self.e.cfg.update(capital=100000,max_trade_pct=30,daily_loss_pct=30,planned_trade_risk_pct=5)
        self.e.status='Live';self.e.index={'ltp':25000,'exchFeedTime':T.isoformat()}
        self.e.options=[{'token':'123','symbol':'TEST','expiry':'2026-12-22','type':'CE','strike':25000,'lot':65}]
        self.quote(99,100)
    def tearDown(self):
        self.e.db.close();self.p.stop();self.tmp.cleanup()
    def quote(self,bid,ask=None,qty=100,t=T):
        self.e.quotes={'123':{'exchFeedTime':t.isoformat(),'depth':{'buy':[{'price':bid,'quantity':qty}],'sell':[{'price':ask if ask is not None else bid+1,'quantity':100}]}}}
    def buy(self):self.e.buy('123',True)
    def test_fees_and_full_depth(self):
        self.buy();self.assertTrue(self.e.close('test'));self.assertEqual(self.e.trades[0]['pnl'],-135)
    def test_trail_and_giveback(self):
        self.buy();self.quote(121);self.e.monitor_position();x=self.e.pos;self.assertEqual(x['peak_net'],1295);self.assertGreater(x['active_stop'],100);floor=x['active_stop']
        self.quote(120);self.e.monitor_position();self.assertEqual(self.e.pos['active_stop'],floor)
        self.quote(111);self.assertTrue(self.e.monitor_position());self.assertEqual(self.e.trades[0]['exit_reason'],'Profit protection: TRAIL');self.assertEqual(self.e.trades[0]['pnl'],645)
    def test_breakeven_includes_fees(self):
        self.buy();self.quote(107);self.e.monitor_position();self.assertGreater(self.e.pos['active_stop'],101);self.quote(101);self.e.monitor_position();self.assertEqual(self.e.trades[0]['pnl'],-5)
    def test_gap_no_fake_fill(self):
        self.buy();self.quote(121);self.e.monitor_position();self.quote(80);self.e.monitor_position();self.assertEqual(self.e.trades[0]['exit'],80);self.assertEqual(self.e.trades[0]['pnl'],-1370)
    def test_stale_quote_and_pending_exit(self):
        self.buy();self.quote(121);self.e.monitor_position();self.quote(80,t=T-dt.timedelta(minutes=1));self.e.control('kill',{});self.assertTrue(self.e.pending);self.assertIsNotNone(self.e.pos);self.quote(90);self.e.monitor_position();self.assertEqual(self.e.trades[0]['exit_reason'],'Emergency halt')
    def test_full_premium_limit_preserved(self):
        self.e.cfg['daily_loss_pct']=1
        with self.assertRaisesRegex(ValueError,'Full premium'):self.buy()
    def test_planned_risk_cap(self):
        self.e.cfg['planned_trade_risk_pct']=.5
        with self.assertRaisesRegex(ValueError,'Planned stop risk'):self.buy()
    def test_restart_restores_floor(self):
        self.buy();self.quote(121);self.e.monitor_position();floor=self.e.pos['active_stop'];a=engine.Engine(self.e.path,broker=engine.Broker());self.assertEqual(a.pos['active_stop'],floor);self.assertFalse(a.auto);a.db.close()
    def test_pause_still_exits(self):
        self.buy();self.e.control('pause',{});self.quote(80);self.e.monitor_position();self.assertIsNone(self.e.pos)
    def test_reject_aggregation(self):
        for i in range(3):self.e.decision('REJECT','risk','TEST',{'i':i})
        rows=[r for r in self.e.decision_rows() if r['kind']=='REJECT'];self.assertEqual(len(rows),1);self.assertEqual(rows[0]['occurrences'],3)
    def test_missing_bid_never_fills(self):
        self.buy();self.quote(80,qty=1);self.assertFalse(self.e.close('test'));self.assertTrue(self.e.pending)
    def test_no_off_hours_fill(self):
        self.buy()
        with patch('engine.now',return_value=T.replace(hour=16)):self.assertIsNone(self.e.mark())
    def test_position_exit_precedes_history_failure(self):
        self.buy();self.quote(80)
        b=self.e.broker;b.configured=lambda:True;b.quotes=lambda x:dict(self.e.quotes);b.instruments=lambda: (_ for _ in ()).throw(RuntimeError('history failure'))
        self.e.tick();self.assertIsNone(self.e.pos);self.assertEqual(self.e.trades[0]['exit'],80)
    def test_reversal(self):
        self.buy();self.e.ind={'trend':-1,'rsi':35,'breakout_down':1};self.e.candles=[[T.isoformat(),1,1,1,1]]
        with patch('engine.now',return_value=T+dt.timedelta(minutes=5)):
            self.quote(105,t=T+dt.timedelta(minutes=5));self.assertTrue(self.e.reversal_check());self.assertEqual(self.e.trades[0]['exit_reason'],'Confirmed opposing completed-candle momentum')

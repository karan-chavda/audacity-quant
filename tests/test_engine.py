import datetime as dt, sys, pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import engine
import pytest
T=dt.datetime(2026,12,14,10,0,tzinfo=engine.IST)
@pytest.fixture
def e(monkeypatch,tmp_path):
    monkeypatch.setattr(engine,'now',lambda:T)
    a=engine.Engine(str(tmp_path/'test.sqlite3')); a.status='Live'; a.index={'ltp':24500,'exchFeedTime':T.isoformat()}; a.cfg.update(capital=100000,max_trade_pct=10,daily_loss_pct=10); a.options=[{'token':'123','symbol':'TESTONLY','expiry':'2026-12-15','type':'CE','strike':24500,'lot':65}]; a.quotes={'123':{'exchFeedTime':T.isoformat(),'depth':{'buy':[{'price':100,'quantity':100}],'sell':[{'price':101,'quantity':100}]}}}; return a

def test_full_virtual_fill(e):
    e.buy('123',True); assert e.pos['entry']==101; assert e.close('test'); assert e.trades[0]['pnl']==-135

def test_stale_never_fills(e):
    e.quotes['123']['exchFeedTime']=(T-dt.timedelta(minutes=2)).isoformat()
    with pytest.raises(ValueError,match='stale'):e.buy('123')

def test_depth_insufficient(e):
    e.quotes['123']['depth']['sell'][0]['quantity']=1
    with pytest.raises(ValueError,match='book'):e.buy('123')

def test_kill_pending(e):
    e.buy('123');e.quotes={};e.control('kill',{});assert e.halted and e.pending and e.pos and not e.auto
    with pytest.raises(ValueError):e.control('resume',{})
    with pytest.raises(ValueError):e.buy('123')

def test_risk_full_premium(e):
    e.cfg['daily_loss_pct']=1
    with pytest.raises(ValueError,match='premium'):e.buy('123')

def test_pause_and_resume(e):
    e.control('start',{}); assert e.auto;e.control('pause',{}); assert not e.auto;e.control('kill',{});e.control('resume',{});assert not e.halted and not e.auto

def test_persist(e):
    e.buy('123'); path=e.path;e.close('test'); a=engine.Engine(path);assert len(a.trades)==1 and not a.auto

def test_no_weekend(e,monkeypatch):
    monkeypatch.setattr(engine,'now',lambda:T-dt.timedelta(days=1));
    with pytest.raises(ValueError,match='window'):e.buy('123')

def test_news_veto(e):
    e.news={'risk':True}
    with pytest.raises(ValueError,match='headline'):e.buy('123')

def test_missing_credentials(tmp_path,monkeypatch):
    monkeypatch.delenv('ANGEL_API_KEY',raising=False);monkeypatch.delenv('ANGEL_JWT',raising=False);a=engine.Engine(str(tmp_path/'none.sqlite3'));a.tick();assert a.status=='Not connected' and not a.snapshot()['candles']

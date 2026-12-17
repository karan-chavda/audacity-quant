"""Predeclared strategy suite; strictly read-only, not an execution policy."""
import datetime as dt, math, json, sqlite3, time
from urllib.parse import quote
from statistics import mean
from engine import MARKETS, UpstoxBroker, features, parse_time, session_open, now, num
STRATEGIES=('breakout','ema','mean_reversion','opening_range','trend_pullback','range_rejection')
def candidate(name,rows,i,day_start):
    f=features(rows[max(0,i-79):i+1])
    if not f:return 0
    r=f['rsi']; trend=f['trend']; p=rows[i]; prev=rows[i-1]; atr=f['atr']
    if name=='breakout':return 1 if trend>.15 and f['breakout_up']>0 and 50<r<78 else -1 if trend<-.15 and f['breakout_down']>0 and 22<r<50 else 0
    if name=='ema':return 1 if trend>.25 and 50<r<75 else -1 if trend<-.25 and 25<r<50 else 0
    if name=='mean_reversion':return 1 if abs(trend)<.4 and r<30 else -1 if abs(trend)<.4 and r>70 else 0
    if name=='opening_range':
        if i-day_start<6 or i-day_start>30:return 0
        opening=rows[day_start:day_start+6]
        if parse_time(opening[0][0]).time()!=dt.time(9,15) or any(parse_time(x[0])!=parse_time(opening[0][0])+dt.timedelta(minutes=5*j) for j,x in enumerate(opening)):return 0
        h=max(x[2] for x in opening);l=min(x[3] for x in opening)
        return 1 if prev[4]<=h<p[4] and trend>.15 else -1 if prev[4]>=l>p[4] and trend<-.15 else 0
    if name=='trend_pullback':
        return 1 if trend>.4 and 45<r<70 and p[3]<=f['ema9'] and p[4]>f['ema9'] and p[4]>prev[2] else -1 if trend<-.4 and 30<r<55 and p[2]>=f['ema9'] and p[4]<f['ema9'] and p[4]<prev[3] else 0
    if name=='range_rejection':
        if abs(trend)>.3:return 0
        window=rows[i-12:i];h=max(x[2] for x in window);l=min(x[3] for x in window)
        return 1 if p[3]<l and p[4]>l+.15*atr and r<45 else -1 if p[2]>h and p[4]<h-.15*atr and r>55 else 0
    return 0
def stats(p):
    n=len(p)
    if not n:return dict(trades=0,win_rate=None,wilson_low=None,return_pct=None,expectancy_bps=None,profit_factor=None,max_drawdown=None)
    w=sum(x>0 for x in p);z=1.96;v=w/n;lo=(v+z*z/(2*n)-z*math.sqrt((v*(1-v)+z*z/(4*n))/n))/(1+z*z/n)
    equity=peak=1.;dd=0.
    for x in p:
        equity*=1+x;peak=max(peak,equity);dd=max(dd,1-equity/peak)
    loss=-sum(x for x in p if x<0);gain=sum(x for x in p if x>0)
    return dict(trades=n,win_rate=round(100*v,2),wilson_low=round(100*lo,2),return_pct=round(100*(equity-1),4),expectancy_bps=round(mean(p)*10000,3),profit_factor=round(gain/loss,3) if loss else None,max_drawdown=round(100*dd,4))
def compare(rows,market):
    times=[parse_time(r[0]) for r in rows];dates=sorted({x.date() for x in times});cut=dates[int(len(dates)*.6)] if len(dates)>=10 else None
    out=[]
    if not cut:return {'market':market,'status':'Insufficient sessions','candles':len(rows),'results':out}
    # Precompute signals once, split by whole sessions. No parameter optimization.
    for name in STRATEGIES:
        day_start=0;i=0;gross={'development':[],'holdout':[]}
        while i+3<len(rows):
            t=times[i]
            if i==0 or times[i-1].date()!=t.date():day_start=i
            if i<80 or i-day_start<6 or not dt.time(9,45)<=t.time()<dt.time(14,55):i+=1;continue
            if any(times[i+j]!=t+dt.timedelta(minutes=5*j) or times[i+j].date()!=t.date() for j in (1,2,3)):i+=1;continue
            s=candidate(name,rows,i,day_start)
            if not s:i+=1;continue
            ret=s*(rows[i+3][4]/rows[i+1][1]-1)
            gross['development' if t.date()<cut else 'holdout'].append(ret);i+=4
        for bps in (5,10):
            dev=stats([x-bps/10000 for x in gross['development']]);test=stats([x-bps/10000 for x in gross['holdout']])
            out.append({'strategy':name,'cost_bps':bps,'development':dev,'holdout':test,'passes_screen':bool(test['trades']>=50 and test['win_rate']>=75 and test['expectancy_bps']>0 and test['profit_factor'] is not None and test['profit_factor']>1)})
    return {'market':market,'status':'Complete','candles':len(rows),'sessions':len(dates),'start':str(dates[0]),'end':str(dates[-1]),'holdout_start':str(cut),'results':out}
def history(broker,market):
    key=quote(MARKETS[market],safe='');end=now().date()-dt.timedelta(days=1);out={}
    for k in range(3):
        hi=end-dt.timedelta(days=28*k);lo=hi-dt.timedelta(days=27)
        raw=broker.call('/v3/historical-candle/'+key+'/minutes/5/'+hi.isoformat()+'/'+lo.isoformat(),label='research '+market+' history')
        for r in (raw or {}).get('candles',[]):
            try:
                t=parse_time(r[0]);o,h,l,c=map(num,r[1:5])
                if t and lo<=t.date()<=hi and session_open(t) and 0<l<=min(o,c)<=max(o,c)<=h:out[t.isoformat()]=[t.isoformat(),o,h,l,c]
            except (ValueError,TypeError,IndexError):continue
    return sorted(out.values())
def suite_status(path):
    with sqlite3.connect(path,timeout=5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS strategy_suite(id INTEGER PRIMARY KEY,body TEXT)')
        row=db.execute('SELECT body FROM strategy_suite WHERE id=1').fetchone()
    return json.loads(row[0]) if row else {'status':'Not run'}
def run_suite(engine):
    with engine.lock:
        if engine.auto or engine.pos or engine.research_busy:return
        engine.research_busy=True
    result={'status':'Complete','markets':[],'note':'Index-direction proxy only; next bar open to third bar close, fixed round-trip 5/10 bps; no option premium, Greeks, depth or actual execution costs. No automatic strategy promotion. Screen: 75% holdout win rate, 50 trades, positive expectancy and profit factor >1. Not proof of robustness.'}
    try:
        if suite_status(engine.path).get('status')=='Complete':return
        b=UpstoxBroker()
        for market in MARKETS:
            try:
                b.underlying=MARKETS[market];rows=history(b,market)
                check={'history':len(rows)}
                try:
                    q=b.quotes({'NSE':['99926000']}).get('99926000',{});cs=b.instruments()
                    check.update(quote_received=bool(q),contracts=len(cs))
                    if cs and q:
                        exp=min(c['expiry'] for c in cs);selected=sorted([c for c in cs if c['expiry']==exp],key=lambda c:abs(c['strike']-q['ltp']))[:4];qq=b.quotes({'NFO':[c['token'] for c in selected]});check['option_quotes_received']=len(qq)
                except Exception:check['live_check']='Unavailable'
                m=compare(rows,market);m['provider_checks']=check;result['markets'].append(m)
            except Exception as exc:result['markets'].append({'market':market,'status':'Unavailable','error_type':type(exc).__name__,'results':[]})
        result['status']='Complete' if all(m['status']=='Complete' for m in result['markets']) else 'Partial'
        with sqlite3.connect(engine.path,timeout=5) as db:db.execute('INSERT OR REPLACE INTO strategy_suite VALUES(1,?)',(json.dumps(result,allow_nan=False),))
        # Log aggregate statistics only, never source rows, keys or broker tokens.
        print('STRATEGY SUITE | '+json.dumps(result,allow_nan=False),flush=True)
    finally:
        with engine.lock:engine.research_busy=False

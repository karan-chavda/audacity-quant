"""Private, read-only research. No account, order, fund or execution endpoints."""
import datetime as dt, math, os, time, threading, json
from statistics import mean, pstdev
import requests
from engine import features, vector, parse_time, now, fresh, fill_price
from threadpoolctl import threadpool_limits

CACHE={}; LOCK=threading.Lock()
def valid_number(v):
    try:
        n=float(v)
        return n if math.isfinite(n) else None
    except (TypeError,ValueError): return None
def fetch_market(kind,params):
    allowed={'fii':'/v2/market/fii','dii':'/v2/market/dii','oi':'/v2/market/oi','maxpain':'/v2/market/max-pain','news':'/v2/news'}
    if kind not in allowed:raise ValueError('Unsupported dataset')
    token=os.getenv('UPSTOX_ANALYTICS_TOKEN','').strip().removeprefix('Bearer ')
    if not token:return {'status':'Not configured','data':None}
    key=(kind,tuple(sorted(params.items())))
    with LOCK:
        old=CACHE.get(key); ttl=300 if kind=='news' else 600
        if old and time.monotonic()-old[0]<ttl:return old[1]
        try:
            with requests.Session() as s:
                s.trust_env=False
                r=s.get('https://api.upstox.com'+allowed[kind],params=params,headers={'Authorization':'Bearer '+token,'Accept':'application/json'},timeout=(3,8),allow_redirects=False)
                if r.status_code!=200:result={'status':'Provider HTTP '+str(r.status_code),'data':None}
                else:
                    o=r.json();result={'status':'Provider response received','data':o.get('data')} if o.get('status')=='success' else {'status':'Provider rejected request','data':None}
        except Exception:result={'status':'Provider unavailable','data':None}
        result.update(source='Upstox',requested_at=now().isoformat(),query=params)
        if result['data'] is None and old and old[1]['data'] is not None:return {**old[1],'status':'Cached data; refresh unsuccessful'}
        if len(CACHE)>=24:CACHE.clear()
        CACHE[key]=(time.monotonic() if result['data'] is not None else time.monotonic()-ttl+60,result)
        return result
def flow_rows(data,segment):
    out=[]
    if not isinstance(data,dict):return out
    for x in data.get(segment,[]) or []:
        if not isinstance(x,dict):continue
        t=x.get('time_stamp'); buy=valid_number(x.get('buy_amount'));sell=valid_number(x.get('sell_amount'))
        if t is None or buy is None or sell is None:continue
        z=parse_time(t)
        out.append({'date':z.date().isoformat() if z else str(t)[:40],'buy':buy,'sell':sell,'net':round(buy-sell,4)})
    return sorted(out,key=lambda x:x['date'],reverse=True)[:100]
def institutional(kind,expiry=None,day=None):
    if kind in ('fii','dii'):
        segment='NSE_EQ|CASH';d=fetch_market(kind,{'data_type':segment,'interval':'1D'})
        return {**d,'rows':flow_rows(d['data'],segment),'note':'NSE cash daily reported activity. Not live intraday positioning. Amounts in provider-reported units; verify units against official report.'}
    if kind in ('oi','maxpain'):
        ex=dt.date.fromisoformat(expiry or ''); date=dt.date.fromisoformat(day or '')
        if date>now().date() or date<now().date()-dt.timedelta(days=365) or ex<date:raise ValueError('Invalid market data date / expiry')
        p={'instrument_key':'NSE_INDEX|Nifty 50','expiry':ex.isoformat(),'date':date.isoformat()}
        if kind=='maxpain':p['bucket_interval']='60'
        return {**fetch_market(kind,p),'note':'Provider-reported expiry/date observations; not executable quotes or price forecasts.'}
    if kind=='news':
        d=fetch_market(kind,{'category':'instrument_keys','instrument_keys':'NSE_EQ|INE040H01021,NSE_EQ|INE002A01018','page_size':'25'})
        return {**d,'note':'Instrument-specific news for HDFC Bank and Reliance only; research display, not a validated market-wide sentiment or execution veto.'}
    raise ValueError('Unsupported dataset')
def model_lab(rows):
    f=features(rows); regime=None
    if f:
        ratio=f['atr']/rows[-1][4]*100
        recent=[features(rows[max(0,i-79):i+1]) for i in range(max(30,len(rows)-80),len(rows))]
        vals=[v['atr']/rows[i][4]*100 for i,v in zip(range(max(30,len(rows)-80),len(rows)),recent) if v]
        relative=ratio/mean(vals) if vals and mean(vals)>0 else None
        regime={'label':'TREND UP' if f['trend']>.35 else 'TREND DOWN' if f['trend']<-.35 else 'RANGE / TRANSITION','atr_pct':round(ratio,4),'relative_atr':round(relative,3) if relative is not None else None,'trend_atr':round(f['trend'],3),'timestamp':rows[-1][0]}
    out={'status':'Insufficient history','samples':0,'regime':regime,'models':[],'note':'Exploratory chronological holdout, three-bar purge. Uncalibrated 15-minute index direction probabilities, not option profit probabilities. No research model controls execution.'}
    X=[];y=[]
    for i in range(60,len(rows)-3):
        t=parse_time(rows[i][0]);u=parse_time(rows[i+3][0])
        if not t or not u or t.date()!=u.date() or (u-t).total_seconds()!=900:continue
        z=features(rows[max(0,i-79):i+1])
        if z:X.append(vector(z));y.append(int(rows[i+3][4]>rows[i][4]))
    cut=int(len(y)*.75);out['samples']=len(y)
    if not f or cut<80 or len(y)-cut<25 or len(set(y[:cut-3]))<2:return out
    try:
        from sklearn.linear_model import LogisticRegression
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        from sklearn.metrics import brier_score_loss
        baseline=max(sum(y[cut:]),len(y)-cut-sum(y[cut:]))/(len(y)-cut)
        with threadpool_limits(limits=1):
            for name,m in [('Logistic regression',make_pipeline(StandardScaler(),LogisticRegression(max_iter=300))),('Histogram gradient boosting',HistGradientBoostingClassifier(max_iter=60,max_leaf_nodes=7,min_samples_leaf=20,random_state=42))]:
                m.fit(X[:cut-3],y[:cut-3]);p=m.predict_proba(X[cut:])[:,1]
                out['models'].append({'name':name,'accuracy_pct':round(m.score(X[cut:],y[cut:])*100,2),'baseline_pct':round(baseline*100,2),'brier':round(brier_score_loss(y[cut:],p),4),'p_up_pct':round(float(m.predict_proba([vector(f)])[0][1])*100,2),'train':cut-3,'test':len(y)-cut})
        out['status']='Holdout comparison complete'
    except Exception:out['status']='Model comparison unavailable'
    return out
def replay(records,token,quantity,fee):
    if not token.startswith(('NSE_FO|','BSE_FO|')) or not token[7:].isdigit() or not 1<=quantity<=10000 or not 0<=fee<=1000:raise ValueError('Invalid replay inputs')
    events=[]
    for ts,body in records:
        try:
            t=parse_time(ts);q=json.loads(body).get('quotes',{}).get(token,{})
            if not t or not fresh(q,t):continue
            a=fill_price(q,'sell',quantity);b=fill_price(q,'buy',quantity)
            if a is not None and b is not None and a>=b:events.append({'time':ts,'ask':a,'bid':b})
        except (ValueError,TypeError,KeyError):continue
    return {'events':events,'quantity':quantity,'fee':fee,'note':'Actual recorded depth only; select an earlier ask and later bid to calculate a hypothetical fill. No queue guarantee or interpolation; no change to ledger.'}

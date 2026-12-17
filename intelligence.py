"""Optional live news, option pricing and market statistics. Never sends orders."""
import math, os, datetime as dt
import requests
from statistics import pstdev, mean

RISK_WORDS=('rate hike','rate cut','repo rate','monetary policy','emergency','missile','ceasefire','tariff','market crash','circuit breaker','war breaks','inflation data','federal reserve')

def news():
    key=os.getenv('NEWSAPI_KEY','')
    if not key: return {'status':'Not configured','items':[],'risk':False,'note':'Add a licensed NewsAPI key; no news signals are invented.'}
    try:
        r=requests.get('https://newsapi.org/v2/everything',params={'q':'NIFTY OR "Reserve Bank of India" OR "Indian stock market" OR "Federal Reserve"','language':'en','sortBy':'publishedAt','pageSize':25,'from':(dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=1)).isoformat()},headers={'X-Api-Key':key},timeout=8,allow_redirects=False); r.raise_for_status(); obj=r.json()
        if obj.get('status')!='ok': raise ValueError()
        items=[]; flagged=False; recent=0; now=dt.datetime.now(dt.timezone.utc)
        for a in obj.get('articles',[]):
            title=str(a.get('title') or '')[:300]; published=a.get('publishedAt') or ''; t=dt.datetime.fromisoformat(published.replace('Z','+00:00')); age=(now-t).total_seconds(); hits=[w for w in RISK_WORDS if w in title.lower()]; risk=bool(hits and 0<=age<=3600); flagged|=risk; recent+=int(0<=age<=3600)
            items.append({'title':title,'source':str((a.get('source') or {}).get('name',''))[:80],'published':published,'risk':risk,'tags':hits})
        return {'status':'Provider connected' if recent else 'No recent headlines / possible delay','items':items,'risk':flagged,'note':'Headline event filter, not a directional sentiment model. Provider plan may delay news.'}
    except Exception: return {'status':'Unavailable','items':[],'risk':False,'note':'News provider failed; no fabricated stories.'}

def metrics(trades,capital):
    p=[x['pnl'] for x in reversed(trades)]; curve=[capital]; peak=capital; dd=0
    for x in p:
        curve.append(curve[-1]+x); peak=max(peak,curve[-1]); dd=max(dd,(peak-curve[-1])/peak*100 if peak>0 else 0)
    gains=sum(max(0,x) for x in p); losses=sum(max(0,-x) for x in p)
    n=len(p); avg=mean(p) if p else None; sd=pstdev(p) if n>=30 else None; downside=(mean([min(0,x)**2 for x in p])**.5) if n>=30 else None; ordered=sorted(p); tail=ordered[:max(1,math.ceil(n*.05))] if n>=100 else []; peaks=[x['peak_net'] for x in trades if x.get('peak_net') is not None]; adverse=[x['worst_net'] for x in trades if x.get('worst_net') is not None]
    return {'trade_sharpe_like':round(avg/sd,3) if sd else None,'trade_sortino_like':round(avg/downside,3) if downside else None,'trade_var95_rupees':round(max(0,-tail[-1]),2) if tail else None,'trade_es95_rupees':round(max(0,-mean(tail)),2) if tail else None,'mean_mfe':round(mean(peaks),2) if peaks else None,'mean_mae':round(mean(adverse),2) if adverse else None,'count':len(p),'win_rate':round(100*sum(x>0 for x in p)/len(p),2) if p else None,'profit_factor':round(gains/losses,2) if losses else None,'max_drawdown':round(dd,2),'avg_trade':round(mean(p),2) if p else None,'curve':curve[-301:],'gross_gain':round(gains,2),'gross_loss':round(losses,2)}

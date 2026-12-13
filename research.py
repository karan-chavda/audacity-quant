"""Read-only research. Never executes orders."""
import math, datetime as dt, threading, time
from statistics import mean
import requests
from engine import features, parse_time

def index_backtest(rows,cost_bps=5,hold=3,strategy='breakout'):
    if strategy not in ('breakout','ema','mean_reversion') or not 0<=cost_bps<=100 or not 1<=hold<=12: raise ValueError('Invalid parameters')
    curve=[100.0]; trades=[]; i=60
    while i+hold<len(rows):
        f=features(rows[max(0,i-79):i+1]); t=parse_time(rows[i][0])
        if not f or not t or not dt.time(9,20)<=t.time()<dt.time(14,55):
            i+=1; continue
        if strategy=='breakout':
            sign=1 if f['trend']>.15 and f['breakout_up']>0 and 50<f['rsi']<78 else -1 if f['trend']<-.15 and f['breakout_down']>0 and 22<f['rsi']<50 else 0
        elif strategy=='ema':
            sign=1 if f['trend']>.25 and 50<f['rsi']<75 else -1 if f['trend']<-.25 and 25<f['rsi']<50 else 0
        else:
            sign=1 if abs(f['trend'])<.4 and f['rsi']<30 else -1 if abs(f['trend'])<.4 and f['rsi']>70 else 0
        if not sign: i+=1; continue
        entry=rows[i+1]; exit=rows[i+hold]
        if any(parse_time(rows[j][0])!=t+dt.timedelta(minutes=5*(j-i)) for j in range(i+1,i+hold+1)) or exit[0][:10]!=entry[0][:10]:
            i+=1; continue
        ret=sign*(exit[4]/entry[1]-1)-cost_bps/10000
        trades.append({'time':entry[0],'exit':exit[0],'side':'LONG' if sign>0 else 'SHORT','entry':entry[1],'exit_price':exit[4],'return_pct':round(ret*100,5)})
        curve.append(curve[-1]*(1+ret)); i+=hold+1
    p=[x['return_pct'] for x in trades]; peak=100; dd=0
    for v in curve:
        peak=max(peak,v); dd=max(dd,(peak-v)/peak*100)
    return {'strategy':strategy,'cost_bps':cost_bps,'hold_bars':hold,'candles':len(rows),'start':rows[0][0] if rows else None,'end':rows[-1][0] if rows else None,'count':len(p),'win_rate':round(sum(x>0 for x in p)/len(p)*100,2) if p else None,'return_pct':round(curve[-1]-100,4) if p else None,'max_drawdown':round(dd,4) if p else None,'average_pct':round(mean(p),5) if p else None,'curve':[round(v,5) for v in curve] if p else [],'trades':trades[-200:],'note':'Historical NIFTY index direction proxy only; not executable index or option P&L. Rules have not been independently validated. No overnight trades.'}
COUNTRIES={'IND':'India','USA':'United States','CHN':'China','JPN':'Japan','GBR':'United Kingdom','DEU':'Germany','BRA':'Brazil','WLD':'World'}
INDICATORS={'growth':('NY.GDP.MKTP.KD.ZG','Real GDP growth (%)'),'inflation':('FP.CPI.TOTL.ZG','Consumer inflation (%)'),'unemployment':('SL.UEM.TOTL.ZS','Unemployment (% of labor force)'),'gdp':('NY.GDP.MKTP.CD','GDP (current USD)'),'trade':('NE.TRD.GNFS.ZS','Trade (% of GDP)')}
_cache={}; _lock=threading.Lock()
def macro(country,indicator):
    if country not in COUNTRIES or indicator not in INDICATORS: raise ValueError('Unsupported series')
    key=(country,indicator); code,label=INDICATORS[indicator]
    with _lock:
        cached=_cache.get(key)
        if cached and time.monotonic()-cached[0]<21600: return cached[1]
        try:
            r=requests.get('https://api.worldbank.org/v2/country/'+country+'/indicator/'+code,params={'format':'json','per_page':30,'source':2},timeout=(4,8),allow_redirects=False)
            r.raise_for_status(); obj=r.json()
            values=[{'year':str(x['date']),'value':float(x['value'])} for x in obj[1] or [] if x.get('value') is not None and math.isfinite(float(x['value']))]
            result={'status':'Historical annual observations' if values else 'No data','country':COUNTRIES[country],'indicator':label,'source':'World Bank WDI','code':code,'last_updated':obj[0].get('lastupdated'),'observations':sorted(values,key=lambda x:x['year']),'fetched_at':dt.datetime.now(dt.timezone.utc).isoformat()}
        except Exception:
            result={'status':'Provider unavailable','country':COUNTRIES[country],'indicator':label,'source':'World Bank WDI','code':code,'observations':[]}
            if cached and cached[1]['observations']: return {**cached[1],'status':'Cached historical observations; refresh failed'}
        _cache[key]=(time.monotonic() if result['observations'] else time.monotonic()-21540,result); return result

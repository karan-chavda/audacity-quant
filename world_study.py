"""Independent research only. No trading controls or order endpoints."""
import datetime as dt, json, sqlite3, math
from urllib.parse import quote
from engine import UpstoxBroker, MARKETS, features, parse_time, session_open, now, num
from suite import stats

NAMES=('multi_timeframe','compression_breakout','liquidity_sweep','gap_fade','opening_to_close','rest_of_day_momentum','brahmastra_partial')
def read_candles(b,key,end,chunks,volume=False):
    out={}
    for k in range(chunks):
        hi=end-dt.timedelta(days=28*k);lo=hi-dt.timedelta(days=27)
        raw=b.call('/v3/historical-candle/'+quote(key,safe='')+'/minutes/5/'+hi.isoformat()+'/'+lo.isoformat(),label='study '+key.split('|')[0]+' history')
        for r in (raw or {}).get('candles',[]):
            try:
                t=parse_time(r[0]);o,h,l,c=map(num,r[1:5]);v=num(r[5]) if volume else 0
                if t and lo<=t.date()<=hi and session_open(t) and 0<l<=min(o,c)<=max(o,c)<=h and v>=0:out[t.isoformat()]=[t.isoformat(),o,h,l,c,v]
            except (ValueError,TypeError,IndexError):continue
    return sorted(out.values())
def indicators(rows):
    a=[];atr=None;upper=lower=None;direction=0;fast=slow=macsig=None;prevdiff=None;lastflip=-100;close=None;trs=[]
    for i,r in enumerate(rows):
        o,h,l,c=r[1:5];tr=max(h-l,abs(h-close),abs(l-close)) if close is not None else h-l;trs.append(tr)
        if i==19:atr=sum(trs)/20
        elif i>=20:atr=(atr*19+tr)/20
        fast=c if fast is None else fast+2/13*(c-fast);slow=c if slow is None else slow+2/27*(c-slow);mac=fast-slow;macsig=mac if macsig is None else macsig+2/10*(mac-macsig);diff=mac-macsig
        cross=1 if prevdiff is not None and prevdiff<=0<diff else -1 if prevdiff is not None and prevdiff>=0>diff else 0
        if atr is not None:
            u=(h+l)/2+2*atr;d=(h+l)/2-2*atr;prevdir=direction
            if upper is None:upper=u;lower=d;direction=-1
            else:
                upper=u if u<upper or close>upper else upper;lower=d if d>lower or close<lower else lower
                direction=1 if prevdir==-1 and c>upper else -1 if prevdir==1 and c<lower else prevdir
            if direction!=prevdir and prevdir:lastflip=i
        a.append((direction,lastflip,cross,atr));prevdiff=diff;close=c
    return a
def by_day(rows):
    groups={}
    for i,r in enumerate(rows):
        t=parse_time(r[0]);groups.setdefault(t.date(),[]).append(i)
    return groups
def higher_direction(rows,i,n):
    # Only complete contiguous groups ending at or before signal close; no incomplete higher-timeframe bars.
    end=parse_time(rows[i][0])+dt.timedelta(minutes=5);day=end.date()
    start=dt.datetime.combine(day,dt.time(9,15),end.tzinfo)
    complete=int((end-start).total_seconds()//(300*n));j=i-int((end-start).total_seconds()//300)%n
    if complete<3 or j-3*n+1<0:return 0
    block=rows[j-3*n+1:j+1];ts=[parse_time(r[0]) for r in block]
    if any(ts[k]!=ts[0]+dt.timedelta(minutes=5*k) for k in range(len(ts))) or ts[0].date()!=day:return 0
    cs=[block[k*n+n-1][4] for k in range(3)]
    return 1 if cs[0]<cs[1]<cs[2] else -1 if cs[0]>cs[1]>cs[2] else 0
def candidate(name,rows,i,inds,day_start,prior,vwap):
    f=features(rows[max(0,i-79):i+1])
    if not f:return 0
    p=rows[i];c=p[4];atr=f['atr'];trend=f['trend'];r=f['rsi'];w=rows[i-12:i]
    if name=='multi_timeframe':
        s=higher_direction(rows,i,3)
        h=higher_direction(rows,i,12)
        return 1 if s==h==1 and trend>.25 and f['breakout_up']>0 and 50<r<75 else -1 if s==h==-1 and trend<-.25 and f['breakout_down']>0 and 25<r<50 else 0
    if name=='compression_breakout':
        a=rows[i-6:i];b=rows[i-18:i-6]
        width=max(x[2] for x in a)-min(x[3] for x in a);old=max(x[2] for x in b)-min(x[3] for x in b)
        if old<=0 or width>old*.55 or width>2.5*atr:return 0
        return 1 if c>max(x[2] for x in a) and trend>0 else -1 if c<min(x[3] for x in a) and trend<0 else 0
    if name=='liquidity_sweep':
        hi=max(x[2] for x in w);lo=min(x[3] for x in w)
        return 1 if p[3]<lo and c>lo+.1*atr and c>p[1] and abs(trend)<.6 else -1 if p[2]>hi and c<hi-.1*atr and c<p[1] and abs(trend)<.6 else 0
    if name=='gap_fade':
        if prior is None or i-day_start!=5:return 0
        gap=(rows[day_start][1]-prior[4])/atr
        return -1 if gap>1.5 and c<rows[day_start][1] else 1 if gap<-1.5 and c>rows[day_start][1] else 0
    if name.startswith('brahmastra'):
        if prior is None or i-day_start<4:return 0
        direction,flip,cross,_=inds[i]
        if not direction or cross!=direction or not 0<=i-flip<=4 or flip<day_start:return 0
        H,L,C=prior[2:5];pivot=(H+L+C)/3;levels=(pivot,2*pivot-H,pivot-(H-L)) if direction==1 else (pivot,2*pivot-L,pivot+(H-L))
        if min(abs(c-x) for x in levels)>.5*atr:return 0
        if name=='brahmastra_vwap':
            if vwap is None:return 0
            if direction==1 and c>=vwap or direction==-1 and c<=vwap:return 0
        return direction
    return 0
def study(rows,market,names=NAMES):
    groups=by_day(rows);dates=sorted(groups)
    if len(dates)<8:return {'market':market,'status':'Insufficient sessions','candles':len(rows),'results':[]}
    cut=dates[int(len(dates)*.6)];inds=indicators(rows);times=[parse_time(r[0]) for r in rows];out=[]
    for name in names:
        gross={'development':[],'holdout':[]}
        for dnum,day in enumerate(dates):
            ids=groups[day];first=ids[0];last=ids[-1]
            if len(ids)!=75 or times[first].time()!=dt.time(9,15) or any(times[k]!=times[first]+dt.timedelta(minutes=5*(k-first)) for k in ids):continue
            prior=None
            if dnum:
                prev=[rows[k] for k in groups[dates[dnum-1]]]
                if len(prev)==75:prior=[None,prev[0][1],max(x[2] for x in prev),min(x[3] for x in prev),prev[-1][4]]
            target=gross['development' if day<cut else 'holdout']
            if name in ('opening_to_close','rest_of_day_momentum'):
                if prior is None:continue
                ref=rows[first+5][4] if name=='opening_to_close' else rows[first+68][4]
                s=1 if ref>prior[4] else -1 if ref<prior[4] else 0
                # Enter 15:00 open, exit 15:25 bar close. Research only, differs from production 15:15 cutoff.
                if s:target.append(s*(rows[last][4]/rows[first+69][1]-1))
                continue
            i=max(first+5,80);cumv=cump=0.;vmap={}
            if name=='brahmastra_vwap':
                for k in ids:
                    r=rows[k];v=r[5];cumv+=v;cump+=(r[2]+r[3]+r[4])/3*v;vmap[k]=cump/cumv if cumv>0 else None
            while i+1<last and times[i].time()<dt.time(15):
                s=candidate(name,rows,i,inds,first,prior,vmap.get(i))
                if not s:i+=1;continue
                entry=rows[i+1][1];j=min(i+6,last-3)
                if j<i+1:break
                exitprice=rows[j][4]
                if name.startswith('brahmastra'):
                    # Explicit research choices, not claimed to be all of creator's rules.
                    stop=min(x[3] for x in rows[i-2:i+1]) if s==1 else max(x[2] for x in rows[i-2:i+1])
                    j=last-3;exitprice=rows[j][4]
                    if s*(entry-stop)<=0:i+=1;continue
                    for k in range(i+1,j+1):
                        o,h,l,c=rows[k][1:5]
                        if s==1 and l<=stop or s==-1 and h>=stop:
                            exitprice=min(o,stop) if s==1 else max(o,stop);j=k;break
                        if inds[k][2]==-s and k<j:
                            j=k+1;exitprice=rows[j][1];break
                target.append(s*(exitprice/entry-1));i=j+1
        for bps in (5,10):
            dev=stats([v-bps/10000 for v in gross['development']]);test=stats([v-bps/10000 for v in gross['holdout']])
            out.append({'strategy':name,'cost_bps':bps,'development':dev,'holdout':test,'passes_screen':bool(test['trades']>=50 and test['win_rate']>=75 and test['expectancy_bps']>0 and test['profit_factor'] is not None and test['profit_factor']>1)})
    return {'market':market,'status':'Complete','candles':len(rows),'sessions':len(dates),'start':str(dates[0]),'end':str(dates[-1]),'holdout_start':str(cut),'results':out}
def current_future(b,market):
    ex='BSE' if market=='SENSEX' else 'NSE'
    data=b.call('/v2/instruments/search',{'query':market,'exchanges':ex,'segments':'FO','instrument_types':'FUT','expiry':'current_month'},'current futures discovery')
    candidates=[r for r in (data or []) if r.get('instrument_type')=='FUT' and r.get('underlying_key')==MARKETS[market] and str(r.get('instrument_key','')).startswith(ex+'_FO|')]
    if not candidates:return None
    c=min(candidates,key=lambda r:r.get('expiry',''));return c['instrument_key']
def read_result(path):
    with sqlite3.connect(path,timeout=5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS world_study(id INTEGER PRIMARY KEY,body TEXT)')
        r=db.execute('SELECT body FROM world_study WHERE id=1').fetchone()
    return json.loads(r[0]) if r else {'status':'Not run'}
def run_world(engine):
    with engine.lock:
        if engine.research_busy:return
        if engine.pos or engine.auto:
            if read_result(engine.path).get('status')!='Complete':
                with sqlite3.connect(engine.path,timeout=5) as db:db.execute('INSERT OR REPLACE INTO world_study VALUES(1,?)',(json.dumps({'status':'Blocked: pause entries and resolve open position first','markets':[]}),))
            print('WORLD STUDY | blocked by active position or auto mode',flush=True);return
        engine.research_busy=True
    try:
        if read_result(engine.path).get('status')=='Complete':return
        with sqlite3.connect(engine.path,timeout=5) as db:db.execute('INSERT OR REPLACE INTO world_study VALUES(1,?)',(json.dumps({'status':'Running','markets':[]}),))
        b=UpstoxBroker();result={'status':'Complete','markets':[],'note':'Earlier historical window not used in V6 comparison; fixed rules, 60/40 chronological split, no parameter search. Repeated research is not prospective validation. 30-minute index proxy exits except Brahmastra partial stop/MACD exit and final-half-hour momentum. 5/10 bps assumed cost. Brahmastra partial omits VWAP; pivot tolerance 0.5 ATR14, three-bar stop and MACD exit are explicit research choices. Futures VWAP is a typical-price times volume approximation on current contract only, not option P&L. No promotion.'}
        end=dt.date(2026,9,23)
        for market,key in MARKETS.items():
            try:result['markets'].append(study(read_candles(b,key,end,3),market))
            except Exception as e:result['markets'].append({'market':market,'status':'Unavailable','error_type':type(e).__name__,'results':[]})
        for market in MARKETS:
            name=market+' current futures / Brahmastra'
            try:
                key=current_future(b,market)
                if not key:raise ValueError('No verified matching current future')
                rows=read_candles(b,key,now().date()-dt.timedelta(days=1),1,True)
                if not rows or sum(x[5] for x in rows)<=0:raise ValueError('No actual volume')
                result['markets'].append(study(rows,name,('brahmastra_vwap',)))
            except Exception as e:result['markets'].append({'market':name,'status':'Unavailable','error_type':type(e).__name__,'results':[]})
        if any(m['status']!='Complete' for m in result['markets']):result['status']='Partial'
        with sqlite3.connect(engine.path,timeout=5) as db:db.execute('INSERT OR REPLACE INTO world_study VALUES(1,?)',(json.dumps(result,allow_nan=False),))
        print('WORLD STUDY | '+json.dumps(result,allow_nan=False),flush=True)
    finally:
        with engine.lock:engine.research_busy=False

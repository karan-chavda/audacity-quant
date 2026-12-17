"""Read-only market data + virtual ledger. No real order API exists here."""
import datetime as dt, math, threading, time, json, sqlite3, os
from zoneinfo import ZoneInfo
import requests
from intelligence import news, metrics
IST=ZoneInfo('Asia/Kolkata')
BASE='https://apiconnect.angelone.in'
MASTER='https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json'
INDEX='99926000'
MARKETS={'NIFTY':'NSE_INDEX|Nifty 50','BANKNIFTY':'NSE_INDEX|Nifty Bank','SENSEX':'BSE_INDEX|SENSEX'}
def now(): return dt.datetime.now(IST)
def stamp(): return now().isoformat(timespec='seconds')
NSE_HOLIDAYS={'2026-12-25'}|{d.strip() for d in os.getenv('NSE_HOLIDAYS','').split(',') if d.strip()}
def trading_day(t): return t.weekday()<5 and t.date().isoformat() not in NSE_HOLIDAYS
def session_open(t): return trading_day(t) and dt.time(9,15)<=t.time()<dt.time(15,30)
def poll_delay(t,configured,position=False,failed=False):
    if not configured: return 60
    if not session_open(t):
        if trading_day(t) and t.time()<dt.time(9,15):
            return max(1,min(60,(dt.datetime.combine(t.date(),dt.time(9,15),IST)-t).total_seconds()))
        return 60
    return 20 if failed and not position else 5
def parse_time(s):
    if not s: return None
    try:
        if isinstance(s,(int,float)): return dt.datetime.fromtimestamp(s/1000 if s>1e12 else s,IST)
        try: t=dt.datetime.fromisoformat(s)
        except ValueError:
            for f in ('%d-%b-%Y %H:%M:%S','%d-%m-%Y %H:%M:%S','%d %b %Y %H:%M:%S','%d/%m/%Y %H:%M:%S'):
                try: t=dt.datetime.strptime(s,f); break
                except ValueError: pass
            else: return None
        return t.replace(tzinfo=IST) if t.tzinfo is None else t.astimezone(IST)
    except (TypeError,ValueError,OverflowError): return None
def fresh(q,t=None):
    t=t or now(); ts=parse_time(q.get('exchFeedTime') or q.get('exchangeFeedTime'))
    return bool(ts and -5<=(t-ts).total_seconds()<=25 and ts.date()==t.date())
def num(x):
    v=float(x)
    if not math.isfinite(v): raise ValueError('Nonfinite value')
    return v
def depth(q,side):
    rows=(q.get('depth') or {}).get(side) or []
    good=[]
    for r in rows:
        try:
            p=num(r['price']); qty=int(r['quantity'])
            if p>0 and qty>0: good.append((p,qty))
        except (KeyError,TypeError,ValueError): continue
    return sorted(good,reverse=side=='buy')
def fill_price(q,side,qty):
    # Full virtual fill only if the displayed book covers the quantity.
    remaining=qty; total=0
    for p,n in depth(q,side):
        take=min(remaining,n); total+=take*p; remaining-=take
        if not remaining: return round(total/qty,4)
    return None
class Broker:
    def __init__(self): self.key=os.getenv('ANGEL_API_KEY',''); self.jwt=os.getenv('ANGEL_JWT',''); self.s=requests.Session(); self.s.trust_env=False; self.last_call=0
    def configured(self): return bool(self.key and self.jwt)
    def headers(self):
        return {'Authorization':'Bearer '+self.jwt.removeprefix('Bearer '),'X-PrivateKey':self.key,'X-UserType':'USER','X-SourceID':'WEB','X-ClientLocalIP':os.getenv('ANGEL_LOCAL_IP','127.0.0.1'),'X-ClientPublicIP':os.getenv('ANGEL_PUBLIC_IP','127.0.0.1'),'X-MACAddress':os.getenv('ANGEL_MAC','00:00:00:00:00:00'),'Accept':'application/json','Content-Type':'application/json'}
    def call(self,path,payload):
        if not self.configured(): raise RuntimeError('SmartAPI credentials not configured')
        # Conservative combined rate: no more than one request per second.
        time.sleep(max(0,1.1-(time.monotonic()-self.last_call))); self.last_call=time.monotonic()
        r=self.s.post(BASE+path,json=payload,headers=self.headers(),timeout=(5,10),allow_redirects=False)
        if r.status_code!=200: raise RuntimeError('SmartAPI HTTP '+str(r.status_code))
        obj=r.json()
        if obj.get('status') is not True: raise RuntimeError('SmartAPI rejected request; check session and permissions')
        return obj.get('data')
    def quotes(self,tokens):
        data=self.call('/rest/secure/angelbroking/market/v1/quote/',{'mode':'FULL','exchangeTokens':tokens})
        return {str(q['symbolToken']):q for q in (data or {}).get('fetched',[])}
    def candles(self):
        t=now(); data=self.call('/rest/secure/angelbroking/historical/v1/getCandleData',{'exchange':'NSE','symboltoken':INDEX,'interval':'FIVE_MINUTE','fromdate':(t-dt.timedelta(days=12)).strftime('%Y-%m-%d 09:15'),'todate':t.strftime('%Y-%m-%d %H:%M')})
        out={}
        for x in data or []:
            try:
                z=parse_time(x[0]); o,h,l,c=map(num,x[1:5]);
                if z and z+dt.timedelta(minutes=5)<=t and min(o,h,l,c)>0 and l<=min(o,c)<=max(o,c)<=h:
                    out[z.isoformat()]=[z.isoformat(),o,h,l,c]
            except (ValueError,TypeError,IndexError): continue
        return sorted(out.values())
    def greeks(self,expiry):
        data=self.call('/rest/secure/angelbroking/marketData/v1/optionGreek',{'name':'NIFTY','expirydate':dt.date.fromisoformat(expiry).strftime('%d%b%Y').upper()})
        out={}
        for r in data or []:
            try:
                k=(float(r['strikePrice']),r['optionType']); out[k]={x:num(r[x]) for x in ('delta','gamma','theta','vega','impliedVolatility')}
            except (TypeError,KeyError,ValueError): continue
        return out
    def instruments(self):
        r=self.s.get(MASTER,timeout=(10,40),allow_redirects=False); r.raise_for_status(); result=[]
        for x in r.json():
            try:
                if x['exch_seg']!='NFO' or x['name']!='NIFTY' or x['instrumenttype']!='OPTIDX': continue
                e=dt.datetime.strptime(x['expiry'],'%d%b%Y').date(); typ=x['symbol'][-2:]; strike=num(x['strike'])/100; lot=int(x['lotsize'])
                if typ in ('CE','PE') and e>now().date() and strike>0 and lot>0:
                    result.append({'token':str(x['token']),'symbol':x['symbol'],'expiry':e.isoformat(),'type':typ,'strike':strike,'lot':lot})
            except (KeyError,TypeError,ValueError): continue
        if not result: raise RuntimeError('No eligible NIFTY instruments')
        return result

class UpstoxBroker:
    """Read-only Upstox Analytics Token adapter. Only allowlisted GET routes."""
    name='Upstox'
    underlying='NSE_INDEX|Nifty 50'
    def __init__(self):
        self.token=os.getenv('UPSTOX_ANALYTICS_TOKEN','').strip().removeprefix('Bearer ')
        self.s=requests.Session(); self.s.trust_env=False; self.last_call=0; self.last_error=None
        self.verified=set(); self.history=[]; self.history_date=None
    def configured(self): return bool(self.token)
    def call(self,path,params=None,label='market data'):
        if not self.configured(): raise RuntimeError('Upstox analytics token missing')
        allowed=('/v2/market-quote/quotes','/v2/option/contract','/v2/option/chain','/v2/instruments/search')
        if path not in allowed and not path.startswith('/v3/historical-candle/'): raise RuntimeError('Read-only route denied')
        time.sleep(max(0,1.1-(time.monotonic()-self.last_call))); self.last_call=time.monotonic()
        self.last_error=None
        try:
            r=self.s.get('https://api.upstox.com'+path,params=params,headers={'Authorization':'Bearer '+self.token,'Accept':'application/json'},timeout=(5,12),allow_redirects=False)
            if r.status_code!=200:
                self.last_error=f'Upstox {label} HTTP {r.status_code}'
                raise RuntimeError(self.last_error)
            obj=r.json()
            if obj.get('status')!='success':
                self.last_error=f'Upstox {label} rejected request'; raise RuntimeError(self.last_error)
            if label not in self.verified:
                self.verified.add(label); print('UPSTOX | authenticated '+label+' request succeeded',flush=True)
            return obj.get('data')
        except Exception:
            if not self.last_error: self.last_error=f'Upstox {label} unavailable'
            raise RuntimeError(self.last_error) from None
    @staticmethod
    def normalized_quote(q):
        # V2 full quote timestamp is documented as feed-update time; never use local request time.
        raw=q.get('timestamp')
        if isinstance(raw,str) and raw.isdigit(): raw=int(raw)
        t=parse_time(raw)
        if not t: return None
        try:
            price=num(q['last_price'])
            if price<=0: return None
        except (KeyError,TypeError,ValueError): return None
        return {'exchFeedTime':t.isoformat(),'ltp':price,'depth':q.get('depth') or {},'opnInterest':q.get('oi'),'tradeVolume':q.get('volume'),'last_trade_time':q.get('last_trade_time'),'ohlc':q.get('ohlc'),'net_change':q.get('net_change'),'provider':'Upstox','instrument_key':q.get('instrument_token')}
    def quotes(self,tokens):
        ids={INDEX:self.underlying} if INDEX in tokens.get('NSE',[]) else {}
        ids.update({k:k for k in tokens.get('NFO',[]) if k.startswith(('NSE_FO|','BSE_FO|'))})
        if not ids: return {}
        data=self.call('/v2/market-quote/quotes',{'instrument_key':','.join(ids.values())},'full quote')
        reverse={v:k for k,v in ids.items()}; result={}
        for q in (data or {}).values():
            k=reverse.get(q.get('instrument_token')); n=self.normalized_quote(q)
            if k and n: result[k]=n
        return result
    def instruments(self):
        data=self.call('/v2/option/contract',{'instrument_key':self.underlying},'option contracts')
        out=[]
        for r in data or []:
            try:
                expiry=dt.date.fromisoformat(r['expiry']); typ=r['instrument_type']; lot=int(r['lot_size']); strike=num(r['strike_price']); key=r['instrument_key']
                if r.get('underlying_key')!=self.underlying or not key.startswith('BSE_FO|' if self.underlying.startswith('BSE_INDEX|') else 'NSE_FO|') or typ not in ('CE','PE') or expiry<=now().date() or lot<=0 or strike<=0: continue
                out.append({'token':key,'symbol':r['trading_symbol'],'expiry':expiry.isoformat(),'type':typ,'strike':strike,'lot':lot,'underlying':self.underlying})
            except (ValueError,KeyError,TypeError): continue
        if not out: self.last_error='Upstox returned no eligible contracts'; raise RuntimeError(self.last_error)
        return out
    def candles(self):
        from urllib.parse import quote
        t=now(); key=quote(self.underlying,safe=''); prefix='/v3/historical-candle/'
        if self.history_date!=t.date():
            d=self.call(prefix+key+'/minutes/5/'+(t.date()-dt.timedelta(days=1)).isoformat()+'/'+(t.date()-dt.timedelta(days=12)).isoformat(),label='historical candles')
            self.history=(d or {}).get('candles',[]); self.history_date=t.date()
        d=self.call(prefix+'intraday/'+key+'/minutes/5',label='intraday candles')
        out={}
        for x in self.history+((d or {}).get('candles') or []):
            try:
                z=parse_time(x[0]); o,h,l,c=map(num,x[1:5])
                if z and session_open(z) and z+dt.timedelta(minutes=5)<=t and min(o,h,l,c)>0 and l<=min(o,c)<=max(o,c)<=h:
                    out[z.isoformat()]=[z.isoformat(),o,h,l,c]
            except (ValueError,TypeError,IndexError): continue
        return sorted(out.values())
    def greeks(self,expiry):
        data=self.call('/v2/option/chain',{'instrument_key':self.underlying,'expiry_date':expiry},'option chain')
        out={}
        for r in data or []:
            for typ,field in [('CE','call_options'),('PE','put_options')]:
                try:
                    g=r[field]['option_greeks']; k=(num(r['strike_price']),typ)
                    if r.get('expiry')!=expiry: continue
                    out[k]={**{x:num(g[x]) for x in ('delta','gamma','theta','vega')},'impliedVolatility':num(g['iv'])}
                except (TypeError,KeyError,ValueError): continue
        return out

def ema(xs,n):
    v=xs[0]; a=2/(n+1)
    for x in xs[1:]: v=a*x+(1-a)*v
    return v
def features(rows):
    if len(rows)<30: return None
    c=[x[4] for x in rows]; changes=[b-a for a,b in zip(c[-15:-1],c[-14:])]; up=sum(max(x,0) for x in changes); down=sum(max(-x,0) for x in changes); rsi=100*up/(up+down) if up+down else 50
    atr=sum(max(x[2]-x[3],abs(x[2]-p[4]),abs(x[3]-p[4])) for p,x in zip(rows[-15:-1],rows[-14:]))/14
    if atr<=0: return None
    fast=ema(c[-40:],9); slow=ema(c[-60:],21); hi=max(x[2] for x in rows[-7:-1]); lo=min(x[3] for x in rows[-7:-1]); last=c[-1]
    return {'ema9':fast,'ema21':slow,'rsi':rsi,'atr':atr,'breakout_up':(last-hi)/atr,'breakout_down':(lo-last)/atr,'trend':(fast-slow)/atr,'momentum':(last-c[-4])/atr,'return5':last/c[-6]-1}
def vector(f): return [f[k] for k in ('rsi','breakout_up','breakout_down','trend','momentum','return5')]
def forecast(rows):
    # Advisory only: train on past completed index candles, not on future data or options P&L.
    try:
        from sklearn.linear_model import LogisticRegression
        from sklearn.preprocessing import StandardScaler
        from sklearn.pipeline import make_pipeline
        X=[]; y=[]
        for i in range(60,len(rows)-3):
            if rows[i][0][:10]!=rows[i+3][0][:10]: continue
            f=features(rows[max(0,i-80):i+1]);
            if f: X.append(vector(f)); y.append(int(rows[i+3][4]>rows[i][4]))
        cut=int(len(y)*.75)
        if cut<80 or len(y)-cut<25 or len(set(y[:cut-3]))<2: return {'status':'Insufficient training history'}
        model=make_pipeline(StandardScaler(),LogisticRegression(max_iter=500)); model.fit(X[:cut-3],y[:cut-3]); acc=float(model.score(X[cut:],y[cut:])); baseline=max(sum(y[cut:]),len(y)-cut-sum(y[cut:]))/(len(y)-cut)
        f=features(rows); p=float(model.predict_proba([vector(f)])[0][1]); return {'status':'Experimental / advisory only','p_up':round(p*100,1),'accuracy':round(acc*100,1),'baseline':round(baseline*100,1),'samples':len(y),'horizon':'15 minutes','note':'Uncalibrated direction probability; not a trade win probability.'}
    except Exception: return {'status':'Model unavailable'}
DEFAULT={'capital':25000,'max_trade_pct':10,'daily_loss_pct':2,'stop_pct':15,'target_pct':25,'fee_per_side':35,'max_spread_pct':2,'max_trades':3,'require_news':0,'require_model':0,'require_greeks':0,'trail_enabled':1,'trail_activation_pct':10,'trail_giveback_pct':35,'break_even_pct':5,'planned_trade_risk_pct':5,'reversal_exit':1,'volatility_trail':0,'volatility_multiplier':3}
class Engine:
    def __init__(self,path='ledger.sqlite3',broker=None):
        self.lock=threading.RLock(); self.broker=broker or (UpstoxBroker() if os.getenv('UPSTOX_ANALYTICS_TOKEN','').strip() else Broker()); self.path=path; self.db=sqlite3.connect(path,check_same_thread=False); self.db.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, body TEXT)'); self.db.commit(); self.cfg=DEFAULT.copy(); self.trades=[]; self.pos=None; self.logs=[]; self.auto=False; self.halted=False; self.pending=False; self.candles=[]; self.options=[]; self.contracts=[]; self.quotes={}; self.index=None; self.ind=None; self.model={'status':'Waiting for history'}; self.signal='NO TRADE'; self.reason='Connect market-data provider'; self.status='Disconnected'; self.last_poll=None; self.last_candle=0; self.last_master=None; self.last_entry_bar=None; self.last_error_log=0; self.news={'status':'Waiting','items':[],'risk':False}; self.last_news=0; self.greeks={}; self.last_greeks=0; self.greeks_exp=None; self.greeks_status='Waiting'; self.db.execute('CREATE TABLE IF NOT EXISTS observations (time TEXT PRIMARY KEY, body TEXT)'); self.db.commit()
        self.db.execute('CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, body TEXT NOT NULL)'); self.db.commit()
        self.market='NIFTY'; self.requested_market=None; self.research_busy=False; self.last_decision_key=None; self.rejection_keys={}; self.last_exit_bar=None; self.last_position_check=None
        row=self.db.execute('SELECT body FROM state WHERE id=1').fetchone()
        if row:
            d=json.loads(row[0]); self.cfg.update(d['cfg']); self.trades=d['trades']; self.pos=d['pos']; self.logs=d['logs']; self.halted=d['halted']; self.pending=d.get('pending',False); self.last_entry_bar=d.get('last_entry_bar'); self.last_exit_bar=d.get('last_exit_bar'); self.market=d.get('market','NIFTY') if d.get('market','NIFTY') in MARKETS else 'NIFTY'
        if isinstance(self.broker,UpstoxBroker): self.broker.underlying=MARKETS[self.market]
        if self.pos: self.restore_excursion()
        self.log('SYSTEM','Started in paused paper mode. No live order capability.')
    def save(self):
        d={k:getattr(self,k) for k in ('cfg','trades','pos','logs','halted','pending','last_entry_bar','last_exit_bar','market')}; self.db.execute('INSERT OR REPLACE INTO state VALUES(1,?)',(json.dumps(d,allow_nan=False),)); self.db.commit()
    def log(self,kind,msg):
        self.logs=([{'time':stamp(),'kind':kind,'message':msg}]+self.logs)[:1000]; self.save()
    def decision(self,kind,reason,contract=None,details=None,dedupe=False):
        # All callers hold the engine lock. Deduplicate identical state/contract evaluations within a candle.
        bar=self.candles[-1][0] if self.candles else None
        category=('FULL_PREMIUM_LIMIT' if reason.startswith('Full premium at risk') else 'PLANNED_RISK_LIMIT' if reason.startswith('Planned stop risk') else reason)
        key=(kind,category,bar,contract,self.auto,self.halted,self.status)
        if dedupe and key==self.last_decision_key: return
        data={'kind':kind,'reason':reason,'contract':contract,'candle':bar,'signal':self.signal,'feed':self.status,'auto':self.auto,'halted':self.halted,'index':self.index.get('ltp') if self.index else None,'features':self.ind,'model':self.model,'news_status':self.news.get('status'),'news_risk':self.news.get('risk'),'policy':dict(self.cfg),'details':details or {}}
        if kind=='REJECT':
            if len(self.rejection_keys)>200: self.rejection_keys.clear()
            if key in self.rejection_keys:
                rowid,count,first=self.rejection_keys[key]; data.update(occurrences=count+1,first_seen=first)
                self.db.execute('UPDATE decisions SET time=?,body=? WHERE id=?',(stamp(),json.dumps(data,allow_nan=False),rowid)); self.db.commit(); self.rejection_keys[key]=(rowid,count+1,first); return
            data.update(occurrences=1,first_seen=stamp())
        cur=self.db.execute('INSERT INTO decisions(time,body) VALUES (?,?)',(stamp(),json.dumps(data,allow_nan=False)))
        if kind=='REJECT': self.rejection_keys[key]=(cur.lastrowid,1,data['first_seen'])
        if cur.lastrowid%100==0: self.db.execute('DELETE FROM decisions WHERE id<=?',(cur.lastrowid-10000,))
        self.db.commit()
        if dedupe:self.last_decision_key=key
    def decision_rows(self,limit=100):
        return [{'id':i,'time':t,**json.loads(b)} for i,t,b in self.db.execute('SELECT id,time,body FROM decisions ORDER BY id DESC LIMIT ?',(limit,))]
    def realized(self,day=None): return sum(t['pnl'] for t in self.trades if day is None or t['exit_time'][:10]==day)
    def mark(self):
        if not self.pos: return None
        q=self.quotes.get(self.pos['token'],{}); return fill_price(q,'buy',self.pos['qty']) if session_open(now()) and fresh(q) else None
    def net_at(self,pos,mark):
        return round((mark-pos['entry'])*pos['qty']-pos['entry_fee']-self.cfg['fee_per_side'],2)
    def restore_excursion(self):
        # Recover only observed executable marks, never invent fills or backdate exits.
        x=self.pos
        if not x: return
        x.setdefault('initial_stop',x['stop']); x.setdefault('peak_net',None); x.setdefault('worst_net',None)
        x.setdefault('protection_since',stamp()); x.setdefault('active_stop',x['stop'])
        entry=parse_time(x.get('entry_time'))
        if not entry:return
        records=self.db.execute('SELECT time,body FROM observations WHERE time>=? ORDER BY time DESC LIMIT 10000',(x['entry_time'],)).fetchall()
        for ts,body in reversed(records):
            try:
                t=parse_time(ts); q=json.loads(body).get('quotes',{}).get(x['token'],{})
                if not t or t<entry or not fresh(q,t):continue
                mark=fill_price(q,'buy',x['qty'])
                if mark is not None:self.track_excursion(mark,ts,save=False)
            except (ValueError,TypeError,KeyError):continue
        self.save()
    def track_excursion(self,m,ts=None,save=True):
        x=self.pos
        if not x or m is None:return
        ts=ts or stamp(); net=self.net_at(x,m); before=(x.get('peak_net'),x.get('worst_net'),x.get('active_stop'))
        x.setdefault('initial_stop',x['stop']); x.setdefault('protection_since',ts)
        if x.get('peak_net') is None or net>x['peak_net']:x['peak_net']=net;x['peak_time']=ts
        if x.get('worst_net') is None or net<x['worst_net']:x['worst_net']=net;x['worst_time']=ts
        floor=x.get('active_stop',x['initial_stop']); mode=x.get('protection_mode','FIXED')
        premium=x['entry']*x['qty']; fees=x['entry_fee']+self.cfg['fee_per_side']
        if self.cfg['trail_enabled'] and x['peak_net']>0:
            if x['peak_net']>=premium*self.cfg['break_even_pct']/100:
                b=x['entry']+fees/x['qty']
                if b>floor:floor=b;mode='BREAK EVEN'
            if x['peak_net']>=premium*self.cfg['trail_activation_pct']/100:
                locked=x['peak_net']*(1-self.cfg['trail_giveback_pct']/100)
                b=x['entry']+(locked+fees)/x['qty']
                if b>floor:floor=b;mode='TRAIL'
        # Experimental adaptive floor uses successive observed option bids, not index ATR.
        marks=x.setdefault('recent_marks',[])
        if not marks or marks[-1][0]!=ts:marks.append([ts,m]);del marks[:-24]
        if self.cfg['trail_enabled'] and self.cfg['volatility_trail'] and mode!='FIXED' and len(marks)>=12:
            changes=[abs(b[1]-a[1]) for a,b in zip(marks,marks[1:])]; distance=max(.05,sum(changes)/len(changes))*self.cfg['volatility_multiplier']
            peak_price=x['entry']+(x['peak_net']+fees)/x['qty'];candidate=peak_price-distance
            if candidate>floor:floor=candidate;mode='VOLATILITY TRAIL'
        x['active_stop']=floor;x['protection_mode']=mode
        changed=before!=(x.get('peak_net'),x.get('worst_net'),x.get('active_stop'))
        if save and changed:
            self.save()
            if before[2] is None or floor>before[2]:
                self.decision('PROTECTION','Exit floor raised: '+mode,x['symbol'],{'active_stop':floor,'peak_net':x['peak_net'],'worst_net':x['worst_net'],'net_at_floor':self.net_at(x,floor)})
    def monitor_position(self):
        # Called before ancillary data work, even while new entries are paused.
        if not self.pos:return False
        x=self.pos;m=self.mark();self.last_position_check=stamp(); entry=parse_time(x.get('entry_time'))
        if m is not None:self.track_excursion(m)
        if self.pending:self.close('Pending exit')
        elif now().time()>=dt.time(15,15) or (entry and entry.date()<now().date()):self.close('Session exit')
        elif m is not None:
            if m<=x['initial_stop']:self.close('Fixed stop loss reached')
            elif m<=x['active_stop']:self.close('Profit protection: '+x.get('protection_mode','TRAIL'))
            elif m>=x['target']:self.close('Profit target reached')
            elif self.daily_pnl()<=-self.cfg['capital']*self.cfg['daily_loss_pct']/100:self.close('Daily risk threshold reached')
        return self.pos is None
    def reversal_check(self):
        if not self.pos or not self.cfg['reversal_exit'] or not self.ind or not self.candles:return False
        x=self.pos;t=parse_time(self.candles[-1][0]); entry=parse_time(x['entry_time'])
        if not t or not entry or t<entry or not 0<=(now()-(t+dt.timedelta(minutes=5))).total_seconds()<=420:return False
        f=self.ind
        opposite=(x['type']=='CE' and f['trend']<-.15 and f['rsi']<45 and f['breakout_down']>0) or (x['type']=='PE' and f['trend']>.15 and f['rsi']>55 and f['breakout_up']>0)
        if opposite:
            self.close('Confirmed opposing completed-candle momentum')
            return True
        return False
    def daily_pnl(self):
        p=self.realized(now().date().isoformat()); m=self.mark()
        if self.pos and m is not None: p+=(m-self.pos['entry'])*self.pos['qty']-self.pos['entry_fee']-self.cfg['fee_per_side']
        return p
    def gate(self):
        if self.halted: return 'Emergency halt active'
        if self.requested_market: return 'Market switch pending'
        if self.research_busy: return 'Research validation running; entries paused'
        if self.pending: return 'Exit pending'
        if self.pos: return 'Position already open'
        t=now();
        if not session_open(t) or not dt.time(9,25)<=t.time()<dt.time(15,0): return 'Outside entry window (IST)'
        if self.news.get('risk'): return 'Recent high-impact headline; new entries blocked'
        if self.cfg['require_news'] and self.news.get('status')!='Provider connected': return 'Recent news feed required'
        if self.status!='Live' or not self.index or not fresh(self.index): return 'Fresh authenticated index quote required'
        if self.daily_pnl()<=-self.cfg['capital']*self.cfg['daily_loss_pct']/100: return 'Daily loss threshold reached'
        if sum(x['entry_time'][:10]==t.date().isoformat() for x in self.trades)>=self.cfg['max_trades']: return 'Daily trade limit reached'
        return None
    def buy(self,token,manual=False):
        err=self.gate();
        if err: raise ValueError(err)
        c=next((c for c in self.options if c['token']==token),None); q=self.quotes.get(token,{})
        if not c or not fresh(q): raise ValueError('Contract quote is unavailable or stale')
        greek=self.greeks.get((c['strike'],c['type'])) if self.greeks_exp==c['expiry'] and time.monotonic()-self.last_greeks<180 else None
        if self.cfg['require_greeks'] and (not greek or not 0<greek['impliedVolatility'] or not .25<=abs(greek['delta'])<=.75): raise ValueError('Greek filter: fresh IV and absolute delta 0.25–0.75 required')
        ask=depth(q,'sell'); bid=depth(q,'buy'); qty=c['lot']; p=fill_price(q,'sell',qty)
        if not ask or not bid or p is None or ask[0][0]<bid[0][0]: raise ValueError('No valid executable book')
        spread=(ask[0][0]-bid[0][0])/((ask[0][0]+bid[0][0])/2)*100
        if spread>self.cfg['max_spread_pct']: raise ValueError('Spread exceeds configured limit')
        fee=self.cfg['fee_per_side']; exposure=p*qty+2*fee; balance=self.cfg['capital']+self.realized()
        remaining=self.cfg['capital']*self.cfg['daily_loss_pct']/100+min(0,self.daily_pnl())
        planned=p*qty*self.cfg['stop_pct']/100+2*fee
        max_exposure=min(balance,self.cfg['capital']*self.cfg['max_trade_pct']/100,remaining)
        if exposure>max_exposure: raise ValueError(f'Full premium at risk {exposure:.2f} exceeds allowed {max_exposure:.2f}')
        if planned>self.cfg['capital']*self.cfg['planned_trade_risk_pct']/100: raise ValueError(f'Planned stop risk {planned:.2f} exceeds planned trade budget {self.cfg["capital"]*self.cfg["planned_trade_risk_pct"]/100:.2f}')
        context={'quote_time':q.get('exchFeedTime') or q.get('exchangeFeedTime'),'bid':bid[0][0],'ask':ask[0][0],'bid_depth':bid,'ask_depth':ask,'spread_pct':spread,'premium_at_risk':exposure,'planned_stop_risk':planned,'maximum_exposure_allowed':max_exposure,'daily_budget_remaining':remaining,'cash_before':balance,'greeks':greek,'features':self.ind,'model':self.model,'news_status':self.news.get('status'),'news_risk':self.news.get('risk'),'policy':dict(self.cfg),'index':self.index.get('ltp') if self.index else None}
        self.pos={**c,'market':self.market,'entry_context':context,'entry':p,'qty':qty,'entry_fee':fee,'entry_time':stamp(),'stop':round(p*(1-self.cfg['stop_pct']/100),2),'target':round(p*(1+self.cfg['target_pct']/100),2),'source':'manual' if manual else 'auto','entry_reason':self.reason if not manual else 'Manual paper entry'}; self.pos['initial_stop']=self.pos['stop']; self.pos['active_stop']=self.pos['stop']; self.pos['protection_since']=stamp(); self.pos['peak_net']=None; self.pos['worst_net']=None; self.last_entry_bar=self.candles[-1][0] if self.candles else None; self.log('ENTRY',f"Paper BUY {c['symbol']} x{qty} @ {p:.2f}"); self.decision('BUY',self.pos['entry_reason'],c['symbol'],{'qty':qty,'fill':p,'source':self.pos['source'],**context})
    def close(self,reason):
        if not self.pos: self.pending=False; self.save(); return True
        p=self.mark()
        if p is None:
            if not self.pending: self.pending=True; self.pos['pending_reason']=reason; self.log('RISK','Exit requested; waiting for fresh executable bid depth'); self.decision('EXIT_PENDING',reason,self.pos['symbol'])
            return False
        self.track_excursion(p); x=self.pos; reason=x.get('pending_reason',reason) if reason=='Pending exit' else reason
        q=self.quotes.get(x['token'],{}); gross=round((p-x['entry'])*x['qty'],2); fee=self.cfg['fee_per_side']; pnl=round(gross-x['entry_fee']-fee,2)
        context={'quote_time':q.get('exchFeedTime') or q.get('exchangeFeedTime'),'bid_depth':depth(q,'buy'),'fill':p,'qty':x['qty'],'gross_pnl':gross,'exit_fee':fee,'net_pnl':pnl,'stop':x['stop'],'target':x['target'],'active_stop':x.get('active_stop'),'peak_net':x.get('peak_net'),'worst_net':x.get('worst_net'),'giveback':round(x['peak_net']-pnl,2) if x.get('peak_net') is not None else None}
        self.trades.insert(0,{**x,'exit':p,'exit_time':stamp(),'exit_reason':reason,'exit_context':context,'pnl':pnl}); self.pos=None; self.pending=False; self.last_exit_bar=self.candles[-1][0] if self.candles else None; self.log('EXIT',f"Paper SELL {x['symbol']} @ {p:.2f}; P&L {pnl:.2f}; {reason}"); self.decision('SELL',reason,x['symbol'],context); return True
    def control(self,action,data):
        with self.lock:
            if action=='market':
                m=data.get('market')
                if m not in MARKETS or not isinstance(self.broker,UpstoxBroker): raise ValueError('Unsupported market or provider')
                if self.pos or self.pending: raise ValueError('Resolve open position before changing active market')
                if self.research_busy: raise ValueError('Research validation running')
                if m!=self.market:
                    self.auto=False; self.requested_market=m; self.status='Switch pending'; self.log('CONTROL','Market switch requested: '+m+'; entries paused')
            elif action=='start':
                if self.requested_market or self.research_busy: raise ValueError('Wait for market switch or validation to finish')
                if self.halted: raise ValueError('Clear emergency halt first')
                self.auto=True; self.log('CONTROL','Automatic paper entries enabled')
            elif action=='pause': self.auto=False; self.log('CONTROL','New automatic entries paused; exits remain monitored')
            elif action=='kill': self.auto=False; self.halted=True; self.log('CONTROL','Emergency halt; exit requested'); self.close('Emergency halt')
            elif action=='resume':
                if self.pos or self.pending: raise ValueError('Resolve open position before clearing halt')
                self.halted=False; self.auto=False; self.log('CONTROL','Halt cleared; engine remains paused')
            elif action=='close': self.auto=False; self.close('Manual exit'); self.log('CONTROL','Manual exit requested; auto paused')
            elif action=='buy':
                token=str(data.get('token',''))
                try: self.buy(token,True)
                except ValueError as exc:
                    self.decision('MANUAL_REJECT',str(exc),token); raise
            elif action=='settings':
                if self.pos: raise ValueError('Close position before changing settings')
                limits={'capital':(1000,1e7),'max_trade_pct':(.1,100),'daily_loss_pct':(.1,100),'stop_pct':(1,95),'target_pct':(1,300),'fee_per_side':(0,1000),'max_spread_pct':(.1,20),'max_trades':(1,30),'require_news':(0,1),'require_model':(0,1),'require_greeks':(0,1),'trail_enabled':(0,1),'trail_activation_pct':(1,100),'trail_giveback_pct':(5,95),'break_even_pct':(1,100),'planned_trade_risk_pct':(.1,100),'reversal_exit':(0,1),'volatility_trail':(0,1),'volatility_multiplier':(1,10)}; new={}
                for k,(lo,hi) in limits.items():
                    v=num(data.get(k,self.cfg[k]));
                    if not lo<=v<=hi or (k in ('max_trades','require_news','require_model','require_greeks','trail_enabled','reversal_exit','volatility_trail') and int(v)!=v): raise ValueError('Invalid '+k)
                    new[k]=v
                if new['break_even_pct']>new['trail_activation_pct']: raise ValueError('Break-even activation cannot exceed trailing activation')
                if self.trades and new['capital']!=self.cfg['capital']: raise ValueError('Starting capital is locked after first trade')
                self.auto=False; self.cfg=new; self.log('CONTROL','Risk settings saved; auto paused')
            else: raise ValueError('Unknown control')
    def run(self):
        while True:
            failed=False
            try: self.tick()
            except Exception:
                failed=True
                with self.lock:
                    self.status='Feed unavailable'; self.reason=(getattr(self.broker,'last_error',None) or 'Data request failed')+'; no new entries'; self.signal='NO TRADE'; self.quotes={}; self.index=None
                    if time.monotonic()-self.last_error_log>60: self.log('FEED',self.reason); print('MARKET DATA | '+self.reason,flush=True); self.last_error_log=time.monotonic()
            with self.lock:
                position=bool(self.pos)
                try:
                    reason=self.reason
                    if self.status=='Live':
                        if self.halted: reason+=' | Emergency halt'
                        elif not self.auto: reason+=' | Auto entries paused'
                        elif self.pos: reason+=' | Position open'
                        elif self.signal!='NO TRADE' and self.candles and self.last_entry_bar==self.candles[-1][0]: reason+=' | Entry already taken this candle'
                        elif self.signal=='NO TRADE': reason+=' | No qualifying setup'
                    self.decision('EVALUATION',reason,dedupe=True)
                except (ValueError,TypeError,sqlite3.Error): pass
            time.sleep(poll_delay(now(),self.broker.configured(),position,failed))
    def tick(self):
        with self.lock:
            if self.requested_market and not self.pos and not self.pending:
                self.market=self.requested_market; self.requested_market=None; self.broker.underlying=MARKETS[self.market]; self.broker.history=[]; self.broker.history_date=None; self.contracts=[]; self.options=[]; self.quotes={}; self.index=None; self.candles=[]; self.ind=None; self.model={'status':'Waiting for history'}; self.last_master=None; self.last_candle=0; self.greeks={}; self.greeks_exp=None; self.last_greeks=0; self.greeks_status='Waiting'; self.last_entry_bar=None; self.last_exit_bar=None; self.signal='NO TRADE'; self.status='Connecting'; self.log('CONTROL','Active market: '+self.market)
        if not self.broker.configured():
            with self.lock: self.status='Not connected'; self.reason='Configure UPSTOX_ANALYTICS_TOKEN or Angel One market-data credentials, then restart.'; self.signal='NO TRADE'; self.index=None; self.quotes={}
            return
        t=now()
        if not session_open(t):
            with self.lock:
                self.status='Market closed'; self.reason='Outside regular market hours; no fills'; self.signal='NO TRADE'; self.index=None; self.quotes={}
                if self.pos and not self.pending: self.pending=True; self.log('RISK','Market closed with unresolved position; next fresh executable bid required')
            return
        # Independent position quote first; ancillary APIs cannot suppress exit monitoring.
        with self.lock: open_token=self.pos['token'] if self.pos else None
        if open_token:
            try: held=dict(self.broker.quotes({'NFO':[open_token]}))
            except Exception:
                with self.lock:
                    self.quotes.pop(open_token,None)
                    if self.pos and self.pos['token']==open_token and now().time()>=dt.time(15,15): self.close('Session exit; quote unavailable')
                raise
            with self.lock:
                if self.pos and self.pos['token']==open_token:
                    self.quotes.pop(open_token,None); self.quotes.update(held)
                    if self.monitor_position(): return
        if time.monotonic()-self.last_news>180 or not self.last_news:
            n=news()
            with self.lock: self.news=n; self.last_news=time.monotonic()
        if self.last_master!=t.date(): self.contracts=self.broker.instruments(); self.last_master=t.date()
        if time.monotonic()-self.last_candle>45 or not self.candles:
            rows=self.broker.candles(); f=features(rows); model=forecast(rows) if f else {'status':'Insufficient history'}
            with self.lock: self.candles=rows; self.ind=f; self.model=model; self.last_candle=time.monotonic()
        ix=self.broker.quotes({'NSE':[INDEX]}).get(INDEX,{})
        if not fresh(ix):
            with self.lock: self.status='Stale index feed'; self.index=None; self.quotes={}; self.reason='Exchange timestamp absent or stale'; self.signal='NO TRADE'
            return
        spot=num(ix['ltp']); exp=min(c['expiry'] for c in self.contracts); chosen=[]
        if self.greeks_exp!=exp or time.monotonic()-self.last_greeks>120:
            try: g=self.broker.greeks(exp); gs='Available' if g else 'Unavailable'
            except Exception: g={}; gs='Unavailable'
            with self.lock: self.greeks=g; self.greeks_status=gs; self.greeks_exp=exp; self.last_greeks=time.monotonic()
            # Greeks calls can delay the earlier index quote: refresh if necessary.
            if not fresh(ix): ix=self.broker.quotes({'NSE':[INDEX]}).get(INDEX,{})
            if not fresh(ix): raise RuntimeError('Stale index')
        for typ in ('CE','PE'):
            chosen+=sorted([c for c in self.contracts if c['expiry']==exp and c['type']==typ],key=lambda c:abs(c['strike']-spot))[:5]
        with self.lock: oldpos=self.pos.copy() if self.pos else None
        tokens=list({c['token'] for c in chosen}|({oldpos['token']} if oldpos else set())); quotes=self.broker.quotes({'NFO':tokens})
        with self.lock:
            was_live=self.status=='Live'; self.index=ix; self.quotes=quotes; self.options=chosen; self.status='Live' if fresh(ix) else 'Stale index feed';
            if self.status=='Live' and not was_live: print('MARKET DATA | fresh index feed accepted; fresh option quotes '+str(sum(fresh(q) for q in quotes.values())),flush=True)
            self.last_poll=stamp(); self.signal='NO TRADE'
            # Actual broker observations only; no synthetic prices are persisted.
            self.db.execute('INSERT OR REPLACE INTO observations VALUES (?,?)',(self.last_poll,json.dumps({'market':self.market,'index':ix,'options':chosen,'quotes':quotes,'greeks_status':self.greeks_status},allow_nan=False))); self.db.commit()
            if self.pos and (self.monitor_position() or self.reversal_check()): return
            f=self.ind; last=parse_time(self.candles[-1][0]) if self.candles else None
            if not f or not last or not 0<=(now()-(last+dt.timedelta(minutes=5))).total_seconds()<=420: self.reason='Waiting for recent completed candles'; return
            if f['trend']>0.15 and f['breakout_up']>0 and 50<f['rsi']<78: self.signal='CE'
            elif f['trend']<-.15 and f['breakout_down']>0 and 22<f['rsi']<50: self.signal='PE'
            self.reason=f"EMA trend {f['trend']:+.2f} ATR; RSI {f['rsi']:.1f}; breakout {max(f['breakout_up'],f['breakout_down']):+.2f} ATR. Rule-based, unvalidated."
            if self.auto and self.signal!='NO TRADE' and self.last_entry_bar!=self.candles[-1][0] and self.last_exit_bar!=self.candles[-1][0]:
                gate=self.gate()
                if self.cfg['require_model']:
                    m=self.model; p=m.get('p_up'); aligned=p is not None and (p>=60 if self.signal=='CE' else p<=40)
                    if not aligned or m.get('accuracy',0)<=m.get('baseline',100): self.reason+=' Experimental ML filter not aligned or held-out accuracy below baseline.'; return
                if gate: self.reason+=' '+gate; return
                # Rank by observed spread first, then distance to at-the-money.
                def rank(c):
                    q=quotes.get(c['token'],{}); a=depth(q,'sell'); b=depth(q,'buy'); return ((a[0][0]-b[0][0])/max(a[0][0],.01) if a and b and fresh(q) else float('inf'),abs(c['strike']-spot))
                rejected=[]
                for c in sorted(chosen,key=rank):
                    if c['type']!=self.signal: continue
                    try: self.buy(c['token']); break
                    except ValueError as e: self.decision('REJECT',str(e),c['symbol'],{'token':c['token'],'quote':quotes.get(c['token'],{})}); rejected.append(str(e)); continue
                if rejected and not self.pos: self.reason+=' | '+str(len(rejected))+' contracts rejected; inspect AUDIT.'
    def snapshot(self):
        with self.lock:
            pos=dict(self.pos) if self.pos else None; m=self.mark()
            if pos: pos.setdefault('market',self.market); pos['mark']=m; pos['quote_time']=self.quotes.get(pos['token'],{}).get('exchFeedTime'); pos['unrealized']=round((m-pos['entry'])*pos['qty']-pos['entry_fee']-self.cfg['fee_per_side'],2) if m is not None else None
            opts=[]
            for c in self.options:
                q=self.quotes.get(c['token'],{}); b=depth(q,'buy'); a=depth(q,'sell'); opts.append({**c,'bid':b[0][0] if b else None,'ask':a[0][0] if a else None,'oi':q.get('opnInterest'),'volume':q.get('tradeVolume'),'ltp':q.get('ltp'),'greeks':self.greeks.get((c['strike'],c['type'])) if self.greeks_exp==c['expiry'] and time.monotonic()-self.last_greeks<180 else None,'fresh':fresh(q) and self.status=='Live'})
            return {'market':self.market,'requested_market':self.requested_market,'research_busy':self.research_busy,'provider':getattr(self.broker,'name','Angel One'),'provider_checks':sorted(getattr(self.broker,'verified',set())),'last_position_check':self.last_position_check,'status':self.status,'market_session':'REGULAR SESSION' if session_open(now()) else 'STANDBY','poll_seconds':poll_delay(now(),self.broker.configured(),bool(self.pos)),'auto':self.auto,'halted':self.halted,'pending':self.pending,'cfg':self.cfg,'trades':self.trades[:300],'logs':self.logs[:100],'position':pos,'options':opts,'index':self.index.get('ltp') if self.index else None,'index_time':self.index.get('exchFeedTime') if self.index else None,'last_poll':self.last_poll,'candles':self.candles[-100:],'ind':self.ind,'model':self.model,'signal':self.signal,'reason':self.reason,'realized':round(self.realized(),2),'daily_realized':round(self.realized(now().date().isoformat()),2),'cash':round(self.cfg['capital']+self.realized()-(pos['entry']*pos['qty']+pos['entry_fee'] if pos else 0),2),'server_time':stamp(),'news':self.news,'greeks_status':self.greeks_status,'metrics':metrics(self.trades,self.cfg['capital']),'observations':self.db.execute('SELECT COUNT(*) FROM observations').fetchone()[0]}

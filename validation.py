"""One-shot read-only validation. Private aggregate results; no execution calls."""
import bisect, datetime as dt, json, math, sqlite3, time
from engine import features, parse_time, fresh, depth, fill_price, session_open
from research import index_backtest

def signal(f):
    if not f:return None
    if f['trend']>.15 and f['breakout_up']>0 and 50<f['rsi']<78:return 'CE'
    if f['trend']<-.15 and f['breakout_down']>0 and 22<f['rsi']<50:return 'PE'

def replay_depth(records,candles,cfg):
    # Chronological sampled quote replay. No future candles, no interpolation,
    # no fabricated fills. Current policy applied retrospectively, not historical settings.
    times=[parse_time(x[0])+dt.timedelta(minutes=5) for x in candles]
    balance=float(cfg['capital']); fee=float(cfg['fee_per_side']); pos=None
    pnl=[]; rejected=0; valid=0; gaps=0; skipped=0; last=None; day=None; daily=0; count=0; peak=balance; dd=0; days=set(); first=None; end=None
    for ts,body in records:
        t=parse_time(ts)
        if not t or not session_open(t):continue
        try:d=json.loads(body)
        except (ValueError,TypeError):continue
        if not isinstance(d,dict):continue
        if day!=t.date():day=t.date();daily=0;count=0
        first=first or ts;end=ts;days.add(day)
        qmap=d.get('quotes') or {};ix=d.get('index') or {}
        i=bisect.bisect_right(times,t)-1;bar=times[i] if i>=0 else None
        f=features(candles[max(0,i-79):i+1]) if i>=29 and (t-bar).total_seconds()<=420 else None
        if pos:
            q=qmap.get(pos['token'],{});m=fill_price(q,'buy',pos['qty']) if fresh(q,t) else None
            if m is None:gaps+=1;continue
            net=(m-pos['entry'])*pos['qty']-2*fee
            pos['peak']=max(pos['peak'],net)
            if cfg.get('trail_enabled') and pos['peak']>0:
                prem=pos['entry']*pos['qty']
                if pos['peak']>=prem*cfg['break_even_pct']/100:pos['floor']=max(pos['floor'],pos['entry']+2*fee/pos['qty'])
                if pos['peak']>=prem*cfg['trail_activation_pct']/100:pos['floor']=max(pos['floor'],pos['entry']+(pos['peak']*(1-cfg['trail_giveback_pct']/100)+2*fee)/pos['qty'])
            reverse=bool(cfg.get('reversal_exit') and f and bar-dt.timedelta(minutes=5)>=pos['time'] and ((pos['type']=='CE' and f['trend']<-.15 and f['rsi']<45 and f['breakout_down']>0) or (pos['type']=='PE' and f['trend']>.15 and f['rsi']>55 and f['breakout_up']>0)))
            if m<=pos['floor'] or m>=pos['target'] or daily+net<=-cfg['capital']*cfg['daily_loss_pct']/100 or t.time()>=dt.time(15,15) or day!=pos['time'].date() or reverse:
                net=round(net,2);pnl.append(net);daily+=net;balance+=net;peak=max(peak,balance);dd=max(dd,(peak-balance)/peak*100);pos=None;last=bar
            continue
        typ=signal(f)
        if not typ or not fresh(ix,t) or not dt.time(9,25)<=t.time()<dt.time(15) or last==bar or count>=cfg['max_trades']:continue
        if cfg.get('require_news') or cfg.get('require_model') or cfg.get('require_greeks') or cfg.get('volatility_trail'):skipped+=1;continue
        candidates=[]
        for c in d.get('options',[]):
            if c.get('type')!=typ:continue
            q=qmap.get(c.get('token'),{});a=depth(q,'sell');b=depth(q,'buy')
            if not a or not b or not fresh(q,t) or a[0][0]<b[0][0]:continue
            qty=c['lot'];p=fill_price(q,'sell',qty)
            if p is None:continue
            spread=(a[0][0]-b[0][0])/((a[0][0]+b[0][0])/2)*100
            if spread>cfg['max_spread_pct']:continue
            exposure=p*qty+2*fee;planned=p*qty*cfg['stop_pct']/100+2*fee
            if exposure>min(balance,cfg['capital']*cfg['max_trade_pct']/100,cfg['capital']*cfg['daily_loss_pct']/100+min(0,daily)) or planned>cfg['capital']*cfg['planned_trade_risk_pct']/100:rejected+=1;continue
            candidates.append(((a[0][0]-b[0][0])/a[0][0],abs(c['strike']-ix['ltp']),c,p))
        if not candidates:continue
        _,_,c,p=min(candidates,key=lambda x:x[:2]);valid+=1;count+=1;last=bar
        pos={'token':c['token'],'qty':c['lot'],'type':typ,'entry':p,'time':t,'peak':-math.inf,'floor':round(p*(1-cfg['stop_pct']/100),2),'target':round(p*(1+cfg['target_pct']/100),2)}
    return {'snapshots':len(records),'first':first,'last':end,'sessions':len(days),'entries':valid,'closed':len(pnl),'unresolved':bool(pos),'risk_rejections':rejected,'missing_position_marks':gaps,'unsupported_filter_observations':skipped,'net_closed_pnl':round(sum(pnl),2) if pnl else None,'win_rate':round(sum(x>0 for x in pnl)/len(pnl)*100,2) if pnl else None,'realized_drawdown_pct':round(dd,4) if pnl else None,'note':'Sampled depth replay using current policy; no news veto or historical model/Greek filter reproduction; fills hypothetical, no queue/latency guarantee. No ledger mutation.'}

def report(engine,public):
    # No raw broker observations, account credentials, prompts or generated text in logs.
    # Wait for existing engine candles without making extra broker requests.
    with sqlite3.connect(engine.path,timeout=5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS validation_runs(version TEXT PRIMARY KEY,body TEXT)')
        if db.execute('SELECT 1 FROM validation_runs WHERE version=?',('v52-check-1',)).fetchone():return
        db.execute('INSERT INTO validation_runs VALUES (?,?)',('v52-check-1','{}'))
    result={}
    try:
        for _ in range(18):
            with engine.lock:rows=list(engine.candles);cfg=dict(engine.cfg);busy=bool(engine.pos or engine.auto)
            if len(rows)>=65:break
            time.sleep(3)
        result['candle_count']=len(rows)
        if busy:result['backtest_status']='Skipped CPU work: position open or auto enabled'
        elif len(rows)<65:result['backtest_status']='Insufficient completed candles'
        else:
            # Predefined comparisons; index proxy, not options profit.
            result['index_proxy']=[]
            for strat in ('breakout','ema','mean_reversion'):
                for cost in (5,10):
                    x=index_backtest(rows,cost,3,strat);result['index_proxy'].append({k:x[k] for k in ('strategy','cost_bps','candles','start','end','count','win_rate','return_pct','max_drawdown')})
            with sqlite3.connect(engine.path,timeout=5) as db:
                records=db.execute('SELECT time,body FROM observations ORDER BY time DESC LIMIT 4000').fetchall()
            result['options_replay']=replay_depth(list(reversed(records)),rows,cfg)
        # Hosted inference is public-data-only, one free attempt, no trading authority.
        public_data=public.public_data()
        result['public_sources']={k:v['status'] for k,v in public_data['sources'].items()}
        result['headline_count']=len(public_data['headlines']);result['fx_count']=len(public_data['fx'])
        h=public.analyze();result['hosted']={k:h.get(k) for k in ('status','model','usage')}
    except Exception as e:result['error_type']=type(e).__name__
    with sqlite3.connect(engine.path,timeout=5) as db:
        db.execute('UPDATE validation_runs SET body=? WHERE version=?',(json.dumps(result,allow_nan=False),'v52-check-1'))
    print('VALIDATION | '+json.dumps(result,allow_nan=False),flush=True)

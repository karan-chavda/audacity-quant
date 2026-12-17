"""Private, single-user paper trading terminal. Cloud access requires explicit HTTPS mode."""
import os, secrets, hashlib, hmac, json, csv, io, threading, time, pathlib, ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
from dotenv import load_dotenv
load_dotenv()
from engine import Engine
from research import index_backtest, macro
from analytics import institutional, model_lab, replay
from hosted import PublicResearch
from validation import report
from suite import run_suite, suite_status
from world_study import run_world, read_result
RESEARCH_SLOT=threading.BoundedSemaphore(1)
ROOT=pathlib.Path(__file__).resolve().parent
PORT=int(os.getenv('PORT','8765')); PASSWORD=os.getenv('APP_PASSWORD',''); SECURE=os.getenv('SECURE_COOKIE','0')=='1'; HOSTS={f'127.0.0.1:{PORT}',f'localhost:{PORT}'}
CLOUD=os.getenv('AQ_CLOUD','0')=='1'
PUBLIC_HOST=os.getenv('APP_HOST') or os.getenv('RAILWAY_PUBLIC_DOMAIN')
if PUBLIC_HOST: HOSTS.add(PUBLIC_HOST)
if CLOUD and (not SECURE or not PUBLIC_HOST): raise SystemExit('Cloud mode requires SECURE_COOKIE=1 and APP_HOST or RAILWAY_PUBLIC_DOMAIN')
if CLOUD and not os.getenv('LEDGER_PATH'): raise SystemExit('Cloud mode requires persistent LEDGER_PATH')
BIND='0.0.0.0' if CLOUD else '127.0.0.1'
os.umask(0o077)
if len(PASSWORD)<14: raise SystemExit('Set APP_PASSWORD to a unique password of at least 14 characters in .env')
SALT=secrets.token_bytes(16); PWHASH=hashlib.scrypt(PASSWORD.encode(),salt=SALT,n=2**14,r=8,p=1); del PASSWORD; os.environ.pop('APP_PASSWORD',None)
E=Engine(os.getenv('LEDGER_PATH',str(ROOT/'ledger.sqlite3'))); SESS={}; LOCK=threading.Lock(); FAIL=[]
PUBLIC=PublicResearch(E.path)
class H(BaseHTTPRequestHandler):
    server_version='Audacity'; sys_version=''; protocol_version='HTTP/1.0'
    def setup(self):
        self.request.settimeout(15)
        super().setup()
    def log_message(self,*args): pass
    def send(self,status,body,typ='application/json',cookie=None,extra=None):
        if not isinstance(body,bytes): body=json.dumps(body,allow_nan=False).encode() if typ=='application/json' else body.encode()
        self.send_response(status); self.send_header('Content-Type',typ); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()'); self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if SECURE: self.send_header('Strict-Transport-Security','max-age=31536000')
        if cookie is not None: self.send_header('Set-Cookie',cookie)
        for k,v in (extra or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(body)
    def valid(self):
        return self.headers.get('Host') in HOSTS
    def auth(self):
        token=next((x.strip()[4:] for x in self.headers.get('Cookie','').split(';') if x.strip().startswith('aqs=')),''); key=hashlib.sha256(token.encode()).hexdigest()
        with LOCK:
            sess=SESS.get(key)
            if not sess or sess['expires']<time.monotonic(): SESS.pop(key,None); return None,None
            return key,sess
    def do_GET(self):
        if self.path=='/healthz': return self.send(200,{'status':'ok','mode':'paper-only'})
        if not self.valid(): return self.send(403,{'error':'Invalid host'})
        p=urlsplit(self.path).path
        files={'/':'index.html','/app.js':'app.js','/style.css':'style.css','/institutional.js':'institutional.js','/institutional.css':'institutional.css'}
        if p in files: return self.send(200,(ROOT/'static'/files[p]).read_bytes(),{'/':'text/html; charset=utf-8','/app.js':'text/javascript; charset=utf-8','/style.css':'text/css; charset=utf-8','/institutional.js':'text/javascript; charset=utf-8','/institutional.css':'text/css; charset=utf-8'}[p])
        key,s=self.auth()
        if not s: return self.send(401,{'error':'Sign in required'})
        if p=='/api/public/status':return self.send(200,PUBLIC.status())
        if p=='/api/public/data':return self.send(200,PUBLIC.public_data())
        if p=='/api/world-study':return self.send(200,read_result(E.path))
        if p=='/api/strategy-suite':return self.send(200,suite_status(E.path))
        if p=='/api/state': return self.send(200,{**E.snapshot(),'csrf':s['csrf']})
        if p=='/api/decisions':
            with E.lock: records=E.decision_rows(150)
            return self.send(200,{'records':records,'retention':'Latest approximately 10000 distinct and execution events'})
        if p=='/api/decisions/export':
            with E.lock: records=E.decision_rows(10000)
            return self.send(200,'\n'.join(json.dumps(x,allow_nan=False) for x in reversed(records)),'application/x-ndjson',extra={'Content-Disposition':'attachment; filename=decision-audit.jsonl'})
        if p=='/api/trades/detail':
            with E.lock: records=list(E.trades[:500]); position=dict(E.pos) if E.pos else None
            return self.send(200,{'trades':records,'position':position,'note':'Entry and exit snapshots are captured from this release onward.'})
        if p in ('/api/institutional','/api/model-lab','/api/replay'):
            if not RESEARCH_SLOT.acquire(blocking=False):return self.send(429,{'error':'Research task already running'})
            try:
                q=parse_qs(urlsplit(self.path).query)
                if p=='/api/institutional':return self.send(200,institutional(q.get('kind',['fii'])[0],q.get('expiry',[None])[0],q.get('date',[None])[0]))
                if p=='/api/model-lab':
                    with E.lock:
                        if E.auto or E.pos:return self.send(409,{'error':'Pause entries and close any open position before CPU-intensive research'})
                        candles=list(E.candles)
                    return self.send(200,model_lab(candles))
                token=q.get('token',[''])[0];qty=int(q.get('qty',['1'])[0]);fee=float(q.get('fee',['35'])[0])
                with E.lock:records=E.db.execute('SELECT time,body FROM observations ORDER BY time DESC LIMIT 2500').fetchall()
                return self.send(200,replay(reversed(records),token,qty,fee))
            except (ValueError,TypeError,OverflowError):return self.send(400,{'error':'Invalid research input'})
            finally:RESEARCH_SLOT.release()
        if p=='/api/research':
            q=parse_qs(urlsplit(self.path).query)
            try:
                cost=float(q.get('cost',['5'])[0]); hold=int(q.get('hold',['3'])[0]); strategy=q.get('strategy',['breakout'])[0]
                with E.lock: candles=list(E.candles)
                return self.send(200,index_backtest(candles,cost,hold,strategy))
            except (ValueError,TypeError,OverflowError): return self.send(400,{'error':'Invalid research parameters'})
        if p=='/api/macro':
            q=parse_qs(urlsplit(self.path).query)
            try: return self.send(200,macro(q.get('country',['IND'])[0],q.get('indicator',['growth'])[0]))
            except ValueError: return self.send(400,{'error':'Unsupported macro series'})
        if p=='/api/export':
            with E.lock: rows=list(E.trades)
            f=io.StringIO(); cols=['symbol','expiry','type','qty','entry','entry_time','exit','exit_time','pnl','source','entry_reason','exit_reason']; w=csv.DictWriter(f,fieldnames=cols,extrasaction='ignore'); w.writeheader(); w.writerows(rows); return self.send(200,f.getvalue(),'text/csv',extra={'Content-Disposition':'attachment; filename=paper-trades.csv'})
        if p=='/api/observations':
            with E.lock: rows=E.db.execute('SELECT time,body FROM observations ORDER BY time DESC LIMIT 20000').fetchall()
            data='\n'.join(json.dumps({'time':t,'data':json.loads(b)}) for t,b in reversed(rows)); return self.send(200,data,'application/x-ndjson',extra={'Content-Disposition':'attachment; filename=market-observations.jsonl'})
        return self.send(404,{'error':'Not found'})
    def do_POST(self):
        if not self.valid(): return self.send(403,{'error':'Invalid host'})
        p=urlsplit(self.path).path; origin=self.headers.get('Origin',''); scheme='https' if SECURE else 'http'
        if origin!=scheme+'://'+self.headers.get('Host',''): return self.send(403,{'error':'Invalid origin'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=8192 or self.headers.get('Content-Type','').split(';')[0]!='application/json': raise ValueError()
            d=json.loads(self.rfile.read(n)); assert isinstance(d,dict)
        except Exception: self.close_connection=True; return self.send(400,{'error':'Invalid request'})
        if p=='/api/login':
            with LOCK:
                FAIL[:]=[x for x in FAIL if time.monotonic()-x<300]
                if len(FAIL)>=8: return self.send(429,{'error':'Too many attempts; retry later'})
                FAIL.append(time.monotonic())
            pw=d.get('password',''); ok=isinstance(pw,str) and len(pw)<1024 and hmac.compare_digest(hashlib.scrypt(pw.encode(),salt=SALT,n=2**14,r=8,p=1),PWHASH)
            if not ok: return self.send(401,{'error':'Invalid password'})
            token=secrets.token_urlsafe(32); key=hashlib.sha256(token.encode()).hexdigest(); csrf=secrets.token_urlsafe(32)
            with LOCK:
                SESS.clear(); SESS[key]={'csrf':csrf,'expires':time.monotonic()+8*3600}; FAIL.clear()
            with E.lock: E.log('SECURITY','Owner login; previous sessions revoked')
            return self.send(200,{'ok':True},cookie='aqs='+token+'; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800'+('; Secure' if SECURE else ''))
        key,s=self.auth()
        if not s: return self.send(401,{'error':'Sign in required'})
        if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),s['csrf']): return self.send(403,{'error':'Invalid CSRF token'})
        if p=='/api/logout':
            with LOCK: SESS.pop(key,None)
            return self.send(200,{'ok':True},cookie='aqs=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0')
        if p=='/api/public/analyze':return self.send(200,PUBLIC.analyze())
        if p=='/api/world-study/run':
            with E.lock:
                if E.pos or E.auto or E.research_busy:return self.send(409,{'error':'Pause entries, resolve any open position and wait for other research'})
            if read_result(E.path).get('status')=='Complete':return self.send(200,{'status':'Results already stored'})
            threading.Thread(target=run_world,args=(E,),daemon=True).start();return self.send(202,{'status':'Research requested'})
        if p=='/api/control':
            try: E.control(d.get('action'),d); return self.send(200,{'ok':True})
            except (ValueError,TypeError) as e: return self.send(400,{'error':str(e)})
        return self.send(404,{'error':'Not found'})
if __name__=='__main__':
    threading.Thread(target=E.run,daemon=True).start(); threading.Thread(target=run_world,args=(E,),daemon=True).start(); print(f'AUDACITY QUANT | http://127.0.0.1:{PORT} | PAPER ONLY',flush=True); ThreadingHTTPServer((BIND,PORT),H).serve_forever()

"""Obtain a market data JWT locally; credentials never leave this computer except to Angel One."""
import getpass, os, pathlib, requests
from dotenv import load_dotenv,set_key
from engine import Broker,BASE
p=pathlib.Path(__file__).resolve().parent/'.env';load_dotenv(p); b=Broker()
if not b.key: raise SystemExit('Set ANGEL_API_KEY in .env first.')
client=input('Angel One client code: ').strip(); pin=getpass.getpass('Angel One PIN: '); otp=getpass.getpass('Current TOTP (not the TOTP seed): ')
h=b.headers();h.pop('Authorization',None)
try:
    r=b.s.post(BASE+'/rest/auth/angelbroking/user/v1/loginByPassword',json={'clientcode':client,'password':pin,'totp':otp},headers=h,timeout=15,allow_redirects=False); r.raise_for_status(); d=r.json(); token=d['data']['jwtToken'] if d.get('status') is True else None
    if not token: raise ValueError()
except Exception: raise SystemExit('Authentication failed. Check the SmartAPI application, credentials, IP headers and current TOTP; no secret printed.')
set_key(str(p),'ANGEL_JWT',token)
if os.name!='nt': p.chmod(0o600)
print('Session token saved in local .env. Restart app.py to load it. Never share this file.')

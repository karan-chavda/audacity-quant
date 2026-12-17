import unittest,tempfile,os
from unittest.mock import patch
from hosted import PublicResearch,parse_fx,safe_xml,parse_news,now,ROUTER
from email.utils import format_datetime
class HostedTests(unittest.TestCase):
    def test_fx_cross(self):
        x=b'<root><day time="2026-12-15"><r currency="USD" rate="1.2"/><r currency="INR" rate="108"/></day></root>'
        self.assertEqual(next(v for v in parse_fx(x) if v['pair']=='USD/INR')['rate'],90)
    def test_xml_reject(self):
        with self.assertRaises(ValueError):safe_xml(b'<!DOCTYPE root [<!ENTITY a "x">]><root/>')
    def test_news_timestamp(self):
        x=('<rss><channel><item><title>Policy statement</title><pubDate>'+format_datetime(now())+'</pubDate></item></channel></rss>').encode()
        self.assertEqual(parse_news(x,'RBI')[0]['title'],'Policy statement')
    def test_no_key_no_request(self):
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'OPENROUTER_API_KEY':''}):
            p=PublicResearch(d+'/a.sqlite3');self.assertFalse(p.status()['configured']);self.assertEqual(p.analyze()['status'],'Configure OPENROUTER_API_KEY first')
    def test_cap_persists(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'OPENROUTER_API_KEY':'test'}):
            p=PublicResearch(d+'/a.sqlite3')
            with sqlite3.connect(p.path) as db:
                db.executemany('INSERT INTO hosted_ai_calls(day,created) VALUES (?,?)',[(now().date().isoformat(),now().isoformat())]*8)
            self.assertEqual(PublicResearch(p.path).analyze()['status'],'Daily attempt cap reached; no paid fallback')
    def test_no_broker_payload_and_free_router(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'OPENROUTER_API_KEY':'test','UPSTOX_ANALYTICS_TOKEN':'DO_NOT_SEND'}):
            p=PublicResearch(d+'/a.sqlite3')
            fake={'headlines':[{'source':'RBI','title':'Test','published':now().isoformat()}],'fx':[],'fetched_at':now().isoformat(),'private':'DO_NOT_SEND'}
            with patch.object(p,'public_data',return_value=fake),patch('hosted.requests.Session') as sess:
                r=sess.return_value.__enter__.return_value.post.return_value;r.status_code=200;r.json.return_value={'model':'free-test','choices':[{'message':{'content':'Report'}}],'usage':{'cost':0}}
                out=p.analyze();body=sess.return_value.__enter__.return_value.post.call_args.kwargs['json']
                self.assertEqual(body['model'],ROUTER);self.assertEqual(body['provider']['max_price'],{'prompt':0,'completion':0});self.assertNotIn('DO_NOT_SEND',str(body));self.assertEqual(out['status'],'Hosted report received')

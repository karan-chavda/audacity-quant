"""Synthetic fixtures only: verify normalization and fail-closed fills, no real requests."""
import unittest
from engine import UpstoxBroker, fresh, fill_price, now
class AdapterTest(unittest.TestCase):
    def test_quote_mapping(self):
        q=UpstoxBroker.normalized_quote({'timestamp':now().isoformat(),'last_price':10,'instrument_token':'NSE_FO|123','oi':50,'volume':100,'depth':{'buy':[{'price':9,'quantity':50}],'sell':[{'price':10,'quantity':25},{'price':11,'quantity':25}]}})
        self.assertTrue(fresh(q))
        self.assertEqual(q['opnInterest'],50)
        self.assertEqual(fill_price(q,'sell',50),10.5)
        self.assertIsNone(fill_price(q,'sell',51))
    def test_missing_timestamp(self):
        self.assertIsNone(UpstoxBroker.normalized_quote({'last_price':10}))
    def test_stale_timestamp(self):
        q=UpstoxBroker.normalized_quote({'timestamp':'2024-01-01T09:30:00+05:30','last_price':10})
        self.assertFalse(fresh(q))
    def test_bad_price(self):
        self.assertIsNone(UpstoxBroker.normalized_quote({'timestamp':now().isoformat(),'last_price':0}))

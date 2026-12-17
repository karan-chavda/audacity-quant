import unittest,datetime as dt
from world_study import indicators,study,higher_direction,candidate
from engine import IST
class WorldStudyTest(unittest.TestCase):
    def test_empty(self):self.assertEqual(study([],'NIFTY')['status'],'Insufficient sessions')
    def test_no_higher_timeframe_lookahead(self):
        t=dt.datetime(2026,12,17,9,15,tzinfo=IST)
        rows=[[(t+dt.timedelta(minutes=5*i)).isoformat(),100+i,102+i,99+i,101+i,1] for i in range(40)]
        self.assertEqual(higher_direction(rows,34,12),0);self.assertEqual(higher_direction(rows,35,12),1)
    def test_indicators_prefix_invariant(self):
        t=dt.datetime(2026,12,17,9,15,tzinfo=IST)
        rows=[[(t+dt.timedelta(minutes=5*i)).isoformat(),100+i,102+i,99+i,101+i,1] for i in range(40)]
        self.assertEqual(indicators(rows[:30]),indicators(rows)[:30])

import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from playbook import aggregate, evaluate, scan, regular_open
from app import app, parse_bls, observation
from unittest.mock import patch

ET=ZoneInfo('America/New_York')
def ts(s): return int(datetime.fromisoformat(s).replace(tzinfo=ET).timestamp())
def bars():
    base=ts('2026-12-07T10:00:00')
    a=[]
    for i in range(30):
        c=100+(i%3)*.25
        a.append([base+i*300,c,c+.5,c-.5,c,100])
    # clean decline followed by hammer at prior support
    for i,c in enumerate([102,101.5,101,100.5,100,99.5],start=23):
        a[i]=[a[i][0],c+.25,c+.5,c-.5,c,100]
    a[-1]=[a[-1][0],99.75,100.0,98.0,100.0,150]
    return a
def minutes(b):
    return [[x[0]+60*j,x[1],x[2],x[3],x[4],x[5]/5] for x in b for j in range(5)]
class TestPlaybook(unittest.TestCase):
    def test_aggregate(self):
        a=bars()
        self.assertEqual(aggregate(minutes(a),a[-1][0]+300),a)
        self.assertEqual(len(aggregate(minutes(a)[:-1],a[-1][0]+300)),29)
    def test_hammer(self):
        p=[x for x in evaluate(bars()) if x['name']=='Hammer'][0]
        self.assertEqual(p['side'],'UP')
        self.assertFalse(p['confirmed'])
        self.assertIsNone(p['probability'])
        self.assertEqual(p['start'],bars()[-1][0])
        self.assertGreaterEqual(p['match'],55)
    def test_mirror(self):
        b=[[t,200-o,200-l,200-h,200-c,v] for t,o,h,l,c,v in bars()]
        self.assertIn('Shooting star',[x['name'] for x in evaluate(b)])
    def test_no_future_or_gap(self):
        a=bars()
        self.assertEqual(evaluate(a[-10:]),[])
        self.assertEqual(evaluate(a[:-3]+a[-2:]),[])
        rows=minutes(a)
        result=scan(rows,rows[-1][0]+60)
        self.assertEqual(result['bar_time'],rows[-1][0]+60)
        self.assertTrue(all(not p['alert_eligible'] for p in result['patterns']))
    def test_schedule(self):
        for s in ('2026-12-07T17:20:00','2026-12-11T18:30:00','2026-12-12T12:00:00','2026-12-13T17:59:00'):
            self.assertFalse(regular_open(ts(s)))
        self.assertTrue(regular_open(ts('2026-12-07T18:00:00')))
        self.assertTrue(regular_open(ts('2026-12-13T18:00:00')))
    def test_news(self):
        a=parse_bls('BEGIN:VEVENT\r\nDTSTART;TZID=America/New_York:20261208T083000\r\nSUMMARY:Employment Situation\r\nEND:VEVENT')
        self.assertEqual(a[0]['time'],ts('2026-12-08T08:30:00'))
    def test_alert_guards(self):
        p=dict(name='Hammer',match=89,side='UP',level=100,observation_eligible=True,volume_ratio=1.5)
        d=dict(market_open=True,age_seconds=30,news_detail=dict(blocked=False),patterns=[p])
        self.assertIsNotNone(observation(d))
        self.assertIsNone(observation(dict(d,age_seconds=120)))
        self.assertIsNone(observation(dict(d,news_detail=dict(blocked=True))))
        self.assertIsNone(observation(dict(d,market_open=False)))
    def test_routes(self):
        a=bars(); rows=minutes(a); now=rows[-1][0]+60
        with patch('app.get_rows',return_value=rows),patch('app.time.time',return_value=now),patch('app.news_watch',return_value={'blocked':True}):
            with app.test_client() as c:
                self.assertEqual(c.get('/').status_code,200)
                d=c.get('/api')
                self.assertEqual(d.status_code,200)
                self.assertEqual(d.json['version'],'playbook-v1')
                self.assertIn('patterns',d.json)
if __name__=='__main__':unittest.main()

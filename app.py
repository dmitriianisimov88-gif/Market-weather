import time, json, urllib.request, statistics
from flask import Flask,jsonify,Response
app=Flask(__name__)
@app.get('/api')
def api():
 try:
  req=urllib.request.Request('https://query1.finance.yahoo.com/v8/finance/chart/ES%3DF?interval=5m&range=1d',headers={'User-Agent':'Mozilla/5.0'})
  with urllib.request.urlopen(req,timeout=12) as r: d=json.load(r)['chart']['result'][0]
  q=d['indicators']['quote'][0]
  rows=[(t,c,h,l) for t,c,h,l in zip(d['timestamp'],q['close'],q['high'],q['low']) if None not in (c,h,l)]
  t,p,_,_=rows[-1]; a=rows[-20:]
  if len(a)<20: raise ValueError()
  closes=[x[1] for x in a]; atr=statistics.mean(x[2]-x[3] for x in a)
  delta=statistics.mean(closes[-5:])-statistics.mean(closes)
  score=round(min(79,40+abs(delta)/max(atr,.25)*15)); age=max(0,int((time.time()-t)/60))
  bias='LONG' if delta>0 else 'SHORT'
  support=min(x[3] for x in a); resistance=max(x[2] for x in a)
  tick=lambda x: round(x*4)/4
  entry=tick(p); direction=1 if bias=='LONG' else -1
  stop=tick(entry-direction*4); target=tick(entry+direction*8)
  valid=age<30 and score>=60 and ((resistance>=target) if direction==1 else (support<=target))
  return jsonify(setup=dict(entry=entry,stop=stop,target=target,risk=200,valid=valid),price=p,bias='LONG' if delta>0 else 'SHORT',score=score if age<30 else None,verdict='SELECTIVE' if score>=60 and age<30 else 'WAIT',support=min(x[3] for x in a),resistance=max(x[2] for x in a),volatility=round(atr,2),age=age)
 except Exception: return jsonify(error='Market data unavailable'),503
@app.get('/manifest.json')
def manifest():
 return jsonify(name='Market Weather',short_name='Market Weather',start_url='/',display='standalone',background_color='#101722',theme_color='#101722')
@app.get('/')
def home():
 return Response("""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="apple-mobile-web-app-capable" content="yes"><link rel="manifest" href="/manifest.json"><title>Market Weather</title><style>body{background:#101722;color:#edf2fa;font:17px system-ui;margin:24px;max-width:520px}h1{font-size:24px}section{background:#1b2636;border-radius:18px;padding:20px;margin:14px 0}strong{font-size:48px}small{color:#aab9cc}button{background:#334a66;color:white;border:0;padding:12px;border-radius:10px}</style></head><body><h1>Market Weather · ES</h1><section id="main">Loading…</section><section id="levels"></section><section id="setup"></section><button onclick="enableAlerts()">Enable notifications</button><button onclick="testAlerts()">Send test</button> <button onclick="disableAlerts()">Disable</button><p id="alertstatus"></p><small>Delayed Yahoo Finance data. Preliminary trend-only score; imbalance, news, liquidity and risk/reward are not measured. Not an entry signal. Background alerts use delayed data during US regular market hours.</small><p><button onclick="refresh()">Refresh</button></p><script>let regPromise='serviceWorker' in navigator?navigator.serviceWorker.register('/sw.js').then(()=>navigator.serviceWorker.ready):null;if(regPromise)regPromise.catch(()=>{});function status(s){document.getElementById('alertstatus').textContent=s}async function post(path,s){let r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(s)});let d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d}async function enableAlerts(){try{if(!regPromise||!('PushManager' in window)||!('Notification' in window))throw Error('On iPhone, add this app to Home Screen from Safari and open it there.');let perm=await Notification.requestPermission();if(perm!=='granted')throw Error('Notification permission not granted');let reg=await regPromise;let k=await (await fetch('/push/key')).json();if(!k.enabled)throw Error('Server push not configured');let b=k.publicKey.replace(/-/g,'+').replace(/_/g,'/');let key=Uint8Array.from(atob(b+'='.repeat((4-b.length%4)%4)),c=>c.charCodeAt(0));let s=await reg.pushManager.getSubscription();if(!s)s=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});await post('/push/subscribe',s);status('Notifications enabled. Use Send test to verify delivery.')}catch(e){status(e.message)}}async function testAlerts(){try{if(!regPromise)throw Error('Install the app first');let s=await (await regPromise).pushManager.getSubscription();if(!s)throw Error('Enable notifications first');await post('/push/subscribe',s);await post('/push/test',s);status('Test accepted by push provider. Check your notifications.')}catch(e){status(e.message)}}async function disableAlerts(){try{let s=await (await regPromise).pushManager.getSubscription();if(s){await post('/push/unsubscribe',s);await s.unsubscribe()}status('Notifications disabled')}catch(e){status(e.message)}}async function restore(){try{if(!regPromise)return;let s=await (await regPromise).pushManager.getSubscription();if(s){await post('/push/subscribe',s);status('Notifications enabled')}}catch(e){status(e.message)}}restore();async function refresh(){try{let r=await fetch('/api',{cache:'no-store'}),d=await r.json();if(d.error)throw Error(d.error);document.getElementById('main').innerHTML='<small>Preliminary score</small><br><strong>'+(d.score??'—')+'</strong> / 100<h2>'+d.verdict+'</h2>ES '+d.price.toFixed(2)+' · '+d.bias+' bias<br><small>Bar age: '+d.age+' min</small>';document.getElementById('levels').innerHTML='Support: '+d.support.toFixed(2)+'<br>Resistance: '+d.resistance.toFixed(2)+'<br>Mean 5-min range: '+d.volatility+' points';let x=d.setup;document.getElementById('setup').innerHTML='<h2>Potential trade scenario</h2>'+(x.valid?d.bias+' — confirmation required':'WAIT — no qualifying scenario')+'<br>Reference entry: '+x.entry.toFixed(2)+'<br>Invalidation: '+x.stop.toFixed(2)+'<br>Target: '+x.target.toFixed(2)+'<br>Illustrative risk: USD '+x.risk+' per ES before fees/slippage<br><small>Fixed 4-point risk / 8-point target. Not a live entry signal.</small>';}catch(e){document.getElementById('main').textContent='WAIT — data unavailable';document.getElementById('levels').textContent='';document.getElementById('setup').textContent='No setup — data unavailable'}}refresh();setInterval(refresh,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});</script></body></html>""",mimetype='text/html')

# Web Push: one background poller in the existing single Gunicorn worker.
import os, base64, threading, sqlite3, re
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
from flask import request
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization
from pywebpush import webpush, WebPushException
from py_vapid import Vapid
DB=os.environ.get('MW_PUSH_DB','/tmp/market-weather-push.sqlite')
def b64(b): return base64.urlsafe_b64encode(b).decode().rstrip('=')
private=os.environ.get('MW_VAPID_PRIVATE','')
public=''
if private:
 try:
  key=ec.derive_private_key(int.from_bytes(base64.urlsafe_b64decode(private+'='*((-len(private))%4)),'big'),ec.SECP256R1())
  public=b64(key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint))
 except Exception: app.logger.exception('Invalid push key')
def db():
 c=sqlite3.connect(DB,timeout=10)
 c.execute('CREATE TABLE IF NOT EXISTS subscriptions (endpoint TEXT PRIMARY KEY, payload TEXT, last REAL DEFAULT 0, bias TEXT DEFAULT "")')
 return c
def allowed(s):
 try:
  u=urlsplit(s['endpoint'])
  h=u.hostname or ''
  return u.scheme=='https' and not u.username and not u.password and u.port in (None,443) and (h=='web.push.apple.com' or h.endswith('.push.apple.com') or h=='fcm.googleapis.com' or h=='updates.push.services.mozilla.com') and all(re.fullmatch(r'[A-Za-z0-9_-]{16,200}',s['keys'][k]) for k in ('p256dh','auth'))
 except Exception: return False
def send_push(s,body):
 webpush(subscription_info=s,data=json.dumps({'title':'Market Weather','body':body}),vapid_private_key=private,vapid_claims={'sub':'https://market-weather-dznt.onrender.com'},ttl=120,timeout=10)
@app.get('/push/key')
def push_key():
 return jsonify(publicKey=public,enabled=bool(public),persistent=bool(os.environ.get('MW_PUSH_DB')))
@app.post('/push/subscribe')
def subscribe():
 if not public: return jsonify(error='Push is not configured'),503
 s=request.get_json(silent=True) or {}
 if not allowed(s): return jsonify(error='Invalid subscription'),400
 with db() as c:
  c.execute('INSERT INTO subscriptions(endpoint,payload) VALUES (?,?) ON CONFLICT(endpoint) DO UPDATE SET payload=excluded.payload',(s['endpoint'],json.dumps(s)))
 return jsonify(ok=True)
@app.post('/push/test')
def test_push():
 s=request.get_json(silent=True) or {}
 if not public or not allowed(s): return jsonify(error='Invalid subscription'),400
 with db() as c:
  row=c.execute('SELECT payload,last FROM subscriptions WHERE endpoint=?',(s['endpoint'],)).fetchone()
  if not row or json.loads(row[0])['keys']!=s['keys']: return jsonify(error='Subscribe first'),404
  if time.time()-row[1]<15: return jsonify(error='Please wait 15 seconds between tests'),429
  c.execute('UPDATE subscriptions SET last=? WHERE endpoint=?',(time.time(),s['endpoint']))
 try:
  send_push(s,'Test notification — background delivery is enabled.')
  return jsonify(ok=True)
 except Exception:
  app.logger.exception('Test push failed')
  return jsonify(error='Push provider rejected delivery'),502
@app.post('/push/unsubscribe')
def unsubscribe():
 s=request.get_json(silent=True) or {}
 if not allowed(s): return jsonify(error='Invalid subscription'),400
 with db() as c:
  row=c.execute('SELECT payload FROM subscriptions WHERE endpoint=?',(s['endpoint'],)).fetchone()
  if row and json.loads(row[0])['keys']==s['keys']: c.execute('DELETE FROM subscriptions WHERE endpoint=?',(s['endpoint'],))
 return jsonify(ok=True)
@app.get('/sw.js')
def service_worker():
 return Response("""self.addEventListener('push',e=>{let d=e.data?e.data.json():{};e.waitUntil(self.registration.showNotification(d.title||'Market Weather',{body:d.body||'Market update',tag:'market-weather'}))});self.addEventListener('notificationclick',e=>{e.notification.close();e.waitUntil(clients.openWindow('/'))});""",mimetype='application/javascript',headers={'Cache-Control':'no-cache'})
def monitor():
 app.logger.warning('Market Weather push monitor started')
 while True:
  try:
   now=datetime.now(ZoneInfo('America/New_York'))
   if public and now.weekday()<5 and 570<=now.hour*60+now.minute<960:
    with db() as c: rows=c.execute('SELECT endpoint,payload,last,bias FROM subscriptions').fetchall()
    if rows:
     with app.app_context():
      response=api()
      d=response.get_json() if not isinstance(response,tuple) else {}
     if d.get('setup',{}).get('valid') and d.get('score',0)>=60 and d.get('age',99)<30:
      x=d['setup']; bias=d['bias']
      body=f"{bias} scenario | Score {d['score']}/100 | Reference {x['entry']:.2f} | Stop {x['stop']:.2f} | Target {x['target']:.2f} | Delayed data; confirmation required."
      for endpoint,payload,last,previous in rows:
       if time.time()-last<300 or previous==bias: continue
       try:
        send_push(json.loads(payload),body)
        with db() as c: c.execute('UPDATE subscriptions SET last=?,bias=? WHERE endpoint=?',(time.time(),bias,endpoint))
       except WebPushException as e:
        if e.response is not None and e.response.status_code in (404,410):
         with db() as c: c.execute('DELETE FROM subscriptions WHERE endpoint=?',(endpoint,))
        else: app.logger.warning('Push delivery failed')
     elif d and not d.get('error'):
      with db() as c: c.execute("UPDATE subscriptions SET bias=''")
  except Exception: app.logger.exception('Push monitor error')
  time.sleep(60)
if public:
 threading.Thread(target=monitor,daemon=True,name='market-push').start()

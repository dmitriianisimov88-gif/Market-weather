import time, json, urllib.request, statistics
from flask import Flask,jsonify,Response
app=Flask(__name__)
# Analysis v2: completed one-minute candles, explicitly heuristic.
def clamp(x): return max(0,min(1,x))
def tick(x): return round(x*4)/4
def efficiency(closes):
 travel=sum(abs(b-a) for a,b in zip(closes,closes[1:]))
 return abs(closes[-1]-closes[0])/max(travel,.25)
def direction(closes,atr):
 change=closes[-1]-closes[0]
 return 1 if change>atr else -1 if change < -atr else 0
def analyze(rows,now):
 a=rows[-60:]
 if len(a)<60 or a[-1][0]-a[0][0]>65*60: raise ValueError('Insufficient continuous bars')
 t,p,_,_,_=a[-1]
 age=max(0,int((now-(t+60))/60))
 c=[x[1] for x in a]
 ranges=[x[2]-x[3] for x in a]
 atr=max(.25,statistics.mean(ranges[-15:]))
 baseline=max(.25,statistics.median(ranges[:-15]))
 ratio=atr/baseline
 dirs=[direction(c[-n:],atr) for n in (5,15,30,60)]
 sign=dirs[1] if dirs[1]==dirs[2] else 0
 bias='LONG' if sign==1 else 'SHORT' if sign==-1 else 'NEUTRAL'
 labels=['UP' if x==1 else 'DOWN' if x==-1 else 'FLAT' for x in dirs]
 eff=efficiency(c[-30:])
 alignment=sum(x==sign for x in dirs)/4 if sign else 0
 support=min(x[3] for x in a[-30:]); resistance=max(x[2] for x in a[-30:])
 shock=ratio>=2 or max(ranges[-3:])>=max(4*baseline,4)
 regime='VOLATILITY SHOCK' if shock else 'CLEAN TREND' if eff>=.45 and alignment>=.75 else 'CHOP' if eff<.25 else 'MIXED / RANGE'
 # Confirmed local pivots, excluding the current bar.
 lows=[a[i][3] for i in range(2,len(a)-2) if a[i][3]<=min(a[j][3] for j in (i-2,i-1,i+1,i+2))]
 highs=[a[i][2] for i in range(2,len(a)-2) if a[i][2]>=max(a[j][2] for j in (i-2,i-1,i+1,i+2))]
 entry=tick(p); stop=None; target=None; risk=None; rr=None
 if sign:
  pivots=[x for x in (lows if sign==1 else highs) if (entry-x)*sign>=max(.5,atr*.5)]
  if pivots:
   pivot=max(pivots) if sign==1 else min(pivots)
   stop=tick(pivot-sign*.25)
   risk=round(abs(entry-stop)*50,2)
   obstacles=[x for x in (highs if sign==1 else lows) if (x-entry)*sign>.25]
   if obstacles:
    barrier=min(obstacles) if sign==1 else max(obstacles)
    target=tick(barrier-sign*.25)
    rr=round((target-entry)*sign/max(abs(entry-stop),.25),2)
 # Session VWAP uses reported volume, not order book data.
 et=ZoneInfo('America/New_York')
 stamp=datetime.fromtimestamp(t,et)
 day=stamp.date()
 session=[x for x in rows if datetime.fromtimestamp(x[0],et).date()==day and 570<=datetime.fromtimestamp(x[0],et).hour*60+datetime.fromtimestamp(x[0],et).minute<960]
 volume=sum(x[4] for x in session)
 vwap=sum((x[1]+x[2]+x[3])/3*x[4] for x in session)/volume if volume else None
 previous=[x for x in rows if datetime.fromtimestamp(x[0],et).date()<day and 570<=datetime.fromtimestamp(x[0],et).hour*60+datetime.fromtimestamp(x[0],et).minute<960]
 prior_day=datetime.fromtimestamp(previous[-1][0],et).date() if previous else None
 prior=[x for x in previous if datetime.fromtimestamp(x[0],et).date()==prior_day] if prior_day else []
 # Don't label a partial session as the full prior day.
 prior_complete=len(prior)>=375
 opening=[x for x in session if 570<=datetime.fromtimestamp(x[0],et).hour*60+datetime.fromtimestamp(x[0],et).minute<585]
 overnight=[x for x in rows if datetime.fromtimestamp(x[0],et).date()==day and datetime.fromtimestamp(x[0],et).hour*60+datetime.fromtimestamp(x[0],et).minute<570]
 recentvol=statistics.mean(x[4] for x in a[-5:])
 basevol=statistics.mean(x[4] for x in a[:-5])
 participation=recentvol/basevol if basevol>0 else None
 ext=abs(p-statistics.mean(c[-15:]))/atr
 structure=clamp((eff-.15)/.55)
 volatility=clamp(1-abs(ratio-1)/1.5)
 room=clamp((rr or 0)/2)
 # No cross-market/news inputs: never award points for missing evidence.
 parts={'Trend':round(30*alignment),'Structure':round(25*structure),'Volatility':round(20*volatility),'Trade room':round(15*room),'Participation':round(10*clamp(participation or 0))}
 score=sum(parts.values())
 reasons=[]
 if age>2: reasons.append('Delayed feed — no live entry recommendation')
 if not sign: reasons.append('5–60 min directions need stronger alignment')
 if regime!='CLEAN TREND': reasons.append('Market is not a clean trend')
 if shock: reasons.append('Volatility shock')
 if ext>3: reasons.append('Price extended from short-term mean')
 if stop is None: reasons.append('No confirmed structural stop')
 elif risk>200: reasons.append('Structural stop exceeds USD 200 before costs')
 if rr is None or rr<2: reasons.append('Insufficient room for 2:1 reward/risk')
 if score<70: reasons.append('Heuristic score below 70')
 # Delayed observations may describe a historical scenario; never alert as live.
 historical_ok=not any(r for r in reasons if not r.startswith('Delayed feed')) and age<=20
 valid=historical_ok and age<=2
 if age>20: reasons.append('Feed too stale even for recent scenarios')
 return dict(price=p,age=age,bar_time=t+60,bias=bias,score=score if age<=20 else None,verdict='FAVORABLE CANDIDATE' if valid else 'DELAYED OBSERVATION' if historical_ok else 'WAIT',regime=regime,timeframes=dict(zip(['5m','15m','30m','60m'],labels)),components=parts,reasons=reasons,volatility=round(atr,2),volatility_ratio=round(ratio,2),efficiency=round(eff,2),support=support,resistance=resistance,vwap=round(vwap,2) if vwap is not None else None,prior_high=max(x[2] for x in prior) if prior_complete else None,prior_low=min(x[3] for x in prior) if prior_complete else None,opening_high=max(x[2] for x in opening) if len(opening)==15 else None,opening_low=min(x[3] for x in opening) if len(opening)==15 else None,setup=dict(entry=entry,stop=stop,target=target,risk=risk,rr=rr,valid=valid,historical=historical_ok),news='Not integrated — check economic calendar',source='Yahoo ES=F continuous proxy; exact contract unverified')
@app.get('/api')
def api():
 try:
  req=urllib.request.Request('https://query1.finance.yahoo.com/v8/finance/chart/ES%3DF?interval=1m&range=2d',headers={'User-Agent':'Mozilla/5.0'})
  with urllib.request.urlopen(req,timeout=12) as r: d=json.load(r)['chart']['result'][0]
  q=d['indicators']['quote'][0]
  now=time.time()
  rows=[(t,c,h,l,v or 0) for t,c,h,l,v in zip(d['timestamp'],q['close'],q['high'],q['low'],q.get('volume',[0]*len(d['timestamp']))) if None not in (c,h,l) and t+60<=now]
  return jsonify(analyze(rows,now))
 except Exception:
  app.logger.exception('Market analysis unavailable')
  return jsonify(error='Market data unavailable'),503
@app.get('/manifest.json')
def manifest():
 return jsonify(name='Market Weather',short_name='Market Weather',start_url='/',display='standalone',background_color='#101722',theme_color='#101722')
@app.get('/')
def home():
 return Response("""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="apple-mobile-web-app-capable" content="yes"><link rel="manifest" href="/manifest.json"><title>Market Weather</title><style>body{background:#101722;color:#edf2fa;font:17px system-ui;margin:24px;max-width:520px}h1{font-size:24px}section{background:#1b2636;border-radius:18px;padding:20px;margin:14px 0}strong{font-size:48px}small{color:#aab9cc}button{background:#334a66;color:white;border:0;padding:12px;border-radius:10px}</style></head><body><h1>Market Weather · ES</h1><section id="main">Loading…</section><section id="levels"></section><section id="setup"></section><button onclick="enableAlerts()">Enable notifications</button><button onclick="testAlerts()">Send test</button> <button onclick="disableAlerts()">Disable</button><p id="alertstatus"></p><small>Yahoo Finance data can be delayed. Score is an unvalidated heuristic, not a probability. News and order-book liquidity are unverified. Push alerts require fresh data and a qualifying scenario.</small><p><button onclick="refresh()">Refresh</button></p><script>let regPromise='serviceWorker' in navigator?navigator.serviceWorker.register('/sw.js').then(()=>navigator.serviceWorker.ready):null;if(regPromise)regPromise.catch(()=>{});function status(s){document.getElementById('alertstatus').textContent=s}async function post(path,s){let r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(s)});let d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d}async function enableAlerts(){try{if(!regPromise||!('PushManager' in window)||!('Notification' in window))throw Error('On iPhone, add this app to Home Screen from Safari and open it there.');let perm=await Notification.requestPermission();if(perm!=='granted')throw Error('Notification permission not granted');let reg=await regPromise;let k=await (await fetch('/push/key')).json();if(!k.enabled)throw Error('Server push not configured');let b=k.publicKey.replace(/-/g,'+').replace(/_/g,'/');let key=Uint8Array.from(atob(b+'='.repeat((4-b.length%4)%4)),c=>c.charCodeAt(0));let s=await reg.pushManager.getSubscription();if(!s)s=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});await post('/push/subscribe',s);status('Notifications enabled. Use Send test to verify delivery.')}catch(e){status(e.message)}}async function testAlerts(){try{if(!regPromise)throw Error('Install the app first');let s=await (await regPromise).pushManager.getSubscription();if(!s)throw Error('Enable notifications first');await post('/push/subscribe',s);await post('/push/test',s);status('Test accepted by push provider. Check your notifications.')}catch(e){status(e.message)}}async function disableAlerts(){try{let s=await (await regPromise).pushManager.getSubscription();if(s){await post('/push/unsubscribe',s);await s.unsubscribe()}status('Notifications disabled')}catch(e){status(e.message)}}async function restore(){try{if(!regPromise)return;let s=await (await regPromise).pushManager.getSubscription();if(s){await post('/push/subscribe',s);status('Notifications enabled')}}catch(e){status(e.message)}}restore();async function refresh(){try{let r=await fetch('/api',{cache:'no-store'}),d=await r.json();if(d.error)throw Error(d.error);let fmt=x=>x==null?'—':Number(x).toFixed(2);let esc=x=>String(x).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));document.getElementById('main').innerHTML='<small>Heuristic tradability score · not probability</small><br><strong>'+(d.score??'—')+'</strong> / 100<h2>'+d.verdict+'</h2>ES '+fmt(d.price)+' · '+d.bias+'<br>'+d.regime+'<br><small>Completed bar: '+d.age+' min old · '+esc(d.source)+'</small><p>'+Object.entries(d.timeframes).map(([k,v])=>k+': '+v).join(' · ')+'</p><small>'+Object.entries(d.components).map(([k,v])=>k+' '+v).join(' · ')+'</small>';document.getElementById('levels').innerHTML='<h2>Market structure</h2>Support: '+fmt(d.support)+'<br>Resistance: '+fmt(d.resistance)+'<br>RTH VWAP: '+fmt(d.vwap)+'<br>Previous RTH high / low: '+fmt(d.prior_high)+' / '+fmt(d.prior_low)+'<br>Opening 15m high / low: '+fmt(d.opening_high)+' / '+fmt(d.opening_low)+'<br>Mean 1-min range: '+fmt(d.volatility)+' points<br>Volatility vs baseline: '+fmt(d.volatility_ratio)+'x';let x=d.setup;document.getElementById('setup').innerHTML='<h2>Risk radar</h2>'+ (d.reasons.length?d.reasons.map(esc).join('<br>'):'No measured blockers; news still unverified')+'<br><small>News: '+esc(d.news)+'</small><h2>Potential scenario</h2>'+(x.valid?'Confirmation required':x.historical?'Historical observation only':'WAIT — no qualifying scenario')+'<br>Reference: '+fmt(x.entry)+'<br>Structural invalidation: '+fmt(x.stop)+'<br>Target before resistance/support: '+fmt(x.target)+'<br>Risk before fees: USD '+fmt(x.risk)+'<br>Reward/risk: '+fmt(x.rr)+'<br><small>Illustrative only. No execution recommendation based on delayed data.</small>';}catch(e){document.getElementById('main').textContent='WAIT — data unavailable';document.getElementById('levels').textContent='';document.getElementById('setup').textContent='No setup — data unavailable'}}refresh();setInterval(refresh,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});</script></body></html>""",mimetype='text/html')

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
     if d.get('setup',{}).get('valid') and d.get('score',0)>=70 and d.get('age',99)<=2:
      x=d['setup']; bias=d['bias']
      body=f"{bias} scenario | Score {d['score']}/100 | Reference {x['entry']:.2f} | Stop {x['stop']:.2f} | Target {x['target']:.2f} | Verify feed and news; confirmation required."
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

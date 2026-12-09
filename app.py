import time, json, urllib.request, math, re
from pathlib import Path
from io import BytesIO
from functools import lru_cache
from threading import Lock
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from PIL import Image
from flask import Flask, jsonify, Response
from playbook import scan, regular_open

app=Flask(__name__)
ET=ZoneInfo('America/New_York')
data_lock=Lock()
cached_rows=None
cached_at=0
news_lock=Lock()
news_cache=None
news_at=0
def get_rows(now):
    global cached_rows,cached_at
    with data_lock:
        if cached_rows is not None and now-cached_at<35: return cached_rows
        req=urllib.request.Request('https://query1.finance.yahoo.com/v8/finance/chart/ES%3DF?interval=1m&range=2d',headers={'User-Agent':'Mozilla/5.0'})
        with urllib.request.urlopen(req,timeout=10) as f: d=json.load(f)['chart']['result'][0]
        q=d['indicators']['quote'][0]; rows={}
        for t,o,h,l,c,v in zip(d['timestamp'],q['open'],q['high'],q['low'],q['close'],q.get('volume',[None]*len(d['timestamp']))):
            if t+60>now or any(x is None or not math.isfinite(x) for x in (o,h,l,c)):continue
            if l>min(o,c) or h<max(o,c) or h<l:continue
            v=v if v is not None and math.isfinite(v) and v>=0 else None
            rows[t]=[t,o,h,l,c,v]
        if not rows: raise ValueError('No completed candles')
        cached_rows=sorted(rows.values(),key=lambda b:b[0]);cached_at=now
        return cached_rows
def parse_bls(raw):
    raw=re.sub(r'\r?\n[ \t]','',raw)
    events=[]
    for event in raw.split('BEGIN:VEVENT')[1:]:
        event=event.split('END:VEVENT')[0]
        st=re.search(r'^DTSTART([^:]*):([^\r\n]+)',event,re.M)
        name=re.search(r'^SUMMARY(?:;[^:]*)?:([^\r\n]+)',event,re.M)
        if not st or not name:continue
        params,value=st.groups()
        try:
            if value.endswith('Z'): t=datetime.strptime(value,'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
            elif 'T' in value:
                zone=re.search(r'TZID=([^;:]+)',params)
                tz=ZoneInfo(zone.group(1)) if zone else ET
                t=datetime.strptime(value,'%Y%m%dT%H%M%S').replace(tzinfo=tz)
            else:continue
            events.append(dict(name=name.group(1).replace('\\,',','),time=int(t.timestamp())))
        except (ValueError,KeyError):continue
    return sorted(events,key=lambda x:x['time'])
def news_watch(now):
    global news_cache,news_at
    with news_lock:
        if news_cache is None or now-news_at>=1800:
            try:
                req=urllib.request.Request('https://www.bls.gov/schedule/news_release/bls.ics',headers={'User-Agent':'Mozilla/5.0'})
                with urllib.request.urlopen(req,timeout=5) as f: events=parse_bls(f.read(2_000_000).decode('utf-8'))
                if not events or max(x['time'] for x in events)<now:raise ValueError('No future releases in calendar')
                news_cache=events;news_at=now
            except Exception:
                app.logger.warning('BLS calendar unavailable')
                return dict(status='BLS calendar unavailable; breaking news and Fed coverage unknown',events=[],blocked=True)
        events=[x for x in news_cache if now-15*60<=x['time']<=now+24*3600]
        near=any(abs(x['time']-now)<=15*60 for x in events)
        return dict(status='Scheduled BLS release risk (within 15 min)' if near else 'No BLS release within 15 min; other news unknown',events=events[:8],blocked=near)
@app.get('/api')
def api():
    try:
        now=time.time()
        d=scan(get_rows(now),now)
        d['news_detail']=news_watch(now)
        return jsonify(d)
    except Exception:
        app.logger.exception('Playbook analysis unavailable')
        return jsonify(error='Market data unavailable'),503
@app.get('/manifest.json')
def manifest():
 return jsonify(name='Market Weather',short_name='Market Weather',id='/',start_url='/',scope='/',display='standalone',background_color='#09131e',theme_color='#09131e',icons=[{'src':'/brand-icon-v2-192.png','sizes':'192x192','type':'image/png','purpose':'any'},{'src':'/brand-icon-v2-512.png','sizes':'512x512','type':'image/png','purpose':'any'}])
@lru_cache(maxsize=3)
def brand_png(size):
 with Image.open(Path(app.root_path)/'static'/'market-icon.webp') as im:
  im=im.convert('RGB').resize((size,size),Image.Resampling.LANCZOS)
  out=BytesIO(); im.save(out,format='PNG',optimize=True); return out.getvalue()
@app.get('/brand-icon-v2-<int:size>.png')
def brand_icon(size):
 if size not in (180,192,512): return Response(status=404)
 return Response(brand_png(size),mimetype='image/png',headers={'Cache-Control':'public, max-age=86400'})
@app.get('/')
def home():
    return Response((Path(app.root_path)/'playbook.html').read_text(encoding='utf-8'),mimetype='text/html',headers={'Cache-Control':'no-store, max-age=0'})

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
from contextlib import contextmanager
push_db_lock=Lock()
@contextmanager
def db():
 # Serialize database access within this worker and close every connection.
 with push_db_lock:
  c=sqlite3.connect(DB,timeout=10)
  try:
   with c:
    c.execute('CREATE TABLE IF NOT EXISTS subscriptions (endpoint TEXT PRIMARY KEY, payload TEXT, last REAL DEFAULT 0, bias TEXT DEFAULT "", score_seen INTEGER, score_bar INTEGER)')
    # Existing installs may have the earlier schema.
    for name in ('score_seen','score_bar','test_mode'):
     if name not in {r[1] for r in c.execute('PRAGMA table_info(subscriptions)')}:
      try: c.execute('ALTER TABLE subscriptions ADD COLUMN '+name+' INTEGER')
      except sqlite3.OperationalError:
       if name not in {r[1] for r in c.execute('PRAGMA table_info(subscriptions)')}: raise
    yield c
  finally:
   c.close()
def allowed(s):
 try:
  u=urlsplit(s['endpoint'])
  h=u.hostname or ''
  return u.scheme=='https' and not u.username and not u.password and u.port in (None,443) and (h=='web.push.apple.com' or h.endswith('.push.apple.com') or h=='fcm.googleapis.com' or h=='updates.push.services.mozilla.com') and all(re.fullmatch(r'[A-Za-z0-9_-]{16,200}',s['keys'][k]) for k in ('p256dh','auth'))
 except Exception: return False
def send_push(s,body,tag='market-weather'):
 webpush(subscription_info=s,data=json.dumps({'title':'Market Weather','body':body,'tag':tag}),vapid_private_key=private,vapid_claims={'sub':'https://market-weather-dznt.onrender.com'},ttl=120,timeout=10)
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
@app.post('/push/test-mode')
def set_test_mode():
    data=request.get_json(silent=True) or {}
    s=data.get('subscription') or {}
    enabled=data.get('enabled')
    if not public or not allowed(s) or not isinstance(enabled,bool):
        return jsonify(error='Invalid test mode request'),400
    with db() as c:
        row=c.execute('SELECT payload FROM subscriptions WHERE endpoint=?',(s['endpoint'],)).fetchone()
        if not row or json.loads(row[0])['keys']!=s['keys']:
            return jsonify(error='Subscribe first'),404
        c.execute('UPDATE subscriptions SET test_mode=? WHERE endpoint=?',(int(enabled),s['endpoint']))
    return jsonify(ok=True,enabled=enabled)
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
 return Response("""self.addEventListener('push',e=>{let d=e.data?e.data.json():{};e.waitUntil(self.registration.showNotification(d.title||'Market Weather',{body:d.body||'Market update',tag:d.tag||'market-weather',icon:'/brand-icon-v2-192.png'}))});self.addEventListener('notificationclick',e=>{e.notification.close();e.waitUntil(clients.openWindow('/'))});""",mimetype='application/javascript',headers={'Cache-Control':'no-cache'})
def observation(d):
    # Confirmed-trigger alerts remain informational and require fresh timestamps,
    # available volume and no scheduled BLS release risk.
    if not d.get('market_open') or d.get('age_seconds',9999)>90 or d.get('news_detail',{}).get('blocked',True):return None
    for p in d.get('patterns',[]):
        t=p.get('trigger') or {}
        if p.get('observation_eligible') and t.get('confirmation_new') and p.get('volume_ratio') is not None and p['volume_ratio']>=1:
            ident=f"{p['name']}:{t['price']}:{t['confirmed_at']}"
            body=f"TRIGGER CONFIRMED | {p['name']} {p['match']}% | {t['direction']} | {t['condition']}"
            return ident,body
    return None
def score_transition(score,available,armed,peak):
    # Hysteresis: one strong alert until the score reaches 50 or disappears.
    if not available:return armed,peak,None
    if score is None:
        return False,None,'lost' if armed else None
    if armed:
        if score<=50:return False,None,'weak'
        return True,max(peak or score,score),None
    if score>70:return True,score,'strong'
    return False,None,None
def notification_session(now):
    d=datetime.fromtimestamp(now,ET)
    return d.date().isoformat() if d.weekday()<5 and 570<=d.hour*60+d.minute<960 else None
def test_observations(d,now,session,rows):
    # Opt-in observations only. Never relax the normal live freshness gate.
    bar=d.get('bar_time')
    score_bar=d.get('score_bar_time')
    age=d.get('age_seconds',9999)
    if not d.get('market_open') or bar is None or not 0<=age<=1800 or notification_session(bar-1)!=session:
        return
    available=bool(d.get('score_available') and score_bar is not None and 0<=bar-score_bar<=300)
    score=d.get('best_score') if available else None
    name=d.get('best_pattern')
    confirmations=[]
    for p in d.get('patterns',[]):
        t=p.get('trigger') or {}
        ct=t.get('observed_confirmed_at')
        if t.get('confirmed') and ct is not None and 0<=bar-ct<=90:
            ident=f"{p['name']}:{p['side']}:{t['price']}:{ct}"
            confirmations.append((ident,p,t,ct))
    for endpoint,payload,test_mode in rows:
        if not test_mode: continue
        with db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS playbook_test_state (endpoint TEXT PRIMARY KEY, session TEXT, last_score INTEGER, score_bar INTEGER, confirmation TEXT)')
            prior=c.execute('SELECT session,last_score,score_bar,confirmation FROM playbook_test_state WHERE endpoint=?',(endpoint,)).fetchone()
        old,last_bar,last_confirmation=(prior[1],prior[2],prior[3]) if prior and prior[0]==session else (None,None,None)
        seen=set((last_confirmation or '').split('|'))-{''}
        messages=[]
        if available and (last_bar is None or score_bar>last_bar):
            for threshold in (70,90):
                if score is not None and score>=threshold and (old is None or old<threshold):
                    messages.append(f"{name} {score}% match crossed {threshold}%")
            old,last_bar=score,score_bar
        for ident,p,t,ct in confirmations:
            if ident not in seen:
                when=datetime.fromtimestamp(ct,ET).strftime('%I:%M %p ET')
                messages.append(f"Confirmation observed: {p['name']} {p['match']}% {t['direction']} at {when}")
                seen.add(ident)
        try:
            if messages:
                stamp=datetime.fromtimestamp(bar,ET).strftime('%I:%M %p ET')
                freshness='DELAYED' if age>90 else 'TIMESTAMP RECENT; LIVE FEED UNVERIFIED'
                send_push(json.loads(payload),f"TEST ONLY — {freshness} | "+' | '.join(messages)+f" | Bar {stamp}, {age//60}m old | NOT A TRADE",tag='mw-test-'+str(bar))
            with db() as c:
                c.execute('INSERT INTO playbook_test_state VALUES(?,?,?,?,?) ON CONFLICT(endpoint) DO UPDATE SET session=excluded.session,last_score=excluded.last_score,score_bar=excluded.score_bar,confirmation=excluded.confirmation',(endpoint,session,old,last_bar,'|'.join(sorted(seen))))
        except WebPushException as e:
            app.logger.warning('Test observation push rejected: %s',e.response.status_code if e.response is not None else None)
            if e.response is not None and e.response.status_code in (404,410):
                with db() as c:
                    c.execute('DELETE FROM subscriptions WHERE endpoint=?',(endpoint,))
                    c.execute('DELETE FROM playbook_test_state WHERE endpoint=?',(endpoint,))
        except Exception: app.logger.exception('Test observation error')
def monitor():
    app.logger.warning('Pattern playbook trigger and similarity monitor started')
    while True:
        try:
            now=time.time()
            session=notification_session(now)
            if public and session and regular_open(now):
                with db() as c:
                    c.execute('CREATE TABLE IF NOT EXISTS playbook_alert_state_v2 (endpoint TEXT PRIMARY KEY, session TEXT, armed INTEGER, peak INTEGER, score_bar INTEGER, confirmation TEXT)')
                    rows=c.execute('SELECT endpoint,payload,test_mode FROM subscriptions').fetchall()
                app.logger.warning('Push check: subscriptions=%d session=%s',len(rows),session)
                if not rows:
                    app.logger.warning('Push suppressed: no registered subscriptions')
                if rows:
                    with app.app_context():
                        response=api()
                        d=response.get_json() if not isinstance(response,tuple) else {}
                    test_observations(d,now,session,rows)
                    rows=[(endpoint,payload) for endpoint,payload,test_mode in rows if not test_mode]
                    if not d.get('market_open') or d.get('age_seconds',9999)>90:
                        app.logger.warning('Push suppressed: market_open=%s age_seconds=%s (max 90)',d.get('market_open'),d.get('age_seconds'))
                        time.sleep(60)
                        continue
                    bar=d.get('score_bar_time')
                    available=bool(d.get('score_available') and bar is not None and 0<=now-bar<=390)
                    score=d.get('best_score'); pattern=d.get('best_pattern')
                    event=observation(d)
                    app.logger.warning('Push inputs: score=%s pattern=%s score_available=%s score_bar=%s age_seconds=%s news_blocked=%s confirmation_eligible=%s',score,pattern,available,bar,d.get('age_seconds'),d.get('news_detail',{}).get('blocked',True),bool(event))
                    if not event:
                        app.logger.warning('Breakout alert suppressed: news_blocked=%s candidates=%s',d.get('news_detail',{}).get('blocked',True),[(p.get('name'),p.get('observation_eligible'),(p.get('trigger') or {}).get('confirmation_new'),p.get('volume_ratio')) for p in d.get('patterns',[])])
                    for endpoint,payload in rows:
                        with db() as c:
                            prior=c.execute('SELECT session,armed,peak,score_bar,confirmation FROM playbook_alert_state_v2 WHERE endpoint=?',(endpoint,)).fetchone()
                        armed,peak,last_bar,last_confirmation=(bool(prior[1]),prior[2],prior[3],prior[4]) if prior and prior[0]==session else (False,None,None,None)
                        messages=[]
                        kind=None
                        new_score_bar=available and (last_bar is None or bar>last_bar)
                        if new_score_bar:
                            old_peak=peak
                            armed,peak,kind=score_transition(score,True,armed,peak)
                            last_bar=bar
                            if kind=='strong':
                                p=next((p for p in d.get('patterns',[]) if p['name']==pattern and p['match']==score),{})
                                t=p.get('trigger') or {}
                                body=f"STRONG PATTERN | {pattern} {score}% similarity"
                                if t:body+=f" | {t['direction']} | {t['condition']}"
                                messages.append(body)
                            elif kind=='weak':messages.append(f"PATTERN WEAKENING | Best similarity {score}% (previous peak {old_peak}%) | Reassess; not an exit order")
                            elif kind=='lost':messages.append(f"PATTERN LOST | Previous peak {old_peak}% | No scored formation now; reassess")
                        if event and event[0]!=last_confirmation:
                            last_confirmation=event[0]
                            messages.append(event[1])
                        try:
                            if not messages:
                                reason='score unavailable or stale' if not available else ('score bar already processed' if not new_score_bar else 'no threshold transition')
                                app.logger.warning('Push no alert: score=%s armed=%s peak=%s reason=%s confirmation_seen=%s',score,armed,peak,reason,bool(event and event[0]==last_confirmation))
                            if messages:
                                app.logger.warning('Push attempt: events=%s count=%d score=%s',kind,len(messages),score)
                                stamp=datetime.fromtimestamp(d['bar_time'],ET).strftime('%I:%M %p ET')
                                send_push(json.loads(payload),' | '.join(messages)+f" | Bar {stamp} | Yahoo timing unverified; verify NT8.",tag='mw-playbook-'+str(d['bar_time']))
                                app.logger.warning('Push accepted by provider: events=%s count=%d',kind,len(messages))
                            with db() as c:
                                c.execute('INSERT INTO playbook_alert_state_v2 VALUES(?,?,?,?,?,?) ON CONFLICT(endpoint) DO UPDATE SET session=excluded.session,armed=excluded.armed,peak=excluded.peak,score_bar=excluded.score_bar,confirmation=excluded.confirmation',(endpoint,session,int(armed),peak,last_bar,last_confirmation))
                        except WebPushException as e:
                            app.logger.warning('Push rejected: provider_status=%s',e.response.status_code if e.response is not None else None)
                            if e.response is not None and e.response.status_code in (404,410):
                                with db() as c:
                                    c.execute('DELETE FROM subscriptions WHERE endpoint=?',(endpoint,))
                                    c.execute('DELETE FROM playbook_alert_state_v2 WHERE endpoint=?',(endpoint,))
                            else:app.logger.warning('Pattern push delivery failed')
                        except Exception:app.logger.exception('Pattern notification error')
        except Exception:app.logger.exception('Pattern monitor error')
        time.sleep(60)
if public:
    threading.Thread(target=monitor,daemon=True,name='pattern-push').start()

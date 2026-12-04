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
  return jsonify(price=p,bias='LONG' if delta>0 else 'SHORT',score=score if age<30 else None,verdict='SELECTIVE' if score>=60 and age<30 else 'WAIT',support=min(x[3] for x in a),resistance=max(x[2] for x in a),volatility=round(atr,2),age=age)
 except Exception: return jsonify(error='Market data unavailable'),503
@app.get('/manifest.json')
def manifest():
 return jsonify(name='Market Weather',short_name='Market Weather',start_url='/',display='standalone',background_color='#101722',theme_color='#101722')
@app.get('/')
def home():
 return Response("""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="apple-mobile-web-app-capable" content="yes"><link rel="manifest" href="/manifest.json"><title>Market Weather</title><style>body{background:#101722;color:#edf2fa;font:17px system-ui;margin:24px;max-width:520px}h1{font-size:24px}section{background:#1b2636;border-radius:18px;padding:20px;margin:14px 0}strong{font-size:48px}small{color:#aab9cc}button{background:#334a66;color:white;border:0;padding:12px;border-radius:10px}</style></head><body><h1>Market Weather · ES</h1><section id="main">Loading…</section><section id="levels"></section><small>Delayed Yahoo Finance data. Preliminary trend-only score; imbalance, news, liquidity and risk/reward are not measured. Not an entry signal. Background push is not enabled.</small><p><button onclick="refresh()">Refresh</button></p><script>async function refresh(){try{let r=await fetch('/api',{cache:'no-store'}),d=await r.json();if(d.error)throw Error(d.error);document.getElementById('main').innerHTML='<small>Preliminary score</small><br><strong>'+(d.score??'—')+'</strong> / 100<h2>'+d.verdict+'</h2>ES '+d.price.toFixed(2)+' · '+d.bias+' bias<br><small>Bar age: '+d.age+' min</small>';document.getElementById('levels').innerHTML='Support: '+d.support.toFixed(2)+'<br>Resistance: '+d.resistance.toFixed(2)+'<br>Mean 5-min range: '+d.volatility+' points'}catch(e){document.getElementById('main').textContent='WAIT — data unavailable';document.getElementById('levels').textContent=''}}refresh();setInterval(refresh,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});</script></body></html>""",mimetype='text/html')

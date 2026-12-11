import os,time,math,hmac,re,sqlite3,json
from contextlib import contextmanager
from flask import Blueprint,request,jsonify,current_app
nt8=Blueprint("nt8",__name__)
DB=os.environ.get("MW_NT8_DB","/tmp/market-weather-nt8.sqlite")
@contextmanager
def buffer_db():
    db=sqlite3.connect(DB,timeout=5)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS feed (id INTEGER PRIMARY KEY CHECK(id=1), symbol TEXT NOT NULL, received REAL NOT NULL, bars TEXT NOT NULL)")
            yield db
    finally:
        db.close()
def enabled():
    return os.getenv("MW_NT8_LIVE","")=="1"
def authorized():
    key=os.getenv("MW_NT8_KEY","")
    return bool(key) and hmac.compare_digest(request.headers.get("Authorization","").encode(),("Bearer "+key).encode())
@nt8.post("/api/nt8/ingest")
def ingest():
    if not authorized(): return jsonify(error="Unauthorized"),401
    if not enabled(): return jsonify(error="Live feed disabled"),503
    if request.content_length is None or request.content_length>262144: return jsonify(error="Invalid size"),413
    d=request.get_json(silent=True)
    if not isinstance(d,dict): return jsonify(error="Invalid body"),400
    s=d.get("instrument")
    if isinstance(s,str):
        m=re.fullmatch(r"ES (JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})",s)
        if m:
            month="JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split().index(m.group(1))+1
            s=f"ES {month:02d}-{m.group(2)}"
    batch=d.get("bars")
    if not isinstance(s,str) or not re.fullmatch(r"ES \d{2}-\d{2}",s) or not isinstance(batch,list) or not 1<=len(batch)<=1000: return jsonify(error="Invalid batch"),400
    now=time.time()
    clean={}
    for b in batch:
        if not isinstance(b,list) or len(b)!=6 or any(type(x) not in (int,float) or abs(x)>1e12 or not math.isfinite(x) for x in b): return jsonify(error="Invalid candle"),400
        t,o,h,l,c,v=b
        if t%60 or t+60>now+2 or t<now-7*86400 or l<=0 or l>min(o,c) or h<max(o,c) or v<0: return jsonify(error="Invalid values"),400
        clean[int(t)]=b
    last_bar=max(clean)+60
    age=now-last_bar
    if age>90:
        current_app.logger.warning("NT8 rejected stale upload: instrument=%s last_bar=%s server_time=%s age_seconds=%.1f",s,last_bar,int(now),age)
        return jsonify(error="Stale candle timestamps; check NT8 and Windows time zones",last_bar=last_bar,server_time=int(now),age_seconds=round(age,1)),409
    with buffer_db() as db:
        db.execute("BEGIN IMMEDIATE")
        prior=db.execute("SELECT symbol,received,bars FROM feed WHERE id=1").fetchone()
        rows={int(b[0]):b for b in json.loads(prior[2])} if prior and prior[0]==s else {}
        previous_last=max(rows,default=0)
        rows.update(clean)
        # Require a complete two-hour window ending at the latest completed 5m boundary.
        # Store fresh prices even when requesting history so chart freshness stays honest.
        boundary=(last_bar//300)*300
        missing=sum(t not in rows for t in range(boundary-7200,boundary,60))
        # Retry on a newly detected gap, cold start, or each new 5m boundary.
        # Accept a full batch even if the upstream history is incomplete; never fabricate bars.
        request_history=(len(batch)<=3 and missing>0 and
                         (not previous_last or min(clean)>previous_last+60 or
                          last_bar%300==0 or len(rows)<120))
        data=[rows[t] for t in sorted(rows)[-1000:]]
        db.execute("INSERT INTO feed(id,symbol,received,bars) VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET symbol=excluded.symbol,received=excluded.received,bars=excluded.bars",(s,now,json.dumps(data,separators=(",",":"))))
    if request_history:
        current_app.logger.warning("NT8 requesting history: missing=%d of 120 completed minutes",missing)
        return jsonify(error="History gap; resend warmup batch",missing_minutes=missing),409
    if len(batch)>3:
        current_app.logger.warning("NT8 history batch: bars=%d missing=%d of 120 completed minutes",len(clean),missing)
    return jsonify(ok=True)
def live_snapshot(now):
    with buffer_db() as db:
        prior=db.execute("SELECT symbol,received,bars FROM feed WHERE id=1").fetchone()
    if not prior: raise ValueError("NT8 feed empty; waiting for history")
    symbol,received,payload=prior
    rows=json.loads(payload)
    if not rows: raise ValueError("NT8 feed empty")
    receive_age=now-received
    candle_age=now-rows[-1][0]-60
    if receive_age>90 or candle_age>90 or candle_age<0:
        raise ValueError(f"NT8 feed offline or stale: receive_age={receive_age:.1f}s candle_age={candle_age:.1f}s")
    return symbol,rows
def live_rows(now):
    return live_snapshot(now)[1]
@nt8.get("/api/nt8/status")
def status():
    if not authorized(): return jsonify(error="Unauthorized"),401
    try:
        symbol,data=live_snapshot(time.time())
        return jsonify(online=enabled(),instrument=symbol,bars=len(data),last_bar=data[-1][0]+60)
    except ValueError: return jsonify(online=False,enabled=enabled())

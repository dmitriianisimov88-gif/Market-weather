import os,time,math,hmac,re
from threading import Lock
from flask import Blueprint,request,jsonify,current_app
nt8=Blueprint("nt8",__name__)
lock=Lock()
rows={}
symbol=None
received=0
def enabled():
    return os.getenv("MW_NT8_LIVE","")=="1"
def authorized():
    key=os.getenv("MW_NT8_KEY","")
    return bool(key) and hmac.compare_digest(request.headers.get("Authorization","").encode(),("Bearer "+key).encode())
@nt8.post("/api/nt8/ingest")
def ingest():
    global symbol,received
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
    with lock:
        if symbol!=s: rows.clear();symbol=s
        if len(rows)<120 and len(clean)<=3:
            current_app.logger.warning("NT8 requesting history after restart: cached=%d",len(rows))
            return jsonify(error="History required; resend warmup batch"),409
        rows.update(clean)
        for t in sorted(rows)[:-1000]: del rows[t]
        received=now
        current_app.logger.info("NT8 accepted: instrument=%s bars=%d last_bar=%s age_seconds=%.1f",s,len(rows),last_bar,age)
    return jsonify(ok=True)
def live_rows(now):
    with lock:
        if not rows: raise ValueError("NT8 feed empty; waiting for history")
        receive_age=now-received
        candle_age=now-max(rows)-60
        if receive_age>90 or candle_age>90 or candle_age<0:
            raise ValueError(f"NT8 feed offline or stale: receive_age={receive_age:.1f}s candle_age={candle_age:.1f}s")
        return sorted(rows.values())
@nt8.get("/api/nt8/status")
def status():
    if not authorized(): return jsonify(error="Unauthorized"),401
    try: data=live_rows(time.time()); return jsonify(online=enabled(),instrument=symbol,bars=len(data),last_bar=data[-1][0]+60)
    except ValueError: return jsonify(online=False,enabled=enabled())

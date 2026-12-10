"""Local-only NT8 bridge. Run python nt8_local.py beside playbook.py."""
import math
import time
from threading import Lock
from flask import Flask, request, jsonify
from playbook import scan

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024
lock = Lock()
rows = {}
last_received = 0
instrument = None

@app.post("/bars")
def bars():
    global last_received, instrument
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or not isinstance(d.get("instrument"), str) or not d["instrument"].startswith("ES "):
        return jsonify(error="Expected ES instrument"), 400
    batch = d.get("bars")
    now = time.time()
    if not isinstance(batch, list) or not 1 <= len(batch) <= 1000:
        return jsonify(error="Invalid batch"), 400
    clean = {}
    for b in batch:
        if not isinstance(b, list) or len(b) != 6 or any(type(x) not in (int,float) or not math.isfinite(x) for x in b):
            return jsonify(error="Invalid candle"), 400
        t,o,h,l,c,v = b
        if t % 60 or t+60 > now+2 or t < now-7*86400 or l<=0 or l>min(o,c) or h<max(o,c) or v<0:
            return jsonify(error="Invalid candle values"), 400
        clean[int(t)] = b
    with lock:
        if instrument != d["instrument"]:
            rows.clear()
            instrument = d["instrument"]
        rows.update(clean)
        for t in sorted(rows)[:-1000]:
            del rows[t]
        last_received = now
    return jsonify(ok=True)

@app.get("/api")
def api():
    now = time.time()
    with lock:
        snapshot = sorted(rows.values())
        received = last_received
        symbol = instrument
    if not snapshot or now-received>90 or now-snapshot[-1][0]-60>90:
        return jsonify(error="DATA OFFLINE OR STALE", score_available=False), 503
    result = scan(snapshot, now)
    result.update(feed="NT8 local completed candles", instrument=symbol)
    return jsonify(result)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, threaded=True)

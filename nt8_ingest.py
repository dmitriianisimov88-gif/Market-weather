"""Synthetic-only receiver; never feeds production signals."""
import os
import time
import math
import hmac
import re
from threading import Lock
from flask import Blueprint, request, jsonify

nt8 = Blueprint("nt8", __name__)
_lock = Lock()
_latest = None

def authorized():
    key = os.environ.get("MW_NT8_KEY", "")
    supplied = request.headers.get("Authorization", "")
    return bool(key) and hmac.compare_digest(supplied.encode(), ("Bearer " + key).encode())

@nt8.post("/api/nt8/ingest")
def ingest():
    global _latest
    if not authorized():
        return jsonify(error="Unauthorized"), 401
    if request.content_length is None or request.content_length > 65536:
        return jsonify(error="Invalid body size"), 413
    d = request.get_json(silent=True)
    if not isinstance(d, dict) or d.get("synthetic") is not True:
        return jsonify(error="Synthetic test data only"), 400
    instrument = d.get("instrument")
    if not isinstance(instrument, str) or not re.fullmatch(r"ES \d{2}-\d{2}", instrument):
        return jsonify(error="Invalid instrument"), 400
    stamp, price = d.get("timestamp"), d.get("price")
    now = time.time()
    def number(x):
        return type(x) in (int, float) and abs(x) < 1e12 and math.isfinite(x)
    if not number(stamp) or not number(price) or price <= 0 or not now-30 <= stamp <= now+5:
        return jsonify(error="Invalid or stale quote"), 400
    with _lock:
        if _latest and stamp <= _latest["timestamp"]:
            return jsonify(error="Out of order"), 409
        _latest = dict(instrument=instrument, timestamp=stamp, price=price, received_at=now, synthetic=True)
    return jsonify(ok=True, synthetic=True, received_at=now)

@nt8.get("/api/nt8/status")
def status():
    if not authorized():
        return jsonify(error="Unauthorized"), 401
    with _lock:
        latest = dict(_latest) if _latest else None
    age = time.time()-latest["timestamp"] if latest else None
    return jsonify(online=age is not None and -5 <= age <= 15, age_seconds=age, latest=latest, synthetic=True)

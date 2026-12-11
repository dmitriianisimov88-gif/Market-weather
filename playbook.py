"""ES textbook pattern scanner. Rules are our intraday adaptation, not published win rates.
All bars are [open timestamp, open, high, low, close, volume or None].
"""
from statistics import mean, median
from math import isfinite
from datetime import datetime
from zoneinfo import ZoneInfo

CANDLE='https://chartschool.stockcharts.com/table-of-contents/chart-analysis/candlestick-charts/introduction-to-candlesticks'
CHART='https://chartschool.stockcharts.com/table-of-contents/chart-analysis/chart-patterns'
FLAG=CHART+'/flag-pennant'
ET=ZoneInfo('America/New_York')
def clip(x): return max(0., min(1., x))
def near(a,b,tol): return clip(1-abs(a-b)/max(tol,.25))
def regular_open(now):
    d=datetime.fromtimestamp(now,ET); m=d.hour*60+d.minute; w=d.weekday()
    return (w==6 and m>=1080) or (w<4 and (m<1020 or m>=1080)) or (w==4 and m<1020)
def continuous(b,step):
    return all(y[0]-x[0]==step for x,y in zip(b,b[1:]))
def aggregate(rows,now):
    groups={}
    for b in rows:
        if b[0]+60<=now: groups.setdefault(b[0]//300*300,[]).append(b)
    out=[]
    for t,g in sorted(groups.items()):
        if len(g)!=5 or [x[0] for x in g]!=list(range(t,t+300,60)): continue
        out.append([t,g[0][1],max(x[2] for x in g),min(x[3] for x in g),g[-1][4],sum(x[5] for x in g) if all(x[5] is not None for x in g) else None])
    return out
def oriented(b,s):
    return [b[0],s*b[1],b[2] if s==1 else -b[3],b[3] if s==1 else -b[2],s*b[4],b[5]]
def template(name,side):
    # Original schematic, not a reproduction of a published figure.
    if 'engulfing' in name.lower(): points=[6,5,4,3,5.2,6.4]
    elif name in ('Hammer','Shooting star'): points=[7,6,5,3.5,5.1,6]
    elif 'double' in name.lower(): points=[7,5,2,5,2.1,4,5.7,6.5]
    elif 'flag' in name.lower(): points=[1,3,6,5.8,5.2,5.3,4.7,6.3,7]
    elif 'triangle' in name.lower(): points=[2,6,3,6,4,6,5,6.6,7.4]
    elif 'Failed' in name: points=[6,4,3,4,2.2,3.8,5,6]
    else: points=[2,5,3,5,4,5,6.2,6.6]
    if side==-1: points=[10-x for x in points]
    return points
def sample_candles(name,side):
    if 'engulfing' in name.lower(): a=[[7,7.2,5.8,6],[6,6.2,4.8,5],[4.8,6.5,4.6,6.3]]
    elif name in ('Hammer','Shooting star'): a=[[7,7.2,5.8,6],[6,6.1,4.8,5],[5,5.35,3.1,5.25]]
    else: return None
    return a if side==1 else [[10-o,10-l,10-h,10-c] for o,h,l,c in a]
def evaluate(bars,min_match=55):
    if len(bars)<24 or not continuous(bars[-24:],300): return []
    raw=bars[-30:]
    for i in range(len(raw)-1,0,-1):
        if raw[i][0]-raw[i-1][0]!=300:
            raw=raw[i:];break
    a=max(.25,median(x[2]-x[3] for x in raw[-20:-1])); out=[]
    def add(name,s,features,start,level,confirmed,source,scenario,invalidation=None):
        if any(w<=0 for _,w,_ in features): return
        match=round(100*sum(w*clip(v) for _,w,v in features)/sum(w for _,w,v in features))
        if match<min_match:return
        formation=[oriented(x,s) for x in raw[start:]]
        invalidation=min(x[3] for x in formation) if invalidation is None else invalidation
        out.append(dict(name=name,side='UP' if s==1 else 'DOWN',match=match,invalidation=round(s*(invalidation-.25),2),
            confirmed=bool(confirmed),start=raw[start][0],end=raw[-1][0]+300,
            level=round(s*level,2),features=[dict(label=k,match=round(100*clip(v)),weight=w) for k,w,v in features],
            source=source,scenario=scenario,template=template(name,s),example_candles=sample_candles(name,s),
            probability=None))
    for s in (1,-1):
        b=[oriented(x,s) for x in raw]; t=b[-1]; p=b[-2]
        o,h,l,c=t[1:5]; po,ph,pl,pc=p[1:5]
        spread=max(.25,h-l); body=abs(c-o); lower=min(o,c)-l; upper=h-max(o,c)
        fall=clip((b[-7][4]-pc)/(2*a)); support=min(x[3] for x in b[-20:-2])
        proximity=near(l,support,2*a)
        if pc<po and c>o and o<=pc+.25 and c>=po-.25:
            add('Bullish engulfing' if s==1 else 'Bearish engulfing',s,
                [('Body coverage',45,clip(body/max(.25,po-pc))),('Prior directional move',30,fall),('Near key level',25,proximity)],
                -2,h,False,CANDLE,'Reversal from the recent decline' if s==1 else 'Reversal from the recent advance')
        if body<=spread*.4 and lower>=2*max(body,.125) and upper<=spread*.2:
            add('Hammer' if s==1 else 'Shooting star',s,
                [('Long rejection wick',35,clip(lower/spread/.65)),('Small opposite wick',20,clip(1-upper/spread/.25)),('Prior directional move',25,fall),('Near key level',20,proximity)],
                -1,h,False,CANDLE,'Rejection of support' if s==1 else 'Rejection of resistance')
        # Pivot pairs: both extrema known by the current completed bar.
        piv=[i for i in range(max(2,len(b)-23),len(b)-2) if b[i][3]<=min(b[j][3] for j in (i-2,i-1,i+1,i+2)) and b[i][3]<b[i-1][3]]
        for j in reversed(piv):
            pairs=[i for i in piv if 3<=j-i<=14]
            if not pairs or len(b)-1-j>7: continue
            i=min(pairs,key=lambda k:abs(b[k][3]-b[j][3]))
            left,right=b[i][3],b[j][3]; neck=max(x[2] for x in b[i+1:j])
            depth=neck-max(left,right)
            if abs(left-right)>a or depth<.75*a or min(x[3] for x in b[j+1:])<min(left,right)-.5*a:continue
            context=clip((b[max(0,i-4)][4]-left)/(2*a))
            add('Double bottom' if s==1 else 'Double top',s,
                [('Matching extrema',35,near(left,right,1.5*a)),('Intervening swing',30,clip(depth/(2*a))),('Prior directional move',20,context),('Neckline recovery',15,clip((c-max(left,right))/max(depth,.25)))],
                i,neck,c>=neck+.25,CHART+'/double-bottom-reversal' if s==1 else CHART+'/double-top-reversal','Neckline break after two level tests',min(left,right))
            break
        # Flag: impulse followed by compact countertrend consolidation.
        pole=b[-13:-6]; flag=b[-6:-1]; move=pole[-1][4]-pole[0][4]
        fh=max(x[2] for x in flag); fl=min(x[3] for x in flag); retr=pole[-1][4]-fl
        if move>=2.5*a and 0<=retr<=.65*move and fh-fl<=.75*move and flag[-1][4]<=flag[0][4]+.25*a and c>=fl:
            add('Bull flag' if s==1 else 'Bear flag',s,
                [('Impulse',35,clip(move/(4*a))),('Compact pullback',30,clip(1-(fh-fl)/move)),('Countertrend consolidation',20,clip((flag[0][4]-flag[-1][4])/a+.4)),('Breakout proximity',15,near(c,fh,2*a))],
                -13,fh,c>=fh+.25,FLAG,'Continuation through flag boundary')
        # Triangle: flat ceiling and ascending swing lows (mirrored for bearish).
        seg=b[-13:-1]; first=seg[:4]; middle=seg[4:8]; last=seg[8:]
        highs=[max(x[2] for x in g) for g in (first,middle,last)]
        lows=[min(x[3] for x in g) for g in (first,middle,last)]
        cap=max(highs); flat=max(highs)-min(highs); rise=lows[-1]-lows[0]
        if flat<=.75*a and rise>=.75*a and lows[0]<lows[1]<lows[2] and c>=lows[-1]:
            add('Ascending triangle' if s==1 else 'Descending triangle',s,
                [('Flat boundary',35,clip(1-flat/a)),('Progressive swing lows/highs',35,clip(rise/(2*a))),('Compression',20,clip(rise/max(cap-lows[0],.25))),('Boundary proximity',10,near(c,cap,2*a))],
                -13,cap,c>=cap+.25,CHART+('/ascending-triangle' if s==1 else '/descending-triangle'),'Continuation through compressed boundary')
        # Horizontal level from prior bars, with at least two separated tests.
        prior=b[-23:-2]; ceiling=max(x[2] for x in prior); floor=min(x[3] for x in prior)
        tests=[i for i,x in enumerate(prior) if ceiling-x[2]<=.5*a]
        if tests and tests[-1]-tests[0]>=3 and c>ceiling+.25 and pc<=ceiling+.25:
            add('Resistance breakout' if s==1 else 'Support breakdown',s,
                [('Repeated level tests',35,clip(len(tests)/3)),('Directional body',35,clip((c-o)/a)),('Close beyond boundary',30,clip((c-ceiling)/a))],
                -23,ceiling,True,CHART,'Acceptance beyond the prior boundary')
        tests=[i for i,x in enumerate(prior) if x[3]-floor<=.5*a]
        sweep=min(l,pl)
        if tests and tests[-1]-tests[0]>=3 and sweep<floor-.25 and c>floor+.25 and c>o:
            add('Failed breakdown' if s==1 else 'Failed breakout',s,
                [('Established boundary',30,clip(len(tests)/3)),('Recovery inside range',35,clip((c-floor)/a)),('Rejection from extreme',35,clip((c-sweep)/(1.5*a)))],
                -23,floor,True,CHART,'Failed level break followed by rejection')
    return sorted(out,key=lambda x:(x['match'],x['confirmed']),reverse=True)
def recognition_time(b,pattern):
    # Earliest observed completed 5m bar in this continuous matching run.
    # Match name, direction and level; do not confuse formation start with recognition.
    key=(pattern['name'],pattern['side'],pattern['level'])
    minimum=55 if pattern['match']>=55 else 0
    recognized=b[-1][0]+300
    for i in range(len(b)-2,22,-1):
        if b[i+1][0]-b[i][0]!=300: break
        matches=evaluate(b[max(0,i-29):i+1],min_match=minimum)
        if not any((q['name'],q['side'],q['level'])==key for q in matches): break
        recognized=b[i][0]+300
    return recognized

def observed_close_confirmation(latest,formation_end,threshold,invalidation,side):
    # The last completed candle itself establishes a close beyond the threshold.
    # Missing intervening candles prevent timing a crossing, not observing this close.
    return (latest[0]+60>=formation_end and (latest[4]-threshold)*side>=0
            and (latest[4]-invalidation)*side>0)

def displayed_confirmation_time(rows,pattern,recognized):
    # Display only; preserve the scanner's existing confirmation and alert rules.
    t=pattern['trigger']
    if not t['confirmed']: return None
    if t['confirmed_at'] is not None: return t['confirmed_at']
    side=1 if pattern['side']=='UP' else -1
    for i in range(len(rows)-1,0,-1):
        prev,cur=rows[i-1],rows[i]
        if cur[0]+60<recognized or cur[0]-prev[0]!=60: break
        if (cur[4]-t['price'])*side<0: break
        if (prev[4]-t['price'])*side<0: return cur[0]+60
    # Exact crossing unknown: report the timestamp of the observed qualifying close.
    return rows[-1][0]+60 if rows[-1][0]+60>=recognized else None

def current_levels(bars,price,prior_support,prior_resistance):
    # Display-only: confirmed five-minute swing lows/highs from available history.
    # Previously broken range boundaries can become opposite-side references.
    lows=[]; highs=[]
    for i in range(2,len(bars)-2):
        window=bars[i-2:i+3]
        if not continuous(window,300): continue
        low,high=bars[i][3],bars[i][2]
        if low<=min(x[3] for x in window) and low<bars[i-1][3]: lows.append(low)
        if high>=max(x[2] for x in window) and high>bars[i-1][2]: highs.append(high)
    supports=[x for x in lows+[prior_support,prior_resistance] if x<price]
    resistances=[x for x in highs+[prior_support,prior_resistance] if x>price]
    return max(supports,default=None),min(resistances,default=None)

def scan(rows,now):
    b=aggregate(rows,now); latest=rows[-1]; age=max(0,int(now-latest[0]-60))
    result=dict(version='playbook-v2',price=latest[4],bar_time=latest[0]+60,age_seconds=age,
        market_open=regular_open(now),feed='Yahoo ES=F; delay not guaranteed',news='Not connected — check economic calendar',
        bars=b[-48:],one_minute=rows[-30:],patterns=[],probability_status='Uncalibrated; match is not a win probability')
    expected_end=((latest[0]+60)//300)*300
    present={int(x[0]) for x in rows}
    missing=sum(t not in present for t in range(expected_end-7200,expected_end,60))
    result['missing_minutes']=missing
    result['score_available']=False
    if missing or not b or len(b)<24 or not continuous(b[-24:],300) or b[-1][0]+300!=expected_end:
        result['status']=f'Insufficient continuous history: {missing} missing 1-minute candles in the last 24 completed five-minute intervals. Awaiting historical backfill.';return result
    scored=evaluate(b,min_match=0)
    result['best_score']=scored[0]['match'] if scored else None
    result['best_pattern']=scored[0]['name'] if scored else None
    result['score_available']=True
    result['score_bar_time']=b[-1][0]+300
    patterns=[p for p in scored if p['match']>=55]; last=b[-1]; recent=[x for x in rows if x[0]>=last[0]+300]
    baseline=[x[5] for x in b[-21:-1] if x[5] is not None and x[5]>0]
    rv=round(last[5]/median(baseline),2) if last[5] is not None and len(baseline)>=10 else None
    previous=evaluate(b[:-1],min_match=0)
    for p in patterns:
        s=1 if p['side']=='UP' else -1; level=p['level']
        threshold=round(level+s*.25,2)
        on_side=(latest[4]-threshold)*s>=0
        invalidated=(latest[4]-p['invalidation'])*s<=0
        tail=[rows[rows.index(recent[0])-1]]+recent if recent and rows.index(recent[0])>0 else []
        contiguous=bool(tail and continuous(tail,60))
        fresh=bool(recent and contiguous and on_side)
        crossing=None
        if contiguous:
            for prev,cur in zip(tail,tail[1:]):
                if (prev[4]-threshold)*s<0 and (cur[4]-threshold)*s>=0: crossing=cur[0]+60
        # Only a new five-minute confirmation or a recent one-minute crossing can send an alert.
        prior_confirmed=any(q['name']==p['name'] and q['side']==p['side'] and q['level']==level and q['confirmed'] for q in previous)
        if p['confirmed'] and not prior_confirmed and on_side:
            crossing=max(crossing or 0,last[0]+300)
        alert_active=bool(on_side and not invalidated and (p['confirmed'] or fresh))
        observed=observed_close_confirmation(latest,last[0]+300,threshold,p['invalidation'],s)
        active=bool(alert_active or observed)
        p['one_minute_confirmation']=bool(observed and recent)
        direction='above' if s==1 else 'below'
        opposite='below' if s==1 else 'above'
        p['trigger']=dict(price=threshold,level=level,condition=f'Completed 1m or 5m close at or {direction} {threshold:.2f}',invalidation_price=p['invalidation'],invalidation_condition=f'Completed close at or {opposite} {p["invalidation"]:.2f}',distance=round(max(0,(threshold-latest[4])*s),2),confirmed=active,invalidated=invalidated,confirmed_at=crossing if active else None,confirmation_new=bool(alert_active and crossing and 0<=now-crossing<=90),direction='LONG' if s==1 else 'SHORT')
        p['trigger']['status']='INVALIDATED' if invalidated else 'CONFIRMED — VERIFY LIVE' if active else ('WAIT FOR RECONFIRMATION' if p['confirmed'] else ('WAIT FOR BREAKOUT' if s==1 else 'WAIT FOR BREAKDOWN'))
        p['volume_ratio']=rv
        p['volume_note']='Unavailable' if rv is None else 'Above recent median' if rv>=1.25 else 'Not elevated'
        p['state']='Invalidated' if invalidated else 'Confirmed on 5m; trigger held' if active and p['confirmed'] else ('1m confirmation; trigger held' if fresh else 'Qualifying completed close observed; exact crossing may be unknown') if active else 'Trigger no longer held — wait for reconfirmation' if p['confirmed'] else 'Developing — wait for confirmation'
        p['alert_eligible']=bool(p['match']>=80 and (p['confirmed'] or fresh) and age<=90 and result['market_open'] and rv is not None and rv>=1.0 and False) # news unavailable: fail closed for actionable alerts
        p['observation_eligible']=bool(p['match']>70 and p['trigger']['confirmation_new'] and age<=90 and result['market_open'])
    if scored:
        result['recognized_at']=recognition_time(b,scored[0])
        if patterns:
            result['display_confirmed_at']=displayed_confirmation_time(rows,patterns[0],result['recognized_at'])
    result['patterns']=patterns[:5]
    # Compare against earlier five-minute bar-close matches, with non-overlapping outcomes.
    # This is a small descriptive sample, not independent validation or a trading win rate.
    if patterns:
        historical={}
        for i in range(24,len(b)-2):
            if b[i+1][0]-b[i][0]!=300: continue
            for old in evaluate(b[max(0,i-29):i+1]):
                if old['match']<80 or not old['confirmed']: continue
                side=1 if old['side']=='UP' else -1
                historical.setdefault(old['name'],[]).append(int((b[i+1][4]-b[i][4])*side>0))
        for p in result['patterns']:
            sample=historical.get(p['name'],[])
            p['historical_sample']=len(sample)
            p['historical_hits']=sum(sample)
            p['historical_direction_rate']=round(100*sum(sample)/len(sample)) if len(sample)>=20 else None
    result['status']='Pattern match found' if patterns else 'No recognizable pattern above 55% match'
    prior_support=min(x[3] for x in b[-21:-1]);prior_resistance=max(x[2] for x in b[-21:-1])
    result['support'],result['resistance']=current_levels(b,result['price'],prior_support,prior_resistance)
    for p in result['patterns']:
        t=p['trigger']; side=1 if p['side']=='UP' else -1
        ref=prior_resistance if side==1 else prior_support
        t['next_reference']=ref if (ref-t['price'])*side>0 and (ref-result['price'])*side>0 else None
    return result

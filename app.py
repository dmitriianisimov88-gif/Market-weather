import time, json, urllib.request, statistics, math
from pathlib import Path
from io import BytesIO
from functools import lru_cache
from PIL import Image
from flask import Flask,jsonify,Response
app=Flask(__name__)
# Analysis v2: completed one-minute candles, explicitly heuristic.
def clamp(x): return max(0,min(1,x))
def tick(x): return round(x*4)/4
MAX_TRADE_RISK=200
MIN_REWARD_RISK=1.5
PREFERRED_REWARD_RISK=2.0
def trade_risk_blocks(entry,stop,target,side):
 if side not in (1,-1) or entry is None or stop is None or target is None:
  return ['No complete directional setup']
 if not all(math.isfinite(v) for v in (entry,stop,target)):
  return ['Invalid trade levels']
 risk=(entry-stop)*side*50
 reward=(target-entry)*side*50
 blocks=[]
 if risk<=0: blocks.append('Invalid structural stop')
 elif risk>MAX_TRADE_RISK: blocks.append(f'Risk USD {risk:.2f} exceeds USD {MAX_TRADE_RISK} maximum')
 if reward<=0: blocks.append('Target is not in trade direction')
 elif risk>0 and reward<MIN_REWARD_RISK*risk:
  blocks.append(f'Reward/risk {reward/risk:.2f} below {MIN_REWARD_RISK}:1 minimum')
 return blocks
def entry_room(price,side,support,resistance,atr,stop):
 # Only established obstacles ahead of price; missing is unknown, not unlimited room.
 level=resistance if side==1 else support if side==-1 else None
 name='resistance' if side==1 else 'support' if side==-1 else None
 buffer=max(.5,atr*.5)
 risk=(price-stop)*side if stop is not None and side else None
 required=max(buffer,MIN_REWARD_RISK*risk+.25) if risk is not None and risk>0 else None
 if level is None: return dict(level=None,name=name,room=None,required=math.ceil(required*4)/4 if required is not None else None,block=None)
 room=max(0,(level-price)*side)
 block=None
 if room<=buffer: block=f'At or near {name} — wait for breakout and retest'
 elif required is not None and room<required: block=f'Insufficient room to {name} for minimum reward/risk'
 return dict(level=level,name=name,room=round(room,2),required=math.ceil(required*4)/4 if required is not None else None,block=block)
def planning_room(price,side,support,resistance,atr,stop,rolling_low,rolling_high):
 # Display fallback only. Never pass these rolling extremes or illustrative
 # volatility stops into the actual entry gate or verified target calculation.
 c=entry_room(price,side,support,resistance,atr,stop)
 c['reference_kind']='structural'
 c['required_kind']='structural stop' if c['required'] is not None else None
 if c['level'] is None or (c['level']-price)*side<0:
  level=rolling_high if side==1 else rolling_low
  c['level']=level
  c['room']=round(max(0,(level-price)*side),2)
  c['reference_kind']='rolling 30m extreme'
  c['block']=None
 if c['required'] is None:
  # A numerical planning benchmark, not a real stop or approved setup.
  assumed_distance=math.ceil(max(.5,atr)*4)/4
  c['required']=math.ceil(max(.5,atr*.5,MIN_REWARD_RISK*assumed_distance+.25)*4)/4
  c['required_kind']='illustrative volatility stop'
 return c
def ranked_levels(rows,price,atr,extra_lows=(),extra_highs=()):
 # Use completed candles only. Cluster nearby pivots into zones rather than
 # counting consecutive candles as independent tests. All thresholds heuristic.
 history=rows[-240:]
 band=max(.5,min(1.5,atr*.35))
 threshold=max(1.5,atr*1.5)
 result={}
 for side,extras,key in ((-1,extra_lows,'SHORT'),(1,extra_highs,'LONG')):
  idx=2 if side==1 else 3
  opposite=3 if side==1 else 2
  hits=[]
  for i in range(2,len(history)-2):
   group=history[i-2:i+3]
   if any(y[0]-x[0]!=60 for x,y in zip(group,group[1:])): continue
   v=history[i][idx]
   if (v-price)*side<0: continue
   if not all((v-b[idx])*side>0 for j,b in enumerate(group) if j!=2): continue
   n=min(5,i,len(history)-1-i)
   left=history[i-n:i]; right=history[i+1:i+n+1]
   if any(y[0]-x[0]!=60 for x,y in zip(history[i-n:i+n+1],history[i-n+1:i+n+1])): continue
   # Measure excursion on both sides of pivot, using only completed data.
   rejection=min(max((v-b[opposite])*side for b in left),max((v-b[opposite])*side for b in right))
   broad=n==5 and all((v-b[idx])*side>=0 for b in left+right)
   hits.append(dict(level=v,index=i,rejection=rejection,broad=broad,session=False))
  for v in extras:
   if v is not None and (v-price)*side>=0: hits.append(dict(level=v,index=-1,rejection=0,broad=False,session=True))
  hits.sort(key=lambda x:(x['level']-price)*side)
  clusters=[]
  for h in hits:
   if not clusters or abs(h['level']-clusters[-1][0]['level'])>band: clusters.append([h])
   else: clusters[-1].append(h)
  levels=[]
  for cluster in clusters:
   indices=sorted({h['index'] for h in cluster if h['index']>=0 and h['rejection']>=max(.75,atr*.5)})
   tests=0; last=-100
   for i in indices:
    if i-last>=8: tests+=1; last=i
   rejection=max(h['rejection'] for h in cluster)
   broad=any(h['broad'] and h['rejection']>=threshold for h in cluster)
   session=any(h['session'] for h in cluster)
   major=session or broad or (tests>=2 and rejection>=threshold)
   strength=100 if session else min(99,round(25*min(tests,3)+25*clamp(rejection/(2*threshold))+25*int(broad)))
   levels.append(dict(level=cluster[0]['level'],room=round((cluster[0]['level']-price)*side,2),major=major,tests=tests,rejection=round(rejection,2),broad=broad,session=session,strength=strength,source='Session reference' if session else 'Broad swing' if broad else 'Repeated rejection' if major else 'Minor pivot'))
  majors=[x for x in levels if x['major']]
  minor=next((x for x in levels if not x['major'] and (not majors or x['room']<majors[0]['room'])),None)
  result[key]=dict(micro=minor,major=majors[0] if majors else None,next_major=majors[1] if len(majors)>1 else None)
 return result
def expansion_context(a,atr,shock):
 # Short horizon expansion can coexist with an opposing 60-minute trend.
 # Compare to a pre-move boundary, not the latest rolling extreme.
 c=[b[1] for b in a]; ref=a[-25:-5]
 side=1 if c[-1]>c[-6] else -1 if c[-1]<c[-6] else 0
 e5=efficiency(c[-6:]); e10=efficiency(c[-11:])
 net=(c[-1]-c[-6])*side; net10=(c[-1]-c[-11])*side
 hi=max(b[2] for b in ref); lo=min(b[3] for b in ref)
 boundary=hi if side==1 else lo
 accepted=bool(side and all((x-boundary)*side>=.25 for x in c[-2:]))
 # Keep the earliest still-held break reference for up to 15 completed bars.
 # Each reference is computed strictly before its first breakout close.
 if side:
  for i in range(len(a)-15,len(a)-1):
   pre=a[i-20:i]
   edge=max(b[2] for b in pre) if side==1 else min(b[3] for b in pre)
   if (c[i-1]-edge)*side>0: continue
   if (c[i]-edge)*side<.25 or (c[i+1]-edge)*side<.25: continue
   if any((x-edge)*side<-.25 for x in c[i:]): continue
   if (c[-1]-edge)*side<.25: continue
   boundary=edge; accepted=True; break
 rising= sum((y[1]-x[1])*side>0 for x,y in zip(a[-6:-1],a[-5:]))
 active=bool(not shock and side and net>=2*atr and net10>=2*atr and e5>=.65 and e10>=.50 and rising>=4)
 # A reversal of the recent move or a volatility shock never qualifies as expansion.
 return dict(active=active,side=side if active else 0,boundary=boundary if active else None,accepted=accepted and active,eff5=round(e5,2),eff10=round(e10,2),net=round(net,2))
def structural_stop(price,side,lows,highs,atr):
 pivots=[x for x in (lows if side==1 else highs) if (price-x)*side>=max(.5,atr*.5)]
 if not pivots: return None
 return tick((max(pivots) if side==1 else min(pivots))-side*.25)
def reversal_context(a,atr,shock):
 # Causal V-turn detector: all observations are completed candles.
 # Look for a prior impulse, a confirmed swing, and a short-term structural reclaim.
 if shock or len(a)<35 or any(y[0]-x[0]!=60 for x,y in zip(a[-35:],a[-34:])): return None
 c=[b[1] for b in a]; candidates=[]
 for side in (1,-1):
  for i in range(len(a)-13,len(a)-3):
   pre=a[i-10:i]; post=a[i+1:]
   pivot=a[i][3] if side==1 else a[i][2]
   extreme=lambda b: b[3] if side==1 else -b[2]
   if any(extreme(b)<=pivot*side for b in a[i-2:i]+post): continue
   prior=(pre[0][1]-c[i])*side
   rebound=(c[-1]-pivot)*side
   prior_eff=efficiency(c[i-10:i+1]); recovery_eff=efficiency(c[i:])
   if prior<2*atr or prior_eff<.35 or rebound<1.5*atr or recovery_eff<.45: continue
   recent=(c[-1]-c[-4])*side
   if recent<.5*atr: continue
   boundary=max(b[2] for b in a[i-3:i]) if side==1 else min(b[3] for b in a[i-3:i])
   reclaimed=all((x-boundary)*side>=.25 for x in c[-2:])
   higher_floor=min(extreme(b) for b in post[-3:])-pivot*side>=.5
   confirmed=bool(reclaimed and higher_floor)
   evidence=round(25*clamp(prior/(4*atr))+25*clamp(rebound/(3*atr))+20*recovery_eff+15*int(reclaimed)+15*int(higher_floor))
   candidates.append(dict(side=side,pivot=pivot,boundary=boundary,confirmed=confirmed,reclaimed=reclaimed,higher_floor=higher_floor,evidence=evidence,prior_move=round(prior,2),rebound=round(rebound,2),efficiency=round(recovery_eff,2)))
 return max(candidates,key=lambda x:(x['confirmed'],x['evidence']),default=None)
def entry_status(d):
 # Single source of truth for dashboard and notification wording.
 ctx=d.get('entry_context') or {}
 age=d.get('age',99)
 if age>20: return 'WAIT — STALE DATA'
 if age>2: return 'WAIT — DELAYED DATA'
 if d.get('hard_risk'): return 'WAIT — RISK WARNING'
 if ctx.get('block'):
  return 'WAIT — AT/NEAR '+ctx['name'].upper() if ctx['block'].startswith('At or near') else 'WAIT — INSUFFICIENT ROOM'
 if d.get('setup',{}).get('valid'): return 'CANDIDATE — CONFIRM LIVE'
 if d.get('strategy')=='REVERSAL': return 'WATCH — REVERSAL / WAIT FOR SETUP'
 if d.get('strategy')=='EXPANSION': return 'WATCH — EXPANSION / WAIT FOR SETUP'
 if d.get('bias')=='NEUTRAL': return 'WAIT — NO CLEAR BIAS'
 return 'WAIT — SETUP NOT QUALIFIED'
def efficiency(closes):
 travel=sum(abs(b-a) for a,b in zip(closes,closes[1:]))
 return abs(closes[-1]-closes[0])/max(travel,.25)
def direction(closes,atr):
 change=closes[-1]-closes[0]
 return 1 if change>atr else -1 if change < -atr else 0
# Range detection uses an established 45-bar corridor, excluding the last 3 bars.
# Separate boundary visits, low drift and sufficient width distinguish a range from chop.
def range_context(a,atr,ratio,shock):
 if shock or not .45<=ratio<2: return None
 ref=a[-48:-3]
 lo=min(b[3] for b in ref); hi=max(b[2] for b in ref); width=hi-lo
 if width<max(4,3*atr): return None
 mid=(lo+hi)/2
 band=max(.5,min(width*.16,atr*.8))
 closes=[b[1] for b in ref]
 eff=efficiency(closes)
 drift=abs(statistics.mean(closes[-15:])-statistics.mean(closes[:15]))/width
 if eff>.38 or drift>.30: return None
 def visits(edge,side):
  count=0; last=-99; armed=True
  for i,b in enumerate(ref):
   if (b[1]-edge)*side>=width*.24: armed=True
   extreme=b[3] if side==1 else b[2]
   if armed and i-last>=5 and (extreme-edge)*side<=band:
    count+=1; last=i; armed=False
  return count
 lower=visits(lo,1); upper=visits(hi,-1)
 if min(lower,upper)<2: return None
 quality=clamp(.45*(1-drift)+.30*(1-eff)+.25*min(min(lower,upper)/3,1))
 p=a[-1][1]; pos=(p-lo)/width; buffer=max(.25,atr*.35)
 zone='MIDDLE'; sign=0; confirmed=False
 if not lo<=p<=hi or any(b[1]<lo-.25 or b[1]>hi+.25 for b in a[-3:]):
  zone='BREAKOUT RISK'; quality*=.35
 elif p-lo<=min(width*.24,atr*1.5):
  zone='SUPPORT'
  confirmed=(min(b[3] for b in a[-3:])<=lo+band and min(b[3] for b in a[-3:])>=lo-buffer and p>=lo+max(.5,atr*.5) and p>a[-2][1]>a[-3][1])
  if confirmed: sign=1
 elif hi-p<=min(width*.24,atr*1.5):
  zone='RESISTANCE'
  confirmed=(max(b[2] for b in a[-3:])>=hi-band and max(b[2] for b in a[-3:])<=hi+buffer and p<=hi-max(.5,atr*.5) and p<a[-2][1]<a[-3][1])
  if confirmed: sign=-1
 entry=stop=target=risk=rr=None
 if sign:
  entry=tick(p)
  stop=math.floor((lo-buffer)*4)/4 if sign==1 else math.ceil((hi+buffer)*4)/4
  target=tick(min(mid,entry+3*atr) if sign==1 else max(mid,entry-3*atr))
  risk=round(abs(entry-stop)*50,2)
  rr=round(max(0,(target-entry)*sign)/max(abs(entry-stop),.25),2)
 # Watch plans are hypothetical edge-rejection scenarios, never current entry signals.
 plans=[]
 if zone!='BREAKOUT RISK':
  for side,edge in ((1,lo),(-1,hi)):
   en=tick(edge+side*.25)
   st=math.floor((lo-buffer)*4)/4 if side==1 else math.ceil((hi+buffer)*4)/4
   ta=tick(min(mid,en+3*atr) if side==1 else max(mid,en-3*atr))
   rk=round(abs(en-st)*50,2)
   reward=round((ta-en)*side*50,2)
   r=round(reward/max(rk,12.5),2)
   if not trade_risk_blocks(en,st,ta,side):
    plans.append(dict(side='LONG' if side==1 else 'SHORT',entry=en,stop=st,target=ta,risk=rk,rr=r,condition='Wait for a fresh rejection at support' if side==1 else 'Wait for a fresh rejection at resistance'))
 return dict(plans=plans,low=lo,high=hi,midpoint=tick(mid),width=round(width,2),position=round(pos,3),lower_tests=lower,upper_tests=upper,zone=zone,confirmed=confirmed,quality=quality,sign=sign,entry=entry,stop=stop,target=target,risk=risk,rr=rr)
def watch_plans(a,atr,rg,regime,age,expansion=None,support=None,resistance=None,reversal=None):
 if age>20: return []
 lo=rg['low'] if rg else min(b[3] for b in a[-33:-3])
 hi=rg['high'] if rg else max(b[2] for b in a[-33:-3])
 mid=(lo+hi)/2
 buffer=max(.25,atr*.35)
 stable=regime=='STABLE RANGE'
 plans=[]
 if reversal:
  side=reversal['side']; edge=reversal['boundary']; en=tick(edge+side*.25)
  st=tick(reversal['pivot']-side*.25)
  obstacle=resistance if side==1 else support
  ta=tick(obstacle-side*.25) if obstacle is not None else None
  rk=round((en-st)*side*50,2); reward=round((ta-en)*side*50,2) if ta is not None else None
  rr=round(reward/rk,2) if reward is not None and rk>0 else None
  blocks=trade_risk_blocks(en,st,ta,side)
  if not reversal['confirmed']: blocks.append('Reversal structure not yet confirmed')
  if age>2: blocks.append('Delayed data')
  return [dict(side='LONG' if side==1 else 'SHORT',kind='Reversal retest',entry=en,stop=st,target=ta,risk=rk,reward=reward,rr=rr,condition='Wait for held reclaimed structure and a fresh retest; recalculate stop and target',blocks=blocks)]
 if expansion and expansion.get('active'):
  side=expansion['side']; edge=expansion['boundary']; en=tick(edge+side*.25)
  st=math.floor((edge-buffer)*4)/4 if side==1 else math.ceil((edge+buffer)*4)/4
  obstacle=resistance if side==1 else support
  ta=tick(en+side*3*atr)
  # Cap projected target at known obstacle; otherwise explicitly hypothetical.
  if obstacle is not None and (obstacle-en)*side>0: ta=min(ta,tick(obstacle-.25)) if side==1 else max(ta,tick(obstacle+.25))
  rk=round(abs(en-st)*50,2); reward=round((ta-en)*side*50,2); rr=round(reward/max(rk,12.5),2)
  blocks=trade_risk_blocks(en,st,ta,side)
  if not expansion['accepted']: blocks.append('Prior boundary not yet accepted')
  if age>2: blocks.append('Delayed data')
  return [dict(side='LONG' if side==1 else 'SHORT',kind='Expansion retest — projected target',entry=en,stop=st,target=ta,risk=rk,reward=reward,rr=rr,condition='Wait for pullback to pre-move boundary and fresh continuation; recheck risk and target',blocks=blocks)]
 for side in (1,-1):
  if stable:
   edge=lo if side==1 else hi
   en=tick(edge+side*.25)
   st=math.floor((lo-buffer)*4)/4 if side==1 else math.ceil((hi+buffer)*4)/4
   ta=tick(min(mid,en+3*atr) if side==1 else max(mid,en-3*atr))
   condition='Fresh support rejection' if side==1 else 'Fresh resistance rejection'
   kind='Range rejection'
  else:
   edge=hi if side==1 else lo
   en=tick(edge+side*.25)
   st=math.floor((edge-buffer)*4)/4 if side==1 else math.ceil((edge+buffer)*4)/4
   ta=tick(en+side*3*atr)
   condition='Fresh close above resistance, then successful retest' if side==1 else 'Fresh close below support, then successful retest'
   kind='Breakout retest'
  rk=round(abs(en-st)*50,2)
  reward=round((ta-en)*side*50,2)
  rr=round(reward/max(rk,12.5),2)
  blocks=[]
  if regime in ('VOLATILITY SHOCK','CHOP','MIXED / UNCONFIRMED','RANGE BREAK / WAIT'): blocks.append('Unfavorable or unconfirmed regime')
  blocks.extend(trade_risk_blocks(en,st,ta,side))
  if age>2: blocks.append('Delayed data')
  plans.append(dict(side='LONG' if side==1 else 'SHORT',kind=kind,entry=en,stop=st,target=ta,risk=rk,reward=reward,rr=rr,condition=condition,blocks=blocks))
 return plans
# Experimental 3-5 minute hypothesis, deliberately separate from tradability.
# All features use completed bars through t. No future observations in prediction.
def short_forecast(rows):
 a=rows[-30:]
 if len(a)<30 or any(y[0]-x[0]!=60 for x,y in zip(a,a[1:])): return None
 c=[b[1] for b in a]; p=c[-1]
 atr=max(.25,statistics.mean(b[2]-b[3] for b in a[-12:]))
 def signed(x): return max(-1,min(1,x))
 # Recent momentum dominates; longer context only modifies it.
 mom=sum(w*signed((p-c[-n-1])/(atr*1.5)) for n,w in ((1,.20),(3,.35),(5,.30),(10,.15)))
 r=a[-3:]; q=a[-6:-3]
 structure=.5*((max(b[2] for b in r)>max(b[2] for b in q))-(max(b[2] for b in r)<max(b[2] for b in q)))+.5*((min(b[3] for b in r)>min(b[3] for b in q))-(min(b[3] for b in r)<min(b[3] for b in q)))
 lo=min(b[3] for b in a[-23:-3]); hi=max(b[2] for b in a[-23:-3])
 width=max(.25,hi-lo); pos=(p-lo)/width
 loc=statistics.mean(signed((2*b[1]-b[2]-b[3])/max(.25,b[2]-b[3])) for b in r)
 context=signed((p-c[-16])/(3*atr))
 evidence=.55*mom+.22*structure+.15*loc+.08*context
 side=1 if evidence>0 else -1 if evidence<0 else 0
 strength=round(100*abs(evidence))
 # A good move has enough size to matter, not simply a one-tick correct direction.
 threshold=math.ceil(max(2,1.5*atr)*4)/4
 adverse=math.floor(threshold*2)/4
 reasons=[]
 if strength<60: reasons.append('Weak or conflicting short-term evidence')
 if side*mom<.45: reasons.append('Recent momentum not aligned')
 if side*structure<0: reasons.append('Price structure opposes momentum')
 if side and (p-c[-6])*side>3*atr: reasons.append('Move already extended')
 if side and (p-statistics.mean(c[-5:]))*side>2*atr: reasons.append('Recent acceleration may be exhausted')
 base=max(.25,statistics.median(b[2]-b[3] for b in a[:-5]))
 if max(b[2]-b[3] for b in r)>max(4*base,4): reasons.append('Volatility shock')
 # Do not forecast a continuation directly into nearby unbroken range boundaries.
 room=(hi-p) if side==1 else (p-lo)
 if 0<=room<threshold and 0<=pos<=1: reasons.append('Nearby unbroken boundary limits projected move')
 direction='UP' if side==1 else 'DOWN' if side==-1 else 'NONE'
 return dict(direction=direction if not reasons else 'WAIT',candidate=direction,evidence=strength,threshold=threshold,adverse_limit=adverse,reasons=reasons,bar_time=a[-1][0]+60,reference=p,horizon_minutes=[3,5],method='experimental momentum and structure v1')
def forecast_replay(rows):
 # Walk-forward replay on the most recent 240 eligible regular-session bars.
 # Future candles are used only for scoring, never in short_forecast.
 eligible=[]
 for i in range(len(rows)-6,28,-1):
  stamp=datetime.fromtimestamp(rows[i][0]+60,ZoneInfo('America/New_York'))
  minute=stamp.hour*60+stamp.minute
  if stamp.weekday()>=5 or not 570<=minute<=955: continue
  if any(rows[j+1][0]-rows[j][0]!=60 for j in range(i,i+5)): continue
  pred=short_forecast(rows[max(0,i-29):i+1])
  if pred is None: continue
  eligible.append((i,pred))
  if len(eligible)>=240: break
 results={str(h):dict(predictions=0,directional_hits=0,good_moves=0) for h in (3,5)}
 for i,pred in eligible:
  if pred['direction']=='WAIT': continue
  side=1 if pred['direction']=='UP' else -1
  p=rows[i][1]
  for h in (3,5):
   z=results[str(h)]; future=rows[i+1:i+h+1]
   net=(future[-1][1]-p)*side
   mae=max(0,max(p-b[3] if side==1 else b[2]-p for b in future))
   z['predictions']+=1
   z['directional_hits']+=int(net>0)
   z['good_moves']+=int(net>=pred['threshold'] and mae<=pred['adverse_limit'])
 return dict(eligible=len(eligible),results=results,mode='historical bar-close replay; not out-of-sample or live accuracy')
def short_pressure(a,atr,sign,rg):
 c=[b[1] for b in a]
 moves=[c[-1]-c[-n-1] for n in (3,5,10)]
 pressure=sum(w*max(-1,min(1,m/(atr*1.5))) for w,m in zip((.45,.35,.20),moves))
 recent=a[-3:]; prior=a[-6:-3]
 lower_high=max(b[2] for b in recent)<max(b[2] for b in prior)-.25
 higher_low=min(b[3] for b in recent)>min(b[3] for b in prior)+.25
 falling_low=min(b[3] for b in recent)<min(b[3] for b in prior)-.25
 rising_high=max(b[2] for b in recent)>max(b[2] for b in prior)+.25
 down=pressure<=-.45 and (lower_high or falling_low)
 up=pressure>=.45 and (higher_low or rising_high)
 opposing=(sign==1 and down) or (sign==-1 and up)
 # Range compression toward the edge: repeated lower highs / higher lows
 # and persistent short-term pressure, even before a close outside.
 compression=False
 if rg:
  pos=rg['position']
  compression=(pos<=.30 and down and lower_high) or (pos>=.70 and up and higher_low)
 return dict(momentum=round(pressure,3),direction='DOWN' if down else 'UP' if up else 'MIXED',confidence=round(100*abs(pressure)),opposing=opposing,compression=compression)
def analyze_raw(rows,now):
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
 alignment=sum(w*clamp((c[-1]-c[-n])*sign/(2*atr)) for w,n in zip((.35,.30,.20,.15),(5,15,30,60))) if sign else 0
 rolling_low=min(x[3] for x in a[-30:]); rolling_high=max(x[2] for x in a[-30:])
 shock=ratio>=2 or max(ranges[-3:])>=max(4*baseline,4)
 regime='VOLATILITY SHOCK' if shock else 'CLEAN TREND' if eff>=.45 and alignment>=.75 else 'CHOP' if eff<.25 else 'MIXED / UNCONFIRMED'
 expansion=expansion_context(a,atr,shock)
 if expansion['active']:
  sign=expansion['side']; bias='LONG' if sign==1 else 'SHORT'
  regime='BULLISH EXPANSION' if sign==1 else 'BEARISH EXPANSION'
  alignment=sum(w*clamp((c[-1]-c[-n])*sign/(2*atr)) for w,n in zip((.5,.3,.15,.05),(5,10,15,30)))
 reversal=reversal_context(a,atr,shock)
 if reversal and (reversal['confirmed'] or not expansion['active']):
  sign=reversal['side']; bias='LONG' if sign==1 else 'SHORT'
  regime=('BULLISH' if sign==1 else 'BEARISH')+(' REVERSAL' if reversal['confirmed'] else ' REVERSAL WATCH')
  alignment=sum(w*clamp((c[-1]-c[-n])*sign/(2*atr)) for w,n in zip((.55,.30,.15),(4,6,10)))
  expansion=dict(active=False)
 else: reversal=None
 # Confirmed local pivots, excluding the current bar.
 lows=[a[i][3] for i in range(2,len(a)-2) if a[i][3]<=min(a[j][3] for j in (i-2,i-1,i+1,i+2))]
 highs=[a[i][2] for i in range(2,len(a)-2) if a[i][2]>=max(a[j][2] for j in (i-2,i-1,i+1,i+2))]
 entry=tick(p); stop=None; target=None; risk=None; rr=None
 if sign:
  stop=structural_stop(entry,sign,lows,highs,atr)
  if stop is not None:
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
 hierarchy=ranked_levels(rows,p,atr,[min(x[3] for x in prior) if prior_complete else None,min(x[3] for x in opening) if len(opening)==15 and stamp.hour*60+stamp.minute>=585 else None],[max(x[2] for x in prior) if prior_complete else None,max(x[2] for x in opening) if len(opening)==15 and stamp.hour*60+stamp.minute>=585 else None])
 support=(hierarchy['SHORT']['major'] or {}).get('level')
 resistance=(hierarchy['LONG']['major'] or {}).get('level')
 target_kind='Major level less 1 tick'
 if sign and stop is not None:
  obstacle=resistance if sign==1 else support
  target=tick(obstacle-sign*.25) if obstacle is not None else None
  rr=round((target-entry)*sign/max(abs(entry-stop),.25),2) if target is not None else None
  if target is None: target_kind='No verified target'
 recentvol=statistics.mean(x[4] for x in a[-5:])
 basevol=statistics.mean(x[4] for x in a[:-5])
 participation=recentvol/basevol if basevol>0 else None
 ext=abs(p-statistics.mean(c[-15:]))/atr
 structure=clamp(((reversal['efficiency'] if reversal else expansion['eff10'] if expansion['active'] else eff)-.15)/.55)
 volatility=clamp(1-abs(ratio-1)/1.5)
 room=clamp((rr or 0)/2)
 # No cross-market/news inputs: never award points for missing evidence.
 parts={'Trend':round(30*alignment),'Structure':round(25*structure),'Volatility':round(20*volatility),'Trade room':round(15*room),'Participation':round(10*clamp(participation or 0))}
 # Keep the original trend score intact, and use independent range criteria.
 strategy='REVERSAL' if reversal else 'EXPANSION' if expansion['active'] else 'TREND' if regime=='CLEAN TREND' else 'NONE'
 if reversal: parts={'Reversal evidence':round(30*reversal['evidence']/100),'Structure':round(25*structure),'Volatility':round(20*volatility),'Trade room':round(15*room),'Participation':round(10*clamp(participation or 0))}
 rg=range_context(a,atr,ratio,shock) if strategy not in ('TREND','EXPANSION','REVERSAL') else None
 if rg:
  strategy='RANGE'
  regime='RANGE BREAK / WAIT' if rg['zone']=='BREAKOUT RISK' else 'STABLE RANGE'
  support,resistance=rg['low'],rg['high']
  sign=rg['sign']; bias='LONG' if sign==1 else 'SHORT' if sign==-1 else 'NEUTRAL'
  entry,stop,target,risk,rr=(rg[k] for k in ('entry','stop','target','risk','rr'))
  target_kind='Range midpoint / volatility cap'
  parts={'Range stability':round(30*rg['quality']),'Structure':25 if rg['confirmed'] else 12 if rg['zone'] in ('SUPPORT','RESISTANCE') else 3,'Volatility':round(20*volatility),'Trade room':round(15*clamp((rr or 0)/2)),'Participation':round(10*clamp(participation or 0))}
 score=sum(parts.values())
 pressure=short_pressure(a,atr,sign,rg)
 hard_risk=shock or bool(rg and rg['zone']=='BREAKOUT RISK') or pressure['opposing'] or pressure['compression']
 reasons=[]
 if pressure['opposing']: reasons.append('Reversal warning — short-term momentum opposes bias')
 if pressure['compression']: reasons.append('Breakout pressure at range boundary')
 if hard_risk:
  bias='NEUTRAL'
  score=min(score,54)
 if age>2: reasons.append('Delayed feed — no live entry recommendation')
 if rg:
  if rg['zone']=='BREAKOUT RISK': reasons.append('Range boundary breached — do not fade a breakout')
  elif rg['zone']=='MIDDLE': reasons.append('Middle of range — wait for an edge')
  elif not rg['confirmed']: reasons.append('At range edge — wait for rejection confirmation')
 else:
  if not sign: reasons.append('5–60 min directions need stronger alignment')
  if strategy not in ('TREND','EXPANSION','REVERSAL'): reasons.append('No clean trend or confirmed stable range')
  if reversal and not reversal['confirmed']: reasons.append('Reversal watch — wait for two closes beyond structure and a held swing')
  if reversal and target is None: reasons.append('No verified target ahead — reversal watch only')
  if strategy=='EXPANSION' and not expansion['accepted']: reasons.append('Expansion detected — prior boundary not yet accepted')
  if strategy=='EXPANSION' and target is None: reasons.append('No verified target ahead — continuation watch only; wait for structure')
  if ext>3: reasons.append('Price extended from short-term mean — do not chase')
 if shock: reasons.append('Volatility shock')
 risk_blocks=trade_risk_blocks(entry,stop,target,sign)
 context=entry_room(p,sign,support,resistance,atr,stop)
 rooms={}
 for side,label in ((1,'LONG'),(-1,'SHORT')):
  hypothetical_stop=structural_stop(tick(p),side,lows,highs,atr)
  if rg:
   buffer=max(.25,atr*.35)
   hypothetical_stop=math.floor((support-buffer)*4)/4 if side==1 else math.ceil((resistance+buffer)*4)/4
  if side==sign and stop is not None: hypothetical_stop=stop
  rooms[label]=planning_room(p,side,support,resistance,atr,hypothetical_stop,rolling_low,rolling_high)
  rooms[label]['risk']=round((tick(p)-hypothetical_stop)*side*50,2) if hypothetical_stop is not None else None
  rooms[label]['hierarchy']=hierarchy[label]
  if rg and rooms[label]['reference_kind']=='structural':
   rooms[label]['reference_kind']='range edge'
  elif rooms[label]['reference_kind']=='structural':
   rooms[label]['reference_kind']='major structural'
 if context['block']: risk_blocks.append(context['block'])
 reasons.extend(risk_blocks)
 if score<70: reasons.append('Heuristic score below 70')
 # Delayed observations may describe a historical scenario; never alert as live.
 historical_ok=not any(r for r in reasons if not r.startswith('Delayed feed')) and age<=20
 valid=historical_ok and age<=2
 if age>20: reasons.append('Feed too stale even for recent scenarios')
 return dict(price=p,entry_context=context,entry_rooms=rooms,level_hierarchy=hierarchy,reversal=reversal,expansion=expansion if expansion['active'] else None,rolling_low=rolling_low,rolling_high=rolling_high,age=age,bar_time=t+60,bias=bias,hard_risk=hard_risk,pressure=pressure,score=score if age<=20 else None,verdict='FAVORABLE CANDIDATE' if valid else 'DELAYED OBSERVATION' if historical_ok else 'WAIT',regime=regime,strategy=strategy,range_info=rg,watch_plans=watch_plans(a,atr,rg,regime,age,expansion,support,resistance,reversal),timeframes=dict(zip(['5m','15m','30m','60m'],labels)),components=parts,reasons=reasons,volatility=round(atr,2),volatility_ratio=round(ratio,2),efficiency=round(eff,2),support=support,resistance=resistance,vwap=round(vwap,2) if vwap is not None else None,prior_high=max(x[2] for x in prior) if prior_complete else None,prior_low=min(x[3] for x in prior) if prior_complete else None,opening_high=max(x[2] for x in opening) if len(opening)==15 else None,opening_low=min(x[3] for x in opening) if len(opening)==15 else None,setup=dict(entry=entry,stop=stop,target=target,target_kind=target_kind,risk=risk,rr=rr,valid=valid,historical=historical_ok,risk_blocks=risk_blocks,max_risk=MAX_TRADE_RISK,min_rr=MIN_REWARD_RISK,preferred_rr=PREFERRED_REWARD_RISK),news='Not integrated — check economic calendar',source='Yahoo ES=F continuous proxy; exact contract unverified')
# Deterministic smoothing across completed candles, not refresh requests.
# Fast risk-off: hard overrides immediately, normal decreases retain most of raw change.
def analyze(rows,now):
 current=analyze_raw(rows,rows[-1][0]+60)
 raw=current['score']
 samples=[raw]
 for offset in (1,2):
  if len(rows)<60+offset or rows[-1][0]-rows[-1-offset][0]!=60*offset: break
  try: samples.append(analyze_raw(rows[:-offset],rows[-1-offset][0]+60)['score'])
  except ValueError: break
 current['raw_score']=raw
 current['component_total']=sum(current['components'].values())
 prior=statistics.mean(samples[1:]) if len(samples)>1 else raw
 score=round(.70*raw+.30*prior) if raw<prior else round(.50*raw+.50*prior)
 if current['hard_risk']: score=min(raw,54)
 # A new high score needs at least two same-direction closed bars for candidate status.
 previous=None
 if len(samples)>1:
  previous=analyze_raw(rows[:-1],rows[-2][0]+60)
 persistent=bool(previous and previous['bias']==current['bias'] and previous['strategy']==current['strategy'] and previous['score']>=65 and not previous['hard_risk'])
 if score<70 or raw<70 or not persistent:
  current['setup']['valid']=False
  current['setup']['historical']=False
  current['verdict']='WAIT'
  if score<70: current['reasons'].append('Smoothed score below 70')
  if raw>=70 and not persistent: current['reasons'].append('Awaiting second completed bar with consistent conditions')
 current['score']=score
 current['direction_strength']=current['pressure']['confidence']
 current['score_samples']=samples
 age=max(0,int((now-current['bar_time'])/60))
 current['age']=age
 current['watch_plans']=watch_plans(rows[-60:],current['volatility'],current['range_info'],current['regime'],age,current.get('expansion'),current['support'],current['resistance'],current.get('reversal'))
 if age>2:
  current['reasons'].insert(0,'Delayed feed — no live entry recommendation')
  current['setup']['valid']=False
  if current['setup']['historical']: current['verdict']='DELAYED OBSERVATION'
 if age>20:
  current['score']=None
  current['setup']['historical']=False
  current['verdict']='WAIT'
  current['reasons'].append('Feed too stale even for recent scenarios')
 return current
# Freeze the analysis for a given completed bar within this server process.
import copy
from threading import Lock
analysis_lock=Lock()
last_snapshot=None
def snapshot(rows,now):
 global last_snapshot
 stamp=rows[-1][0]+60
 with analysis_lock:
  if last_snapshot is None or stamp>last_snapshot['bar_time']:
   last_snapshot=analyze(rows,stamp)
   last_snapshot['forecast']=short_forecast(rows)
   last_snapshot['forecast_replay']=forecast_replay(rows)
   d=last_snapshot
   app.logger.warning('ANALYSIS_SNAPSHOT %s',json.dumps({k:d.get(k) for k in ('bar_time','price','score','raw_score','bias','regime','strategy','pressure','hard_risk','setup','reasons','forecast')},separators=(',',':')))
  d=copy.deepcopy(last_snapshot)
 age=max(0,int((now-d['bar_time'])/60))
 d['age']=age
 if d.get('forecast'):
  seconds=max(0,int(now-d['bar_time']))
  d['forecast']['age_seconds']=seconds
  d['forecast']['status']='HISTORICAL ONLY' if seconds>90 else 'EXPERIMENTAL / UNVALIDATED'
 if age>2:
  d['reasons'].insert(0,'Delayed feed — no live entry recommendation')
  d['setup']['valid']=False
  d['verdict']='DELAYED OBSERVATION' if d['setup']['historical'] else 'WAIT'
  for p in d['watch_plans']:
   if 'Delayed data' not in p['blocks']: p['blocks'].append('Delayed data')
 if age>20:
  d['score']=None; d['setup']['historical']=False; d['verdict']='WAIT'; d['watch_plans']=[]; d['forecast']=None
  d['reasons'].append('Feed too stale even for recent scenarios')
 return d
@app.get('/api')
def api():
 try:
  req=urllib.request.Request('https://query1.finance.yahoo.com/v8/finance/chart/ES%3DF?interval=1m&range=2d',headers={'User-Agent':'Mozilla/5.0'})
  with urllib.request.urlopen(req,timeout=12) as r: d=json.load(r)['chart']['result'][0]
  q=d['indicators']['quote'][0]
  now=time.time()
  rows=[(t,c,h,l,v or 0) for t,c,h,l,v in zip(d['timestamp'],q['close'],q['high'],q['low'],q.get('volume',[0]*len(d['timestamp']))) if None not in (c,h,l) and t+60<=now]
  rows=sorted({b[0]:b for b in rows}.values(),key=lambda b:b[0])
  result=snapshot(rows,now)
  result['entry_status']=entry_status(result)
  result['ui_version']='ranked-levels-v15'
  return jsonify(result)
 except Exception:
  app.logger.exception('Market analysis unavailable')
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
 return Response("""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#09131e"><meta name="apple-mobile-web-app-capable" content="yes"><link rel="manifest" href="/manifest.json"><link rel="apple-touch-icon" sizes="180x180" href="/brand-icon-v2-180.png"><link rel="icon" type="image/png" href="/brand-icon-v2-192.png"><meta name="apple-mobile-web-app-title" content="Market Weather"><title>Market Weather · ES</title><style>:root{color-scheme:dark;--bg:#09131e;--card:#111f2d;--line:#263a4b;--text:#eef5fc;--muted:#9cafc0;--green:#43e6b0;--amber:#f5c76b;--red:#ff8190;--blue:#69ccf1}*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 50% 0,#15313d 0,transparent 34rem),var(--bg);color:var(--text);font:15px system-ui,-apple-system,sans-serif;font-variant-numeric:tabular-nums}main{max-width:620px;margin:auto;padding:max(16px,env(safe-area-inset-top)) 14px calc(24px + env(safe-area-inset-bottom))}header{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:8px 0 14px}h1{font-size:clamp(18px,5vw,26px);margin:0;letter-spacing:-.7px}h2{font-size:17px;margin:0 0 12px;letter-spacing:-.2px}.logo{color:var(--green);margin-right:6px}.brand{flex:1;min-width:0;line-height:1}.brand img{display:block;width:min(100%,240px);height:auto;border-radius:10px}.brand .small{display:block;margin:5px 0 0 8px;font-weight:600;letter-spacing:.6px}.range-panel{margin-top:14px;text-align:left;border:1px solid var(--line);border-radius:12px;padding:10px;background:#0c1924}.range-track{height:8px;border-radius:999px;background:linear-gradient(90deg,#43e6b0,#455561 25%,#455561 75%,#ff8190);position:relative;margin:12px 4px}.range-marker{position:absolute;top:-4px;width:3px;height:16px;background:#fff;border-radius:2px;transform:translateX(-50%)}.card{background:linear-gradient(145deg,#152635,#101d29);border:1px solid var(--line);border-radius:18px;padding:15px;margin:12px 0;box-shadow:0 6px 24px #0002}.hero{padding:12px 14px 16px;text-align:center}.pill{display:inline-block;padding:7px 10px;border-radius:999px;background:#263444;border:1px solid #3b4e60;font-size:11px;font-weight:750;letter-spacing:.25px;white-space:nowrap}.green{color:var(--green)}.amber{color:var(--amber)}.red{color:var(--red)}.muted{color:var(--muted)}.pill.green,.verdict.green{background:#143b32;border-color:#286953}.pill.amber,.verdict.amber{background:#3b3020;border-color:#775e32}.pill.red,.verdict.red{background:#39252c;border-color:#75404a}.gauge{width:100%;max-width:330px;display:block;margin:0 auto;overflow:visible}.verdict{padding:12px 8px;border:1px solid var(--line);border-radius:12px;font-size:19px;font-weight:850;letter-spacing:.2px;margin:4px 0 10px}.tags{display:flex;justify-content:center;gap:8px;flex-wrap:wrap}.quote{margin:12px 0 3px;font-size:21px;font-weight:750}.small{font-size:12px;color:var(--muted);line-height:1.5}.frames{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:7px;margin-top:14px}.frame,.tile{border:1px solid var(--line);background:#0c1924;border-radius:11px;padding:10px 7px;min-width:0}.frame{font-size:12px;font-weight:650}.frame b{display:block;font-size:22px;line-height:1.3}.three{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}.tile label{display:block;font-size:10px;text-transform:uppercase;letter-spacing:.4px;color:var(--muted);margin-bottom:5px}.tile strong{font-size:clamp(15px,4.7vw,23px);letter-spacing:-.55px;display:block;overflow-wrap:anywhere}.tile.entry{border-left:3px solid var(--blue);background:#112a3a}.tile.stop{border-left:3px solid var(--red);background:#30202b}.tile.target{border-left:3px solid var(--green);background:#12312c}.stats{margin-top:9px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));text-align:center}.stat{padding:8px 3px;border-right:1px solid var(--line)}.stat:last-child{border:0}.stat b{display:block;font-size:19px;margin-top:4px}.score-row{display:grid;grid-template-columns:105px 1fr 45px;align-items:center;gap:8px;margin:12px 0;font-size:12px}.score-row span:last-child{text-align:right}.track{height:9px;background:#293b4a;border-radius:99px;overflow:hidden}.fill{height:100%;background:linear-gradient(90deg,#259e92,#45e5b1);border-radius:99px}.risk-item{display:flex;gap:9px;align-items:flex-start;padding:9px 10px;margin:7px 0;border:1px solid #534733;border-radius:10px;background:#2c2821;color:#f5d99e;font-size:13px}.risk-item i{font-style:normal;color:var(--amber);font-weight:bold}.levels{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}.levels .tile{border-left:2px solid #409f9a}.levels .tile strong{font-size:clamp(13px,4vw,19px)}.actions{display:grid;grid-template-columns:1.4fr 1fr;gap:8px}button{font:inherit;font-weight:720;min-height:45px;border-radius:12px;padding:10px 7px;border:1px solid #40576a;background:#233647;color:var(--text);cursor:pointer}button.primary{background:linear-gradient(120deg,#53edba,#23bd91);color:#05241c;border-color:#43d6a4}button:disabled{opacity:.5}button:focus-visible{outline:2px solid var(--blue);outline-offset:3px}.secondary-actions{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px}#alertstatus{min-height:18px}.notice{font-size:12px;color:var(--muted);line-height:1.5;margin-top:10px}.section-icon{color:var(--blue);margin-right:6px}.risk-title{color:var(--amber)}.scenario-status{font-size:12px;margin-bottom:12px;color:var(--muted)}@media(max-width:360px){main{padding-left:9px;padding-right:9px}.card{padding:12px}.score-row{grid-template-columns:86px 1fr 37px}.tile{padding:8px 5px}.pill{font-size:10px}}</style></head><body><main><header><h1 class="brand"><img src="/static/market-logo.webp" width="300" height="120" alt="Market Weather"><span class="small">ES FUTURES</span></h1><div style="display:flex;flex-direction:column;align-items:flex-end;gap:6px"><span id="fresh" class="pill amber">Checking data</span><button id="refreshBtn" onclick="refresh()">↻ Refresh</button></div></header><section class="card hero" id="main" aria-live="polite">Loading market analysis…</section><section class="card" id="setup"><h2>◎ Potential trade scenario</h2><p class="small">Waiting for data.</p></section><section class="card" id="breakdown"><h2>▥ Score breakdown</h2><p class="small">Waiting for data.</p></section><section class="card" id="levels"><h2>▤ Key levels</h2><p class="small">Waiting for data.</p></section><section class="card"><h2>Notifications &amp; controls</h2><div class="actions"><button class="primary" onclick="enableAlerts()">♧ Enable notifications</button></div><div class="secondary-actions"><button onclick="testAlerts()">Send test</button><button onclick="disableAlerts()">Disable alerts</button></div><p id="alertstatus" class="small" role="status"></p><p class="notice">Yahoo ES=F continuous proxy. Data may be delayed; exact contract, economic news and order-book liquidity are unverified. Score is an unvalidated heuristic, not a probability. No live entry recommendation from delayed data. Alerts during regular US trading hours: crossing above 55 (heads-up) and above 70 (strong conditions). Only upward tier crossings; rearm after falling to or below the threshold. Five-point test alerts are disabled. Delayed observations are not entry signals.</p></section><section class="card" id="radar"><h2 class="risk-title">◇ Risk radar</h2><p class="small">Waiting for data.</p></section></main><script>let regPromise='serviceWorker' in navigator?navigator.serviceWorker.register('/sw.js').then(()=>navigator.serviceWorker.ready):null;if(regPromise)regPromise.catch(()=>{});function status(s){document.getElementById('alertstatus').textContent=s}async function post(path,s){let r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(s)});let d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d}async function enableAlerts(){try{if(!regPromise||!('PushManager' in window)||!('Notification' in window))throw Error('On iPhone, add this app to Home Screen from Safari and open it there.');let perm=await Notification.requestPermission();if(perm!=='granted')throw Error('Notification permission not granted');let reg=await regPromise;let k=await (await fetch('/push/key')).json();if(!k.enabled)throw Error('Server push not configured');let b=k.publicKey.replace(/-/g,'+').replace(/_/g,'/');let key=Uint8Array.from(atob(b+'='.repeat((4-b.length%4)%4)),c=>c.charCodeAt(0));let s=await reg.pushManager.getSubscription();if(!s)s=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});await post('/push/subscribe',s);status('Notifications enabled. Use Send test to verify delivery.')}catch(e){status(e.message)}}async function testAlerts(){try{if(!regPromise)throw Error('Install the app first');let s=await (await regPromise).pushManager.getSubscription();if(!s)throw Error('Enable notifications first');await post('/push/subscribe',s);await post('/push/test',s);status('Test accepted by push provider. Check your notifications.')}catch(e){status(e.message)}}async function disableAlerts(){try{let s=await (await regPromise).pushManager.getSubscription();if(s){await post('/push/unsubscribe',s);await s.unsubscribe()}status('Notifications disabled')}catch(e){status(e.message)}}let restoring=false;async function restore(){if(restoring)return;restoring=true;try{if(!regPromise)return;let s=await (await regPromise).pushManager.getSubscription();if(s){await post('/push/subscribe',s);status('Notifications enabled · server subscription refreshed')}else{status('Notifications not enabled on this installation.')}}catch(e){status(e.message)}finally{restoring=false}}restore();const el=id=>document.getElementById(id);const fmt=x=>x==null||!Number.isFinite(Number(x))?'—':Number(x).toFixed(2);const money=x=>x==null||!Number.isFinite(Number(x))?'—':'USD '+Number(x).toFixed(0);const esc=x=>String(x??'—').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));function tile(label,value,cls=''){return '<div class="tile '+cls+'"><label>'+esc(label)+'</label><strong>'+esc(value)+'</strong></div>'}function stat(label,value){return '<div class="stat"><span class="small">'+esc(label)+'</span><b>'+esc(value)+'</b></div>'}function gauge(value){let known=value!=null&&Number.isFinite(Number(value)),n=known?Math.max(0,Math.min(100,Number(value))):0;let angle=Math.PI*(1-n/100),x=160+108*Math.cos(angle),y=132-108*Math.sin(angle);let color=!known?'#9cafc0':n>=70?'#43e6b0':n>=50?'#f5c76b':'#ff8190';return '<svg class="gauge" viewBox="0 0 320 157" role="img" aria-label="'+(known?'Heuristic score '+n+' out of 100':'Score unavailable')+'"><defs><linearGradient id="arc" x1="0%" x2="100%"><stop offset="0%" stop-color="#ed6578"/><stop offset="50%" stop-color="#eac16c"/><stop offset="70%" stop-color="#70d7a0"/><stop offset="100%" stop-color="#2ac49d"/></linearGradient></defs><path d="M35 132 A125 125 0 0 1 285 132" fill="none" stroke="#283c49" stroke-width="16" stroke-linecap="round"/><path d="M35 132 A125 125 0 0 1 285 132" fill="none" stroke="url(#arc)" opacity="'+(known?1:.25)+'" stroke-width="16" stroke-linecap="round"/>'+[0,20,40,60,80,100].map(v=>{let a=Math.PI*(1-v/100);return '<text x="'+(160+147*Math.cos(a))+'" y="'+(132-130*Math.sin(a)+5)+'" fill="#a9bac7" font-size="10" text-anchor="middle">'+v+'</text>'}).join('')+(known?'<line x1="160" y1="132" x2="'+x+'" y2="'+y+'" stroke="#f4f9ff" stroke-width="3" stroke-linecap="round" opacity=".9"/><circle cx="160" cy="132" r="6" fill="#eaf8f4"/>':'')+'<rect x="105" y="43" width="110" height="65" rx="12" fill="#122630" opacity=".96"/><text x="160" y="85" text-anchor="middle" font-size="49" font-weight="850" fill="'+color+'">'+(known?n:'—')+'</text><text x="160" y="104" text-anchor="middle" fill="#b2c2cf" font-size="10" font-weight="700">MARKET QUALITY / 100</text></svg>'}function rangePanel(r){if(!r)return '';let pos=Math.max(0,Math.min(100,r.position*100));return '<div class="range-panel"><div class="small">RANGE SCALPING · '+esc(r.zone)+'</div><div class="range-track"><div class="range-marker" style="left:'+pos+'%"></div></div><div class="three">'+tile('Support',fmt(r.low))+tile('Midpoint',fmt(r.midpoint))+tile('Resistance',fmt(r.high))+'</div><div class="small" style="margin-top:8px">Width '+fmt(r.width)+' pts · Boundary tests '+esc(r.lower_tests)+' / '+esc(r.upper_tests)+' · '+(r.confirmed?'Rejection observed':r.zone==='BREAKOUT RISK'?'Boundary breached':r.zone==='MIDDLE'?'Wait for an edge':'Rejection not confirmed')+'</div></div>'}function rejectionReasons(reasons){return (reasons||[]).map(s=>'<div class="risk-item"><i>!</i><span>'+esc(s)+'</span></div>').join('')}function tradePlans(d){let plans=d.watch_plans||[];return '<div class="range-panel"><h2>Conditional trade plans — watch only</h2><p class="small">Current entry verdict: '+esc(d.entry_status)+'. These scenarios cannot override it.</p><p class="small">'+(d.age>20?'Data too stale for numerical watch levels.':d.age>2?'Delayed market snapshot — not current entry prices.':'Watch levels only — confirm on your live chart.')+'</p>'+(plans.length?plans.map(p=>'<div style="margin:14px 0"><div class="'+(p.side==='LONG'?'green':'red')+'" style="font-weight:750">'+esc(p.side)+' · '+esc(p.kind)+'</div>'+(p.blocks?.length?'<div class="scenario-status red" style="margin:6px 0;font-weight:750">NOT QUALIFIED — WATCH ONLY</div>'+rejectionReasons(p.blocks):'<div class="scenario-status muted" style="margin:6px 0">Conditional only — confirm trigger</div>')+'<div class="three">'+tile('Watch price',fmt(p.entry),'entry')+tile('Stop',fmt(p.stop),'stop')+tile('Target',fmt(p.target),'target')+'</div><div class="stats">'+stat('Risk',money(p.risk))+stat('Reward',money(p.reward))+stat('R/R',fmt(p.rr))+'</div><p class="small">Trigger: '+esc(p.condition)+'</p><p class="small">'+(!p.blocks?.length&&p.rr<2?'Meets minimum, below preferred 2:1. ':'')+'Not an entry signal.</p></div>').join(''):'<p class="small">No reliable recent market data. Refresh for planning levels.</p>')+'<p class="notice">Hypothetical levels, not orders. Breakout targets are volatility-based projections, not verified resistance/support. Recalculate risk at actual entry.</p></div>'}function forecastPanel(d){let f=d.forecast,r=d.forecast_replay;if(!f)return '<div class="range-panel"><h2>Next 3–5 minutes</h2><p class="small">Forecast unavailable — insufficient recent data.</p></div>';let hist=f.status==='HISTORICAL ONLY';let headline=hist?'HISTORICAL ONLY':f.direction==='WAIT'?'No strong move hypothesis':f.direction==='UP'?'↗ UP hypothesis':'↘ DOWN hypothesis';return '<div class="range-panel"><h2>Next 3–5 minutes · experimental</h2><p class="small">Current entry verdict: '+esc(d.entry_status)+'. Forecast cannot override it.</p><div class="scenario-status muted">'+headline+'</div><div class="three">'+tile('Evidence',esc(f.evidence)+'/100')+tile('Good move',fmt(f.threshold)+' pts')+tile('Adverse limit',fmt(f.adverse_limit)+' pts')+'</div><p class="small">'+(hist?'Bar-close hypothesis: '+esc(f.direction)+' · '+esc(f.age_seconds)+' sec old. Not a prediction from now.':'Experimental bar-close forecast · not a probability or trade signal.')+'</p>'+(f.reasons?.length?'<p class="small">'+esc(f.reasons.join(' · '))+'</p>':'')+(r?'<p class="small">Historical replay: '+esc(r.eligible)+' eligible bars · not live or independently validated.</p>'+[3,5].map(h=>{let x=r.results[String(h)];return '<div class="small">'+h+'m: '+x.good_moves+'/'+x.predictions+' good moves · '+x.directional_hits+'/'+x.predictions+' correct directions</div>'}).join(''):'')+'</div>'}function entryRoomPanel(d){let stale=d.age>20,pts=v=>v==null?'—':fmt(v)+' pts';function panel(c,label){c=c||{};let boundary=stale?null:c.level,room=stale?null:c.room,required=stale?null:c.required;let fallback=c.reference_kind==='rolling 30m extreme',estimate=c.required_kind==='illustrative volatility stop',range=c.reference_kind==='range edge',h=c.hierarchy||{};let note=stale?'Data too stale — levels unavailable.':fallback?'No major level ahead in available history. Rolling reference only — not a verified target.':c.block||(range?'Established range edge; setup target may be nearer.':'Room measured to major barrier; minor friction is separate.');let details='';if(!stale){let micro=h.micro,major=h.major,next=h.next_major;details='<div class="small" style="margin-top:8px">'+(micro?'Micro friction '+fmt(micro.level)+' · '+pts(micro.room)+' · not an automatic blocker':'No separate minor pivot before major level')+'</div>'+(major?'<div class="small">Major '+fmt(major.level)+' · '+esc(major.source)+(major.tests?' · '+major.tests+' separated test(s)':'')+'</div>':'')+'<div class="small">Next major: '+(next?fmt(next.level)+' · '+pts(next.room)+' from price':'Not established')+'</div>'}return '<div class="range-panel"><div class="small">'+esc(label)+(stale?'':fallback?' · ROLLING REFERENCE':range?' · RANGE EDGE':' · MAJOR STRUCTURE')+'</div><div class="three">'+tile('Boundary',boundary==null?'—':fmt(boundary))+tile('Room',pts(room))+tile(estimate&&!stale?'Required (est.)':'Required',pts(required))+'</div>'+details+'<p class="small">'+esc(note)+(!stale&&estimate?' Required is a volatility-based planning estimate; no valid structural stop established.':'')+(!stale&&c.risk>200?' Structural risk '+money(c.risk)+' exceeds limit.':'')+'</p></div>'}if(d.bias==='NEUTRAL'){return '<div class="small">NEUTRAL · BOTH DIRECTIONS FOR PLANNING ONLY</div>'+panel(d.entry_rooms?.LONG,'LONG · room to resistance')+panel(d.entry_rooms?.SHORT,'SHORT · room to support')}return panel(d.entry_rooms?.[d.bias]||d.entry_context,d.bias+' · room to '+(d.bias==='LONG'?'resistance':'support'))}function reversalPanel(d){let x=d.reversal;if(!x||d.age>20)return '';return '<div class="range-panel"><h2>Reversal detection</h2><div class="scenario-status amber">'+(x.side===1?'BULLISH':'BEARISH')+' · '+(x.confirmed?'STRUCTURE CONFIRMED':'WATCH — NOT CONFIRMED')+'</div><div class="three">'+tile('Evidence',esc(x.evidence)+'/100')+tile('Turning point',fmt(x.pivot))+tile('Reclaim level',fmt(x.boundary))+'</div><p class="small">Prior move '+fmt(x.prior_move)+' pts · rebound '+fmt(x.rebound)+' pts · '+(x.reclaimed?'Two closes beyond structure':'Await structure reclaim')+' · '+(x.higher_floor?'Swing held':'Swing not yet held')+'. Heuristic evidence, not probability. Entry verdict takes priority.</p></div>'}function expansionPanel(d){let x=d.expansion;if(!x||d.age>20)return '';return '<div class="range-panel"><h2>Directional expansion</h2><div class="small">'+(x.side===1?'Bullish':'Bearish')+' · 5m move '+fmt(x.net)+' pts · 10m efficiency '+Math.round(x.eff10*100)+'%</div><div class="three">'+tile('Pre-move boundary',fmt(x.boundary))+tile('Boundary status',x.accepted?'Accepted*':'Unconfirmed')+tile('Strategy','Retest watch')+'</div><p class="small">*Two completed closes beyond reference; held break reference retained up to 15 bars. Not proof of future continuation. Avoid chasing an extended move.</p></div>'}function render(d){let stale=d.age>20,delayed=d.age>2,tone=d.verdict==='FAVORABLE CANDIDATE'?'green':d.verdict==='DELAYED OBSERVATION'?'amber':'red';el('fresh').className='pill '+(stale?'red':delayed?'amber':'green');el('fresh').textContent=stale?'Stale data':delayed?'Delayed data':'Recent bar';let biasTone=d.bias==='LONG'?'green':d.bias==='SHORT'?'red':'amber';let frame=Object.entries(d.timeframes||{}).sort(([a],[b])=>parseInt(a,10)-parseInt(b,10)).map(([k,v])=>'<div class="frame">'+esc(k)+'<b class="'+(v==='UP'?'green':v==='DOWN'?'red':'amber')+'">'+(v==='UP'?'↑':v==='DOWN'?'↓':'→')+'</b><span class="small">'+esc(v)+'</span></div>').join('');el('main').innerHTML='<div class="small">ENTRY READINESS · PRIMARY VERDICT</div><div class="verdict '+(d.setup?.valid?'green':'amber')+'">'+esc(d.entry_status)+'</div>'+entryRoomPanel(d)+gauge(d.score)+'<div class="small">Market score describes conditions, not entry permission.</div><div class="small">Raw score '+esc(d.raw_score)+' · 3–10m momentum '+esc(d.pressure?.direction)+' ('+esc(d.direction_strength)+'/100 strength)</div><div class="tags"><span class="pill '+biasTone+'">'+(d.bias==='LONG'?'↗ ':d.bias==='SHORT'?'↘ ':'→ ')+'Bias: '+esc(d.bias)+'</span><span class="pill">'+esc(d.regime)+'</span></div><div class="quote">ES '+fmt(d.price)+'</div><div class="small">Completed bar '+esc(d.age)+' min old · '+(d.bar_time?esc(new Date(d.bar_time*1000).toLocaleTimeString([], {hour:'numeric',minute:'2-digit',timeZone:'America/New_York'}))+' ET':'')+'</div><div class="frames">'+frame+'</div>'+reversalPanel(d)+expansionPanel(d)+forecastPanel(d)+rangePanel(d.range_info);let x=d.setup||{},complete=x.entry!=null&&x.stop!=null&&x.target!=null,reward=x.target!=null&&x.entry!=null?Math.abs(x.target-x.entry)*50:null;el('setup').innerHTML='<h2><span class="section-icon">◎</span>'+(d.strategy==='RANGE'?'Range scalp scenario':'Potential trade scenario')+'</h2><div class="scenario-status '+(x.valid?'green':'red')+'">'+esc(d.entry_status)+'</div><div class="small">Risk limit USD '+esc(x.max_risk??200)+' · Minimum R/R '+esc(x.min_rr??1.5)+':1 · Preferred '+esc(x.preferred_rr??2)+':1</div>'+(!x.valid?rejectionReasons(d.reasons):'')+(complete&&!stale?'<div class="three">'+tile(x.valid?'Reference':'Diagnostic only',fmt(x.entry),'entry')+tile('Stop',fmt(x.stop),'stop')+tile(x.target_kind||'Target',fmt(x.target),'target')+'</div><div class="stats">'+stat('Planned risk',money(x.risk))+stat('Potential reward',money(reward))+stat('Reward / risk',fmt(x.rr))+'</div>':'')+'<div class="notice">Illustrative levels, before fees and slippage. '+(x.valid?'Verify data and news before considering any trade.':'Rejected levels are diagnostic only, not an entry signal.')+'</div>'+tradePlans(d);let weights=d.strategy==='REVERSAL'?{'Reversal evidence':30,'Structure':25,'Volatility':20,'Trade room':15,'Participation':10}:d.strategy==='RANGE'?{'Range stability':30,'Structure':25,'Volatility':20,'Trade room':15,'Participation':10}:{'Trend':30,'Structure':25,'Volatility':20,'Trade room':15,'Participation':10};el('breakdown').innerHTML='<h2><span class="section-icon">▥</span>Score breakdown</h2>'+Object.entries(weights).map(([k,max])=>{let v=d.score==null?null:d.components?.[k],pct=v==null?0:Math.max(0,Math.min(100,v/max*100));return '<div class="score-row"><span>'+esc(k==='Trend'?'Trend alignment':k)+'</span><div class="track" role="meter" aria-label="'+esc(k)+'" aria-valuemin="0" aria-valuemax="'+max+'" aria-valuenow="'+(v??0)+'"><div class="fill" style="width:'+pct+'%"></div></div><span>'+(v??'—')+'/'+max+'</span></div>'}).join('')+'<div class="small">Raw component total '+esc(d.component_total)+' · displayed score smoothed across completed bars, risk override may lower it · not a probability</div>';let reasons=d.reasons||[];el('radar').innerHTML='<h2 class="risk-title">◇ Risk radar</h2>'+(reasons.length?reasons.map(s=>'<div class="risk-item"><i>!</i><span>'+esc(s)+'</span></div>').join(''):'<p class="small">No measured blockers. Confirmation still required.</p>')+'<div class="risk-item"><i>!</i><span>News: '+esc(d.news)+'</span></div>';el('levels').innerHTML='<h2><span class="section-icon">▤</span>Key levels</h2><div class="levels">'+[['VWAP (RTH)',d.vwap],['Prior RTH high',d.prior_high],['Prior RTH low',d.prior_low],['Opening high',d.opening_high],['Opening low',d.opening_low],[d.range_info?'Range support':'Major support',d.support],[d.range_info?'Range resistance':'Major resistance',d.resistance],['Micro support',d.level_hierarchy?.SHORT?.micro?.level],['Micro resistance',d.level_hierarchy?.LONG?.micro?.level],['Next major support',d.level_hierarchy?.SHORT?.next_major?.level],['Next major resistance',d.level_hierarchy?.LONG?.next_major?.level],['Rolling 30m low',d.rolling_low],['Rolling 30m high',d.rolling_high],['1m mean range',d.volatility],['Volatility ratio',d.volatility_ratio]].map(([k,v])=>tile(k,fmt(v)+(k==='Volatility ratio'&&v!=null?'×':''))).join('')+'</div><p class="notice">Opening range: first 15 minutes of regular trading. Major levels use broad swing rejection, separated repeat tests or session references. Minor pivots are informational. Range edges remain separate. All thresholds are heuristic; levels are not guaranteed barriers. Missing levels are shown as —.</p>'}let busy=false;async function refresh(){if(busy)return;busy=true;el('refreshBtn').disabled=true;restore();try{let r=await fetch('/api',{cache:'no-store'}),d=await r.json();if(!r.ok||d.error)throw Error(d.error||'Request failed');if(d.ui_version&&d.ui_version!=='ranked-levels-v15'){location.reload();return}render(d)}catch(e){el('fresh').className='pill red';el('fresh').textContent='Unavailable';el('main').innerHTML=gauge(null)+'<div class="verdict red">WAIT — DATA UNAVAILABLE</div><p class="small">No current market analysis. Refresh to retry.</p>';['setup','breakdown','radar','levels'].forEach(id=>{el(id).innerHTML='<h2>'+({setup:'Potential trade scenario',breakdown:'Score breakdown',radar:'Risk radar',levels:'Key levels'}[id])+'</h2><p class="small">Unavailable — no current data.</p>'})}finally{busy=false;el('refreshBtn').disabled=false}}refresh();setInterval(refresh,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});</script></body></html>""",mimetype='text/html',headers={'Cache-Control':'no-store, max-age=0'})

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
 c.execute('CREATE TABLE IF NOT EXISTS subscriptions (endpoint TEXT PRIMARY KEY, payload TEXT, last REAL DEFAULT 0, bias TEXT DEFAULT "", score_seen INTEGER, score_bar INTEGER)')
 # Existing installs may have the earlier schema.
 for name in ('score_seen','score_bar'):
  if name not in {r[1] for r in c.execute('PRAGMA table_info(subscriptions)')}:
   try: c.execute('ALTER TABLE subscriptions ADD COLUMN '+name+' INTEGER')
   except sqlite3.OperationalError:
    if name not in {r[1] for r in c.execute('PRAGMA table_info(subscriptions)')}: raise
 return c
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
def score_tier(score):
 if score is None: return 0
 return 2 if score>70 else 1 if score>55 else 0
def notification_candidate(d,previous):
 score=d.get('score')
 age=d.get('age',99)
 if score is None or age>20: return None
 tier=score_tier(score)
 if tier<=score_tier(previous): return None
 title='STRONG CONDITIONS — above 70' if tier==2 else 'HEADS-UP — above 55'
 body=f"{title} | Score {score}/100 | {d.get('bias','NEUTRAL')} | {entry_status(d)}"
 if previous is not None: body+=f" | Previous {previous}"
 forecast=d.get('forecast') or {}
 if forecast:
  body+=f" | Experimental hypothesis (not entry): {forecast.get('direction','WAIT')}"
 if age>2: body=f"DELAYED ({age} min) | "+body
 return body+' | Observation only, verify live chart.'
def monitor():
 app.logger.warning('Market Weather push monitor started — thresholds >55 and >70')
 while True:
  try:
   now=datetime.now(ZoneInfo('America/New_York'))
   regular=now.weekday()<5 and 570<=now.hour*60+now.minute<960
   if public and regular:
    with db() as c: rows=c.execute('SELECT endpoint,payload,score_seen,score_bar FROM subscriptions').fetchall()
    if not rows: app.logger.warning('Push check: no registered subscriptions')
    if rows:
     with app.app_context():
      response=api()
      d=response.get_json() if not isinstance(response,tuple) else {}
     score=d.get('score'); bar=d.get('bar_time')
     app.logger.warning('Push check: subscriptions=%d score=%s age=%s tier=%d',len(rows),score,d.get('age'),score_tier(score))
     for endpoint,payload,seen,seen_bar in rows:
      if score is None or bar is None or d.get('age',99)>20 or (seen_bar is not None and bar<=seen_bar): continue
      if seen_bar is not None and bar-seen_bar>20*60: seen=None
      alert=notification_candidate(d,seen)
      try:
       if alert:
        send_push(json.loads(payload),alert,tag=f'mw-threshold-{bar}')
        app.logger.warning('Threshold alert accepted: previous=%s current=%s tier=%d bar=%s',seen,score,score_tier(score),bar)
       with db() as c: c.execute('UPDATE subscriptions SET score_seen=?,score_bar=? WHERE endpoint=?',(score,bar,endpoint))
      except WebPushException as e:
       app.logger.warning('Push provider response status=%s',e.response.status_code if e.response is not None else 'unknown')
       if e.response is not None and e.response.status_code in (404,410):
        with db() as c: c.execute('DELETE FROM subscriptions WHERE endpoint=?',(endpoint,))
       else: app.logger.warning('Push delivery failed')
      except Exception: app.logger.exception('Subscription alert error')
  except Exception: app.logger.exception('Push monitor error')
  time.sleep(60)
if public:
 threading.Thread(target=monitor,daemon=True,name='market-push').start()

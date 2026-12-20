"""Synthesize a DC sensor low-pass from endpoints and a component pool, without a netlist."""
import argparse
from collections import Counter
from itertools import product
import json
from math import ceil, exp, isfinite, log, log10, pi, prod, sqrt
from pathlib import Path
import sys

if __package__:
    from .check_schematic import read_json, require, text
else:
    from check_schematic import read_json, require, text


NUMERIC = {'supply_v','load_ohm','load_pf','temperature_c','max_dc_error_mv','pass_hz',
           'max_pass_db','stop_hz','stop_end_hz','min_stop_db','max_overshoot_pct','settle_1pct_ms'}
POOLS = ('gain_resistors','filter_resistors','filter_capacitors')


def number(x):
    return type(x) in (float,int) and isfinite(x)


def validate(b,p):
    require(set(b)==NUMERIC|{'signal','input_v','output_v','source_ohm'},'check brief fields and units')
    require(text(b['signal']) and all(number(b[k]) for k in NUMERIC),'invalid signal or metric')
    require(all(b[k]>0 for k in NUMERIC-{'temperature_c','load_pf','max_overshoot_pct'})
            and min(b['load_pf'],b['max_overshoot_pct'])>=0,'invalid limits')
    for key in ('input_v','output_v','source_ohm'):
        pair=b[key]
        require(isinstance(pair,list) and len(pair)==2 and all(map(number,pair)),key)
    require(b['input_v'][0]<b['input_v'][1] and 0<=b['source_ohm'][0]<=b['source_ohm'][1],
            'input and source bounds')
    require(b['pass_hz']<b['stop_hz']<=b['stop_end_hz'] and b['max_pass_db']<b['min_stop_db'],
            'invalid band edges or attenuation targets')
    require(set(p)==set(POOLS)|{'offset_limit_mv','headroom_v'} and
            all(number(p[k]) and p[k]>=0 for k in ('offset_limit_mv','headroom_v')),'invalid pool')
    seen=set()
    for k in POOLS:
        require(isinstance(p[k],list) and p[k],k)
        for v,tol,sku in p[k]:
            require(number(v) and v>0 and number(tol) and 0<=tol<100 and text(sku)
                    and sku not in seen,'invalid or ambiguous pool member '+str(sku))
            seen.add(sku)


def bounds(b):
    fp,fs=b['pass_hz'],b['stop_hz']
    ap,as_=b['max_pass_db'],b['min_stop_db']
    a,s=10**(ap/10)-1,10**(as_/10)-1
    n=ceil(log(s/a)/(2*log(fs/fp)))
    return dict(butterworth_min_order=n,
                one_pole_hz=[fp/sqrt(a),fs/sqrt(s)],
                equal_buffered_poles_hz=[fp/sqrt(10**(ap/20)-1),fs/sqrt(10**(as_/20)-1)],
                butterworth_2_hz=[fp/a**0.25,fs/s**0.25])


def response(b,a,d):
    """H/Hdc = 1/(1+d*s+a*s^2). Include any interior peak and the stop-band minimum."""
    require(a>=0 and d>0,'unstable or nonphysical denominator')
    def db(f):
        w=2*pi*f
        return -10*log10((1-a*w*w)**2+(w*d)**2)
    peak=sqrt(max(0,2*a-d*d)/2)/a/(2*pi) if a else 0
    fp,fs,end=b['pass_hz'],b['stop_hz'],b['stop_end_hz']
    pass_db=max(abs(db(fp)),abs(db(min(peak,fp))))
    stop_db=-max(db(fs),db(min(max(fs,peak),end)))
    if a:
        f0,q=1/(2*pi*sqrt(a)),sqrt(a)/d
        if q>0.5:
            z=1/(2*q)
            overshoot=100*exp(-pi*z/sqrt(1-z*z))
            settle=log(100/sqrt(1-z*z))*2*a/d
        else:
            # Bound a monotone step by the response of two copies of its slowest pole.
            settle=6.64*(d+sqrt(max(0,d*d-4*a)))/2
            overshoot=0
    else:
        f0,q,overshoot,settle=1/(2*pi*d),None,0,log(100)*d
    return dict(f0_hz=f0,q=q,pass_db=pass_db,stop_db=stop_db,
                overshoot_pct=overshoot,settle_bound_ms=settle*1000)


def variants(parts):
    for signs in product((-1,1),repeat=len(parts)):
        yield {k:v*(1+s*t/100) for (k,(v,t,_)),s in zip(parts.items(),signs)}


def evaluate(b,p,kind,x,rs):
    gain=1+x['R1']/x['R2']
    split=kind=='gain_then_unity_sk'
    k=1 if split else gain
    r=x['R3']+(0 if split else rs)
    if kind=='rc_then_gain':
        a,d=0,r*x['C2']
    else:
        a=r*x['R4']*x['C1']*x['C2']
        d=(r+x['R4'])*x['C2']+(1-k)*r*x['C1']
    if d<=0:
        return None,'nonpositive_damping'
    m=response(b,a,d)
    vos=(gain+int(split))*p['offset_limit_mv']
    lo,hi=[v*gain for v in b['input_v']]
    m['dc_mv']=max(abs(y-v)*1000 for y,v in zip((lo,hi),b['output_v']))+vos
    margin=(hi-lo)*m['overshoot_pct']/100+vos/1000
    m['rail_v']=min(lo,b['supply_v']-hi)-margin
    m['gain']=gain
    for bad,reason in ((m['dc_mv']>b['max_dc_error_mv'],'dc_mv'),
                       (m['rail_v']<p['headroom_v'],'swing'),
                       (m['pass_db']>b['max_pass_db'],'pass_db'),
                       (m['stop_db']<b['min_stop_db'],'stop_db'),
                       (m['overshoot_pct']>b['max_overshoot_pct'],'overshoot'),
                       (m['settle_bound_ms']>b['settle_1pct_ms'],'settling')):
        if bad:
            return m,reason
    return m,None


def assess(b,p,kind,parts):
    split=kind=='gain_then_unity_sk'
    sources=[0] if split else sorted(set(b['source_ohm']))
    center={k:row[0] for k,row in parts.items()}
    nominal,why=evaluate(b,p,kind,center,max(sources))
    if why:
        return None,'nominal_'+why
    metrics={}
    count=0
    for x in variants(parts):
        for rs in sources:
            m,why=evaluate(b,p,kind,x,rs)
            if why:
                return None,'corner_'+why
            count+=1
            for key in ('pass_db','stop_db','overshoot_pct','settle_bound_ms','rail_v','dc_mv'):
                sign=-1 if key in ('stop_db','rail_v') else 1
                if key not in metrics or sign*m[key]>sign*metrics[key]['value']:
                    metrics[key]=dict(value=m[key],values=x)
                    if not split:
                        metrics[key]['source_ohm']=rs
    return dict(topology=kind,parts=parts,nominal=nominal,corners=count,extrema=metrics),None


def loading(b,m,parts):
    """Requirements on the next part choice. Not an amplifier stability verdict."""
    x={r:t[0] for r,t in parts.items()}
    peak=b['input_v'][1]*m['gain']
    slope=pi*b['pass_hz']*(b['input_v'][1]-b['input_v'][0])*m['gain']
    i=peak/(x['R1']+x['R2'])
    return dict(output_load_peak_ua=peak/b['load_ohm']*1e6,
                feedback_peak_ua=i*1e6,feedback_loss_mw={r:i*i*x[r]*1e3 for r in ('R1','R2')},
                full_scale_sine_slew_v_per_us=slope*1e-6,
                external_cap_sine_peak_ua=b['load_pf']*1e-6*slope,
                condition='Nominal DC high endpoint and full-scale sine at pass edge. Excludes filter currents and steps.')


def solve(b,p):
    validate(b,p)
    i,j=b['input_v']
    u,v=b['output_v']
    g=(v-u)/(j-i)
    bias=u-i*g
    result=dict(gain=g,intercept_v=bias,bounds=bounds(b),families={},selected=None)
    def stop(reason):
        return dict(result,next_action=reason)
    if b['signal']!='single_ended_dc':
        return stop('Establish common mode, bias paths and CMRR. Compare differential and instrumentation inputs.')
    if g<=0:
        return stop('Resolve polarity and reference. Evaluate an inverting or differential stage.')
    if min(i,u)<0 or max(j,v)>b['supply_v']:
        return stop('Resolve input and output rail violations before choosing an amplifier.')
    if abs(bias)>1e-10:
        if g>1:
            ref=bias/(1-g)
            result.update(potential_lower_arm_reference_v=ref,within_supply=0<=ref<=b['supply_v'])
            if ref<0:
                # Mix Vin and a positive reference at the non-inverting input, assuming ideal sources.
                k=g+bias/b['supply_v']
                result['positive_reference_option']=dict(reference_v=b['supply_v'],gain=k,
                    input_weight=g/k,reference_weight=1-g/k,
                    constraint='Account for source impedance, supply noise, tolerance and the filter pole before selection.')
        return stop('Level translation required. Check reference range, impedance, drift and startup.')
    if g<=1:
        return stop('Compare a follower and a loaded attenuator. Include source and load impedances.')
    if result['bounds']['butterworth_min_order']>2:
        result['order_note']='Second-order Butterworth insufficient. Also test non-Butterworth Q.'
    all_ok=[]
    target=sqrt(prod(result['bounds']['butterworth_2_hz']))
    for kind in ('rc_then_gain','gain_sk','gain_then_unity_sk'):
        rejected=Counter()
        feasible=[]
        refs=['R1','R2','R3','C2']
        pools=[p[POOLS[0]]]*2+[p[POOLS[1]],p[POOLS[2]]]
        if kind!='rc_then_gain':
            refs+=['R4','C1']
            pools+=[p[POOLS[1]],p[POOLS[2]]]
        for choices in product(*pools):
            row,why=assess(b,p,kind,dict(zip(refs,choices)))
            if why:
                rejected[why]+=1
                continue
            m=row['nominal']
            # Explicit preference for fewer channels and SKUs, then flat response and centered f0.
            row['rank']=[1+int(kind=='gain_then_unity_sk'),len(refs),
                         len(set(r[2] for r in choices)),round(abs((m['q'] or 0)-sqrt(0.5)),12),
                         abs(log(m['f0_hz']/target)),m['dc_mv']]
            feasible.append(row)
        feasible.sort(key=lambda x:x['rank'])
        result['families'][kind]=dict(feasible=len(feasible),first_failure=dict(rejected),
                                      best=feasible[0] if feasible else None)
        all_ok.extend(feasible)
    if not all_ok:
        return stop('Expand component values or filter families, review gain accuracy and order. No viable pool match.')
    result['selected']=min(all_ok,key=lambda x:x['rank'])
    result['drive_requirements']=loading(b,result['selected']['nominal'],result['selected']['parts'])
    result['searched']=sum(row['feasible']+sum(row['first_failure'].values()) for row in result['families'].values())
    result['coverage']='Ideal transfer and endpoint corners only. Qualify source, load, amplifier and temperature separately.'
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('brief',type=Path)
    ap.add_argument('pool',type=Path)
    ap.add_argument('--out',required=True,type=Path)
    args=ap.parse_args()
    try:
        b,bh=read_json(args.brief)
        p,ph=read_json(args.pool)
        r=solve(b,p)
        with args.out.open('x',encoding='utf-8') as f:
            json.dump(dict(brief_sha256=bh,pool_sha256=ph,**r),f,ensure_ascii=False,indent=2,allow_nan=False)
        print(r['selected']['topology'] if r['selected'] else r['next_action'])
        return 0 if r['selected'] else 1
    except (OSError,KeyError,TypeError,ValueError,ArithmeticError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())

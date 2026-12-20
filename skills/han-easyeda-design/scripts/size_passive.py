"""Worst-case static and settling checks for single pulls and a loaded RC pole."""
from math import isfinite, log, log1p, pi
from itertools import product

if __package__:
    from .check_schematic import require,identifier
else:
    from check_schematic import require,identifier


def number(x,name,zero=False):
    require(type(x) in (int,float) and isfinite(x) and (x>=0 if zero else x>0),
            f'{name}: expected a finite {"nonnegative" if zero else "positive"} value')
    return x


def band(spec,key,zero=False):
    xs=spec[key]
    require(isinstance(xs,list) and len(xs)==2, f'{key}: expected [min,max]')
    low,high=(number(x,key,zero) for x in xs)
    require(low<=high,f'{key}: reversed limits')
    return low,high


def options(spec,key):
    xs=spec[key]
    require(isinstance(xs,list) and xs, f'{key}: expected candidates')
    result=[number(x,key) for x in xs]
    require(len(set(result))==len(result),f'{key}: duplicate candidates')
    return result


def fields(spec,names):
    required=set(names.split())|{'kind','ref','tol_pct','candidates_ohm','max_power_mw'}
    require(spec.keys()==required,f"unexpected or missing fields: {sorted(required ^ spec.keys())}")
    require(identifier(spec['ref']),'invalid resistor reference')
    tol=number(spec['tol_pct'],'tol_pct',True)/100
    require(tol<1,'tol_pct must be below 100')
    return tol,number(spec['max_power_mw'],'max_power_mw')


def _pull(s):
    tol,budget=fields(s,'direction rail_v vil_max_v vih_min_v margin_v leakage_ua driver_level_v '
                        'driver_ma node_pf deadline_us')
    require(s['direction'] in ('up','down'),'direction: expected up or down')
    up=s['direction']=='up'
    vl,vh=band(s,'rail_v')
    vil=number(s['vil_max_v'],'vil_max_v')
    vih=number(s['vih_min_v'],'vih_min_v')
    margin=number(s['margin_v'],'margin_v',True)
    require(vil<vih and vil>margin,'invalid input thresholds or margin')
    level=number(s['driver_level_v'],'driver_level_v',True)
    require(level<=(vh if up else vl),'driver_level_v outside common supply range at worst rail')
    leakage=number(s['leakage_ua'],'leakage_ua',True)*1e-6
    driver=number(s['driver_ma'],'driver_ma')
    cap=number(s['node_pf'],'node_pf')
    deadline=number(s['deadline_us'],'deadline_us')
    target=vih+margin if up else vil-margin
    opposite_margin=vil-margin-level if up else level-vih-margin
    rows=[]
    for r in options(s,'candidates_ohm'):
        low,high=r*(1-tol),r*(1+tol)
        final=vl-leakage*high if up else leakage*high
        headroom=final-target if up else target-final
        current=1000*(vh/low+leakage)
        power=1000*vh*vh/low
        reasons=[]
        delay=None
        if headroom<=0:
            reasons.append('idle threshold unreachable at worst leakage')
        else:
            # Released from the opposite rail with leakage opposing the pull.
            span=target if up else vh-target
            delay=high*cap*1e-6*log1p(span/headroom)
            if delay>deadline:
                reasons.append('threshold reached after deadline_us')
        if opposite_margin<0:
            reasons.append('driven level violates input margin')
        if current>driver:
            reasons.append('driver_ma exceeded')
        if power>budget:
            reasons.append('max_power_mw exceeded')
        rows.append({'values_ohm':{s['ref']:r},'pass':not reasons,'reasons':reasons,
                     'idle_worst_v':final,'idle_margin_v':headroom,'driven_margin_v':opposite_margin,
                     'driver_max_ma':current,'power_max_mw':{s['ref']:power},'threshold_us':delay})
    return {'candidates':rows,'pending':['external drivers, internal pulls and power-up sampling']}


def _rc(s):
    tol,budget=fields(s,'cap_ref candidates_pf effective_factor stray_pf source_ohm load_ohm '
                        'cutoff_hz min_dc_gain error_pct max_settle_us step_v max_peak_ma cap_limit_v')
    require(identifier(s['cap_ref']) and s['ref']!=s['cap_ref'],'invalid capacitor reference')
    sl,sh=band(s,'source_ohm',True)
    ll,lh=(None,None) if s['load_ohm'] is None else band(s,'load_ohm')
    gl,gh=band(s,'effective_factor')
    cl,ch=band(s,'stray_pf',True)
    fl,fh=band(s,'cutoff_hz')
    for k in ('min_dc_gain','max_settle_us','error_pct','step_v','max_peak_ma','cap_limit_v'):
        number(s[k],k)
    require(s['min_dc_gain']<=1 and s['error_pct']<100,'invalid gain or settling band')
    rows=[]
    def parallel(a,b):
        return a if b is None else a/(1+a/b)
    for r,c in product(options(s,'candidates_ohm'),options(s,'candidates_pf')):
        lo,hi=r*(1-tol),r*(1+tol)
        a,b=lo+sl,hi+sh
        cmin,cmax=gl*c+cl,gh*c+ch
        tmin=parallel(a,ll)*cmin*1e-12
        tmax=parallel(b,lh)*cmax*1e-12
        fmin,fmax=1/(2*pi*tmax),1/(2*pi*tmin)
        gain=1 if ll is None else 1/(1+b/ll)
        settle=tmax*1e6*log(100/s['error_pct'])
        peak=1000*s['step_v']/a
        # At t=0+ the shunt capacitor holds the initial voltage. Power peaks
        # at the source resistance if that point lies in the resistor band.
        worst=min(hi,max(lo,sl))
        power=1000*worst*(s['step_v']/(worst+sl))**2
        reasons=[]
        if fmin<fl or fmax>fh: reasons.append('cutoff_hz outside band')
        if gain<s['min_dc_gain']: reasons.append('loaded gain below min_dc_gain')
        if settle>s['max_settle_us']: reasons.append('max_settle_us exceeded')
        if peak>s['max_peak_ma']: reasons.append('max_peak_ma exceeded')
        if power>budget: reasons.append('max_power_mw exceeded')
        if s['step_v']>s['cap_limit_v']: reasons.append('cap_limit_v exceeded')
        rows.append({'values_ohm':{s['ref']:r},'values_pf':{s['cap_ref']:c},
                     'pass':not reasons,'reasons':reasons,'cutoff_hz':[fmin,fmax],
                     'dc_gain_min':gain,'settling_max_us':settle,'peak_ma':peak,
                     'power_max_mw':{s['ref']:power},'effective_pf':[cmin,cmax]})
    return {'candidates':rows,'pending':['load model, real step response and capacitor derating']}


def evaluate(spec):
    require(isinstance(spec,dict) and spec.get('kind') in ('pull_resistor','rc_lowpass'),
            'expected pull_resistor or rc_lowpass')
    return _pull(spec) if spec['kind']=='pull_resistor' else _rc(spec)

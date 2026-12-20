"""Single-rail I2C pull-ups and unidirectional, two-terminal surge clamps."""
from fractions import Fraction
from math import isfinite, log1p
import re

if __package__:
    from .check_schematic import identifier, require
else:
    from check_schematic import identifier, require


def _fields(obj, keys, optional=()):
    required = set(keys.split())
    require(isinstance(obj, dict), "expected an object")
    require(required <= obj.keys(), f"missing fields {sorted(required-obj.keys())}")
    extra = obj.keys()-required-set(optional)
    require(not extra, f"unknown fields {sorted(map(str,extra))}")


def _num(x, label, *, zero=False, signed=False):
    require(type(x) in (int,float) and isfinite(x), f"{label}: expected finite number")
    require(signed or x>0 or (zero and x==0), f"{label}: out of range")
    return Fraction(str(x))


def _pair(obj, key, *, signed=False, ordered=False):
    v = obj[key]
    require(isinstance(v,list) and len(v)==2, f"{key}: need two numbers")
    a,b = (_num(x,key,signed=signed) for x in v)
    require(not ordered or a<=b, f"{key}: reversed range")
    return a,b


def _tol(obj):
    t = _num(obj['tol_pct'],'tol_pct',zero=True)/100
    require(t<1, 'tol_pct must be less than 100')
    return t


def _rank_row(choice, reasons, **metrics):
    return {**choice, "pass":not reasons, "reasons":reasons, **metrics}


# NXP UM10204 Rev. 7.0 Table 11. Clock in kHz, lumped C in pF, tr in ns.
MODES = {"standard":(100,400,0,1000), "fast":(400,400,20,300),
         "fast_plus":(1000,550,0,120)}


def _i2c(s):
    _fields(s, 'kind ref mode clock_khz supply_v vol_max_v iol_ma leakage_ua '
               'bus_pf candidates_ohm tol_pct max_power_mw', ['parallel_ohm'])
    ref = s['ref']
    mode = s['mode']
    require(isinstance(mode,str) and mode in MODES, 'expected standard, fast or fast_plus')
    freq_limit,cap_limit,rise_min,rise_max = MODES[mode]
    vl,vh = _pair(s,'supply_v',ordered=True)
    cl,ch = _pair(s,'bus_pf',ordered=True)
    vol = _num(s['vol_max_v'],'vol_max_v')
    require(vl>2 and vol<=Fraction(2,5), 'model needs VDD > 2 V and VOL ≤ 0.4 V')
    sink = _num(s['iol_ma'],'iol_ma')
    leakage = _num(s['leakage_ua'],'leakage_ua',zero=True)/1000000
    budget = _num(s['max_power_mw'],'max_power_mw')
    freq = _num(s['clock_khz'],'clock_khz')
    t = _tol(s)
    parallel = s.get('parallel_ohm',[])
    require(isinstance(parallel,list),'parallel_ohm must be a list')
    gmin = gmax = Fraction(0)
    for branch in parallel:
        _fields(branch,'ohm tol_pct')
        r = _num(branch['ohm'],'parallel ohm')
        u = _tol(branch)
        gmin += 1/(r*(1+u))
        gmax += 1/(r*(1-u))
    options = s['candidates_ohm']
    require(isinstance(options,list) and options,'need candidates_ohm')
    values = [_num(x,'candidates_ohm') for x in options]
    require(len(set(values))==len(values),'duplicate candidate resistance')
    rows = []
    for r in values:
        reasons = []
        if freq>freq_limit:
            reasons.append('clock exceeds mode limit')
        if ch>cap_limit:
            reasons.append('bus capacitance exceeds mode limit')
        rlo = 1/(1/(r*(1-t))+gmax)
        rhi = 1/(1/(r*(1+t))+gmin)
        at_vol = 1000*((vh-vol)/rlo+leakage)
        if at_vol>sink:
            reasons.append('sink current at VOL exceeds iol_ma')
        power = 1000*vh**2/(r*(1-t))
        if power>budget:
            reasons.append('pull-up exceeds max_power_mw at 0 V')
        # Solve C*dV/dt = (VDD - V)/R ± I between 0.3 VDD and 0.7 VDD.
        # Worst high and low timing corners both use minimum VDD.
        headroom = 3*vl/10-rhi*leakage
        fastest = float(rlo*cl/1000)*log1p(float((4*vl/10)/(3*vl/10+rlo*leakage)))
        slowest = None
        if headroom<=0:
            reasons.append('cannot reach 0.7 VDD under worst leakage')
        else:
            slowest = float(rhi*ch/1000)*log1p(float((4*vl/10)/headroom))
            if slowest>rise_max:
                reasons.append('rise time too long')
        if fastest<rise_min:
            reasons.append('rise time too short')
        if headroom<vl/5:
            reasons.append('high-level noise margin below 0.2 VDD')
        rows.append(_rank_row({'values_ohm':{ref:r}}, reasons,
            effective_ohm=[rlo,rhi], rise_ns=[fastest,slowest],
            sink_at_vol_ma=at_vol, sink_margin_ma=sink-at_vol,
            high_margin_v=headroom, power_max_mw={ref:power}))
    return dict(candidates=rows, mode=mode, rise_limits_ns=[rise_min,rise_max],
                bus_limit_pf=cap_limit, scope='passive pull-ups, one line, shared VDD > 2 V',
                pending=['device thresholds and maximum clock', 'fall time, setup and hold, powered-off states'])


WAVES = ('8/20us','10/1000us')


def _tvs(s):
    _fields(s,'kind ref waveform temperature_c prebias_v signal_max_v peak_a '
              'pin_limits_v overshoot_v cap_budget_pf leak_budget_ua candidates')
    ref = s['ref']
    require(s['waveform'] in WAVES,'expected 8/20us or 10/1000us surge')
    temp = _num(s['temperature_c'],'temperature_c',signed=True)
    pre = _num(s['prebias_v'],'prebias_v',zero=True)
    signal = _num(s['signal_max_v'],'signal_max_v')
    require(pre<=signal,'prebias_v exceeds normal signal range')
    pos,neg = _pair(s,'peak_a')
    min_v,max_v = _pair(s,'pin_limits_v',signed=True)
    require(min_v<0 and max_v>=signal,'pin_limits_v must bracket the working range')
    extra = _num(s['overshoot_v'],'overshoot_v',zero=True)
    cap = _num(s['cap_budget_pf'],'cap_budget_pf')
    leak = _num(s['leak_budget_ua'],'leak_budget_ua',zero=True)
    options = s['candidates']
    require(isinstance(options,list) and options,'need candidates')
    rows,seen = [],set()
    for d in options:
        _fields(d,'supplier_part basis waveform temperature_c prebias_v vrwm_v '
                  'rated_peak_a clamp_at_a clamp_max_v cap_max_pf leak_max_ua',
                  ('vbr_max_v','rdyn_max_ohm'))
        code = d['supplier_part']
        require(isinstance(code,str) and re.fullmatch(r'C[0-9]+',code),'need Supplier Part C + digits')
        require(code not in seen,'duplicate Supplier Part')
        seen.add(code)
        require(d['basis'] in ('limit','typical','estimate'),'expected limit, typical or estimate')
        low,high = _pair(d,'temperature_c',ordered=True,signed=True)
        bias = _num(d['prebias_v'],'prebias_v',zero=True)
        standoff = _num(d['vrwm_v'],'vrwm_v')
        rated = _pair(d,'rated_peak_a')
        test = _pair(d,'clamp_at_a')
        cp,cn = _pair(d,'clamp_max_v')
        cmax = _num(d['cap_max_pf'],'cap_max_pf')
        lmax = _num(d['leak_max_ua'],'leak_max_ua',zero=True)
        reasons = []
        if d['basis']!='limit':
            reasons.append('typical or estimated data cannot establish limits')
        require(isinstance(d['waveform'],str) and d['waveform'].strip(),'missing waveform')
        if d['waveform']!=s['waveform']:
            reasons.append('waveform mismatch')
        if not low<=temp<=high or pre!=bias:
            reasons.append('temperature or prebias not covered')
        if test!=(pos,neg):
            reasons.append('clamping current mismatch, no extrapolation')
        if rated[0]<pos or rated[1]<neg:
            reasons.append('rated peak current exceeded')
        if standoff<signal:
            reasons.append('VRWM below signal_max_v')
        if cp<standoff:
            reasons.append('positive clamp below VRWM, verify data')
        if cmax>cap:
            reasons.append('capacitance exceeds budget')
        if lmax>leak:
            reasons.append('leakage exceeds budget')
        metrics = dict(standoff_margin_v=standoff-signal,cap_margin_pf=cap-cmax,
                       leak_margin_ua=leak-lmax)
        # These two properties are optional, and never substitute for measured
        # limits at the correct current, waveform, prebias and temperature.
        require(('vbr_max_v' in d)==('rdyn_max_ohm' in d),'supply both VBR and Rdyn')
        if 'vbr_max_v' in d:
            vbr = _num(d['vbr_max_v'],'vbr_max_v')
            slope = _num(d['rdyn_max_ohm'],'rdyn_max_ohm',zero=True)
            if vbr<standoff:
                reasons.append('VBR below VRWM, verify data')
            if d['waveform']==s['waveform'] and test==(pos,neg):
                metrics['linear_check_v'] = vbr+pos*slope
                cp = max(cp,metrics['linear_check_v'])
        if d['waveform']==s['waveform'] and test==(pos,neg) and low<=temp<=high and pre==bias:
            metrics['pin_range_v'] = [-cn-extra,cp+extra]
            metrics['pin_margin_v'] = [-cn-extra-min_v,max_v-cp-extra]
            if metrics['pin_margin_v'][0]<0:
                reasons.append('negative pin limit exceeded')
            if metrics['pin_margin_v'][1]<0:
                reasons.append('positive pin limit exceeded')
        rows.append(_rank_row({'supplier_parts':{ref:code}},reasons,**metrics))
    return dict(candidates=rows,scope='one surge condition, unidirectional line-to-ground TVS',
                pending=['source model, protected-pin transient limits and layout', 'repetition, thermal stress and hardware tests'])


def _json_numbers(x):
    if isinstance(x,Fraction):
        if x.denominator==1:
            return x.numerator
        x = float(x)
        require(x!=0,'numeric underflow')
    if type(x) is float:
        require(isfinite(x),'numeric overflow')
    if isinstance(x,list):
        return [_json_numbers(v) for v in x]
    if isinstance(x,dict):
        return {k:_json_numbers(v) for k,v in x.items()}
    return x


def evaluate(spec):
    require(isinstance(spec,dict) and identifier(spec.get('ref')),'missing valid ref')
    kind = spec.get('kind')
    require(kind in ('i2c_pullup','tvs'),'expected i2c_pullup or tvs')
    try:
        result = _i2c(spec) if kind=='i2c_pullup' else _tvs(spec)
        return _json_numbers(result)
    except (OverflowError, ZeroDivisionError) as exc:
        raise ValueError('interface input outside numeric range') from exc

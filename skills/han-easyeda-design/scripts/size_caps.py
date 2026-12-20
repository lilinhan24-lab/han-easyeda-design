"""Lumped transient budgets and Pierce crystal load screening, no editor calls."""
from fractions import Fraction
from math import isfinite, pi, sqrt

if __package__:
    from .check_schematic import identifier, require
else:
    from check_schematic import identifier, require


def _fields(obj, required, optional=()):
    require(isinstance(obj,dict), 'expected an object')
    require(required <= obj.keys(), f'missing fields {sorted(required - obj.keys())}')
    extra=set(obj).difference(required,optional)
    require(not extra, f'unknown fields {sorted(map(str,extra))}')


def _num(value, field, zero=False):
    require(type(value) is int or (type(value) is float and isfinite(value)),
            f'{field}: expected a finite number')
    require(value>0 or (zero and value==0), f'{field}: out of range')
    return Fraction(str(value))


def _array(obj, field, count, zero=False):
    seq=obj[field]
    require(isinstance(seq,list) and len(seq)==count, f'{field}: expected {count} numbers')
    return [_num(x,field,zero) for x in seq]


def _public(value):
    if isinstance(value,Fraction):
        if value.denominator==1:
            return value.numerator
        result=float(value)
        require(isfinite(result) and result!=0,'result outside JSON numeric range')
        return result
    if isinstance(value,dict):
        return {k:_public(v) for k,v in value.items()}
    if isinstance(value,list):
        return [_public(v) for v in value]
    return value


def _choices(spec, required, optional=()):
    refs=spec['refs']
    require(isinstance(refs,list) and refs and all(identifier(r) for r in refs)
            and len(refs)==len(set(refs)), 'refs: expected distinct designators')
    options=spec['candidates']
    require(isinstance(options,list) and options,'expected nonempty candidates')
    seen=set()
    for opt in options:
        _fields(opt,required|{'values_pf'},set(optional)|{'supplier_parts'})
        values=_array(opt,'values_pf',len(refs))
        row=dict(values_pf=dict(zip(refs,values)),reasons=[])
        require(('supplier_parts' in opt)==('supplier_parts' in options[0]),
                'supply supplier_parts on all candidates or none')
        if 'supplier_parts' in opt:
            codes=opt['supplier_parts']
            require(isinstance(codes,dict) and codes.keys()==set(refs) and all(identifier(v) for v in codes.values()),
                    'supplier_parts must map every capacitor to one supplier code')
            row['supplier_parts']=dict(codes)
        key=tuple(values),tuple(sorted(opt.get('supplier_parts',{}).items()))
        require(key not in seen,'duplicate capacitor candidate')
        seen.add(key)
        yield opt,values,row


def _decoupling(spec):
    _fields(spec,{'kind','refs','candidates','step_ma','rise_ns','unserved_ns','rail_peak_v','max_droop_mv'})
    step=_num(spec['step_ma'],'step_ma')
    slope=step/_num(spec['rise_ns'],'rise_ns')
    charge=step*_num(spec['unserved_ns'],'unserved_ns')
    peak=_num(spec['rail_peak_v'],'rail_peak_v')
    allowed=_num(spec['max_droop_mv'],'max_droop_mv')
    require(allowed < 1000*peak,'max_droop_mv must be below peak rail voltage')
    fields={'effective_min_pf','voltage_limit_v','bank_esr_max_mohm','loop_inductance_nh'}
    rows=[]
    for opt,values,row in _choices(spec,fields):
        effective=_array(opt,'effective_min_pf',len(values))
        limits=_array(opt,'voltage_limit_v',len(values))
        for ref,cap,low,limit in zip(spec['refs'],values,effective,limits):
            require(low<=cap,f'{ref}: effective_min_pf exceeds nominal, use a conservative lower bound')
            if peak>limit:
                row['reasons'].append(f'{ref} exceeds voltage_limit_v')
        r_drop=step*_num(opt['bank_esr_max_mohm'],'bank_esr_max_mohm')/1000
        l_drop=slope*_num(opt['loop_inductance_nh'],'loop_inductance_nh')
        c_drop=1000*charge/sum(effective)
        remaining=allowed-r_drop-l_drop
        if remaining<=0:
            row['reasons'].append('ESR and inductance exhaust droop budget')
        elif c_drop>remaining:
            row['reasons'].append('insufficient effective capacitance for droop budget')
        row.update(effective_total_pf=sum(effective),esr_drop_mv=r_drop,inductive_drop_mv=l_drop,
                   charge_drop_mv=c_drop,estimated_droop_mv=r_drop+l_drop+c_drop,
                   droop_margin_mv=remaining-c_drop,required_effective_pf=1000*charge/remaining if remaining>0 else None,
                   voltage_margin_v=dict(zip(spec['refs'],[v-peak for v in limits])))
        row['pass']=not row['reasons']
        rows.append(row)
    return dict(candidates=rows,target_impedance_mohm=1000*allowed/step,
                pending=['vendor_pin_requirements','regulator_stability','PDN_impedance_and_load_step'])


def _stm32(model,esr,load):
    """ST AN2867 Rev 25 sections 3.4 and 3.5.3, equal external caps at nominal CL."""
    required={'frequency_hz','c0_max_pf','external_max_ohm'}
    _fields(model,required,{'gm_min_us','gm_crit_max_us'})
    require(('gm_min_us' in model)!=('gm_crit_max_us' in model),
            'specify either gm_min_us or gm_crit_max_us for STM32')
    freq=_num(model['frequency_hz'],'frequency_hz')
    c0=_num(model['c0_max_pf'],'c0_max_pf')
    ext=_num(model['external_max_ohm'],'external_max_ohm',True)
    # Hz, ohm, pF -> microSiemens. No further divide-by-five for Gm_crit_max.
    critical=4*(esr+ext)*(2*Fraction(str(pi))*freq)**2*(c0+load)**2/10**18
    report=dict(gm_crit_at_target_us=critical)
    if 'gm_min_us' in model:
        gm=_num(model['gm_min_us'],'gm_min_us')
        report['gain_margin_at_target']=gm/critical
        report['gm_limit_margin_us']=gm/5-critical
    else:
        report['gm_limit_margin_us']=_num(model['gm_crit_max_us'],'gm_crit_max_us')-critical
    return report


def _crystal(spec):
    _fields(spec,{'kind','refs','candidates','target_cl_pf','allowed_error_pf','stray_pf'},
            {'resonator','stm32'})
    target=_num(spec['target_cl_pf'],'target_cl_pf')
    error=_num(spec['allowed_error_pf'],'allowed_error_pf',True)
    require(error<target,'allowed_error_pf must be smaller than target_cl_pf')
    low,high=_array(spec,'stray_pf',2,True)
    require(low<=high,'stray_pf range reversed')
    require('stm32' not in spec or 'resonator' in spec,'stm32 needs resonator limits')
    info=dict(pending=['frequency_error_ppm','startup_across_PVT','drive_level_across_PVT'])
    if 'resonator' in spec:
        res=spec['resonator']
        _fields(res,{'esr_max_ohm','drive_limit_uw'})
        esr=_num(res['esr_max_ohm'],'esr_max_ohm')
        limit=_num(res['drive_limit_uw'],'drive_limit_uw')
        rms=sqrt(limit/esr)
        require(isfinite(rms) and rms>0,'invalid current limit')
        info['current_rms_limit_ma']=rms
        if 'stm32' in spec:
            info.update(_stm32(spec['stm32'],esr,target))
    # Invert the load bounds for two ideal equal caps before component tolerance.
    left=max(0,2*(target-error-low))
    right=2*(target+error-high)
    info['equal_cap_range_before_tolerance_pf']=[left,right] if right>0 and left<=right else None
    rows=[]
    for opt,values,row in _choices(spec,{'tol_pct'},{'current_rms_ma'}):
        require(len(values)==2,'crystal_load requires two distinct capacitor refs')
        ta,tb=_array(opt,'tol_pct',2,True)
        require(max(ta,tb)<100,'tol_pct must be below 100')
        a,b=values
        def series(x,y):
            return x*y/(x+y)
        lo=low+series(a*(1-ta/100),b*(1-tb/100))
        hi=high+series(a*(1+ta/100),b*(1+tb/100))
        row.update(load_pf=[lo,hi],error_pf=[lo-target,hi-target],
                   margin_pf=min(lo-target+error,target+error-hi))
        if lo<target-error:
            row['reasons'].append('load capacitance below permitted band')
        if hi>target+error:
            row['reasons'].append('load capacitance above permitted band')
        if 'stm32' in spec:
            if a!=b:
                row['reasons'].append('STM32 nominal gain check requires symmetric capacitors')
            if info['gm_limit_margin_us']<=0:
                row['reasons'].append('STM32 nominal transconductance margin insufficient')
        if 'current_rms_ma' in opt:
            require('resonator' in spec,'current_rms_ma requires resonator limits')
            power=_num(opt['current_rms_ma'],'current_rms_ma')**2*esr
            row.update(drive_uw=power,drive_margin_uw=limit-power)
            if power>limit:
                row['reasons'].append('crystal drive exceeds drive_limit_uw')
        else:
            row['drive_uw']=None
        row['pass']=not row['reasons']
        rows.append(row)
    return dict(candidates=rows,**info)


def evaluate(spec):
    """Screen only the supplied physical bounds. Return values in explicit units."""
    require(isinstance(spec,dict) and spec.get('kind') in ('decoupling','crystal_load'),
            'expected decoupling or crystal_load')
    try:
        result=_decoupling(spec) if spec['kind']=='decoupling' else _crystal(spec)
        result['kind']=spec['kind']
        result['status']='feasible' if any(row['pass'] for row in result['candidates']) else 'no_match'
        return _public(result)
    except OverflowError as exc:
        raise ValueError('numeric range exceeded') from exc

"""First-pass resistor selection for specified op-amp and gate-driver limits."""
import json
from itertools import product
from math import isfinite, pi

if __package__:
    from .check_schematic import identifier, require
else:
    from check_schematic import identifier, require


def _number(x, field, *, signed=False, zero=False):
    require(type(x) in (int, float) and isfinite(x) and (signed or x > 0 or (zero and x == 0)),
            f"{field}: invalid number")
    return x


def _band(s, field, **limits):
    pair = s[field]
    require(isinstance(pair, list) and len(pair) == 2, f"{field}: expected [min,max]")
    a, b = (_number(v, field, **limits) for v in pair)
    require(a <= b, f"{field}: reversed range")
    return a, b


def _parts(s, role_a, role_b, fields):
    expected = {"kind", "tol_pct", *fields.split()}
    for role in (role_a, role_b):
        expected.update((role+"_ref", role+"_ohm"))
    require(set(s) == expected, f"missing or unexpected fields: {sorted(expected ^ set(s))}")
    first, second = s[role_a+"_ref"], s[role_b+"_ref"]
    require(identifier(first) and identifier(second) and first != second, "two distinct resistor refs required")
    tol = _number(s["tol_pct"], "tol_pct", zero=True)/100
    require(tol < 1, "tol_pct must be below 100")
    choices = []
    for role in (role_a, role_b):
        key = role+"_ohm"
        vals = s[key]
        require(isinstance(vals, list) and vals, f"{key}: expected non-empty list")
        for v in vals:
            _number(v, key)
        require(len(vals) == len(set(vals)), f"{key}: duplicate candidate")
        choices.append(vals)
    return first, second, tol, product(*choices)


def _parallel(x, y):
    return x*y/(x+y)


def _row(values, reasons, **fields):
    return {"values_ohm": values, "pass": not reasons, "reasons": reasons, **fields}


def _opamp(s):
    # Ideal voltage-feedback, ground-referenced, resistive load. One sinusoid
    # over the given full input span. Input error is a lumped DC allowance.
    rf, rg, t, options = _parts(s, "feedback", "ground",
        "vin_v input_error_mv common_mode_v output_swing_v gain_vv min_stable_gain_vv "
        "load_ohm max_output_ma signal_hz min_bw_hz gbw_hz slew_v_us cin_pf max_power_mw")
    vl, vh = _band(s, "vin_v", signed=True)
    e = _number(s["input_error_mv"], "input_error_mv", zero=True)*1e-3
    cm = _band(s, "common_mode_v", signed=True)
    swing = _band(s, "output_swing_v", signed=True)
    target = _band(s, "gain_vv")
    gbw = _band(s, "gbw_hz")
    for key in ("load_ohm","signal_hz","min_bw_hz","slew_v_us","cin_pf",
                "max_output_ma","min_stable_gain_vv","max_power_mw"):
        _number(s[key], key)
    require(vh > vl, "vin_v: need full sinusoidal span")
    require(s["min_bw_hz"] >= s["signal_hz"], "min_bw_hz below signal_hz")
    require(s["min_stable_gain_vv"] >= 1, "min_stable_gain_vv must be a noise gain >= 1")
    peak = max(abs(vl-e), abs(vh+e))
    rows = []
    for f, g in options:
        reasons = []
        fl, fh = f*(1-t), f*(1+t)
        gl, gh = g*(1-t), g*(1+t)
        lo, hi = 1+fl/gh, 1+fh/gl
        vs = [v*k for v, k in product((vl-e, vh+e), (lo, hi))]
        bandwidth = [gbw[0]/hi, gbw[1]/lo]
        sr = 2*pi*s["signal_hz"]*(vh-vl)/2*hi/1e6
        fz = 1e12/(2*pi*s["cin_pf"]*_parallel(fh, gh))
        current = 1000*peak*(hi/s["load_ohm"] + 1/gl)
        powers = {rf: 1000*peak**2*fh/gl**2, rg: 1000*peak**2/gl}
        if lo < target[0] or hi > target[1]:
            reasons.append("gain_vv outside target")
        if lo < s["min_stable_gain_vv"]:
            reasons.append("noise gain below min_stable_gain_vv")
        if vl-e < cm[0] or vh+e > cm[1]:
            reasons.append("input outside common_mode_v")
        if min(vs) < swing[0] or max(vs) > swing[1]:
            reasons.append("output outside output_swing_v")
        if current > s["max_output_ma"]:
            reasons.append("load and feedback exceed max_output_ma")
        if max(powers.values()) > s["max_power_mw"]:
            reasons.append("resistor exceeds max_power_mw")
        if bandwidth[0] < s["min_bw_hz"]:
            reasons.append("estimated bandwidth below min_bw_hz")
        if s["slew_v_us"] <= sr:
            reasons.append("insufficient slew_v_us")
        if fz <= bandwidth[1]:
            reasons.append("input capacitance zero may affect stability")
        rows.append(_row({rf:f, rg:g}, reasons, gain_vv=[lo,hi], output_v=[min(vs),max(vs)],
                         peak_output_ma=current, power_peak_mw=powers, estimated_bw_hz=bandwidth,
                         required_slew_v_us=sr, noise_gain_zero_min_hz=fz))
    return dict(candidates=rows, scope="resistive load, DC gain and first-order AC screen only",
                pending=["noise and GBW model", "load capacitance, phase margin and settling"])


def _gate(s):
    # Unipolar push-pull drive, VOL=0, high-Z leakage when disabled.
    # Pulldown is on the external gate pin, before the intrinsic gate resistor.
    rg, rp, t, options = _parts(s, "gate", "pulldown",
        "drive_v driver_source_ohm driver_sink_ohm internal_gate_ohm miller_v qgd_nc qg_nc "
        "max_source_a max_sink_a max_miller_on_ns max_miller_off_ns switching_hz "
        "max_gate_supply_mw max_pulldown_mw min_on_v max_vgs_v max_off_v hiz_leak_ua")
    vlo, vhi = _band(s, "drive_v")
    ml, mh = _band(s, "miller_v")
    rh = _band(s, "driver_source_ohm", zero=True)
    rl = _band(s, "driver_sink_ohm", zero=True)
    ri = _band(s, "internal_gate_ohm", zero=True)
    leak = _number(s["hiz_leak_ua"], "hiz_leak_ua", zero=True)*1e-6
    for key in ("qgd_nc","qg_nc","max_source_a","max_sink_a","max_miller_on_ns",
                "max_miller_off_ns","switching_hz","max_gate_supply_mw","max_pulldown_mw",
                "min_on_v","max_vgs_v","max_off_v"):
        _number(s[key], key)
    require(s["qgd_nc"] <= s["qg_nc"], "qgd_nc exceeds qg_nc")
    require(s["max_off_v"] < ml and mh < s["min_on_v"] <= s["max_vgs_v"],
            "expected max_off_v < Miller range < min_on_v <= max_vgs_v")
    rows = []
    for g, p in options:
        reasons = []
        gl, gh = g*(1-t), g*(1+t)
        pl, ph = p*(1-t), p*(1+t)
        on, off = rh[1]+gh, rl[1]+gh
        gate_min = vlo*pl/(pl+on)
        off_max = leak*ph
        # Thevenin reduction at the gate. The weakest two drives occur at
        # different corners of plateau voltage and pulldown resistance.
        ion = (gate_min-mh)/(ri[1]+_parallel(on,pl))
        ioff = ml/(ri[1]+_parallel(off,ph))
        ton = s["qgd_nc"]/ion if ion > 0 else None
        toff = s["qgd_nc"]/ioff
        source = vhi/(rh[0]+gl+_parallel(pl,ri[0]))
        # Upper bound ignores diversion of discharge current via pulldown.
        sink = vhi/(rl[0]+gl+ri[0])
        dynamic = s["qg_nc"]*vhi*s["switching_hz"]*1e-6
        pd_power = 1000*vhi*vhi/pl
        supply = dynamic+pd_power
        if gate_min < s["min_on_v"]:
            reasons.append("DC gate voltage below min_on_v")
        if vhi > s["max_vgs_v"]:
            reasons.append("drive exceeds max_vgs_v")
        if off_max > s["max_off_v"]:
            reasons.append("high-Z leakage exceeds max_off_v")
        if source > s["max_source_a"]:
            reasons.append("driver demand exceeds max_source_a")
        if sink > s["max_sink_a"]:
            reasons.append("driver demand exceeds max_sink_a")
        if ton is None or ton > s["max_miller_on_ns"]:
            reasons.append("unreachable plateau or exceeds max_miller_on_ns")
        if toff > s["max_miller_off_ns"]:
            reasons.append("exceeds max_miller_off_ns")
        if ton is not None and (ton+toff)*s["switching_hz"] >= 1e9:
            reasons.append("Miller intervals consume switching period")
        if pd_power > s["max_pulldown_mw"]:
            reasons.append("pulldown exceeds max_pulldown_mw")
        if supply > s["max_gate_supply_mw"]:
            reasons.append("gate supply exceeds max_gate_supply_mw")
        rows.append(_row({rg:g, rp:p}, reasons, peak_source_a=source, peak_sink_bound_a=sink,
                         gate_on_min_v=gate_min, gate_hiz_max_v=off_max, miller_on_ns=ton,
                         miller_off_ns=toff, charge_power_mw=dynamic,
                         pulldown_bound_mw=pd_power, gate_supply_budget_mw=supply))
    return dict(candidates=rows, scope="single low-side NMOS, resistive gate drive estimates only",
                pending=["pulse stress, UVLO and transient VGS", "thermal, SOA, dv/dt and ringing"])


def evaluate(spec):
    require(isinstance(spec, dict), "expected an active circuit spec")
    kind = spec.get("kind")
    require(kind in ("opamp_noninv", "mosfet_gate"), "unknown active circuit")
    try:
        result = _opamp(spec) if kind == "opamp_noninv" else _gate(spec)
        json.dumps(result, allow_nan=False)
        return result
    except (ArithmeticError, TypeError) as exc:
        raise ValueError("invalid field or arithmetic outside supported range") from exc

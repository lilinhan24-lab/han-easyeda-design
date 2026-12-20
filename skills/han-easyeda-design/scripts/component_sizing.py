"""Evaluate schematic component choices. No editor calls or writes."""
import argparse
from fractions import Fraction
import json
from importlib import import_module
from math import isfinite
from pathlib import Path

if __package__:
    from .check_schematic import identifier, read_json, require
else:
    from check_schematic import identifier, read_json, require


RESISTOR = {"ref", "candidates_ohm", "tol_pct", "max_power_mw"}
MODELS = {
    'pull_resistor':'size_passive', 'rc_lowpass':'size_passive',
    'decoupling':'size_caps', 'crystal_load':'size_caps',
    'opamp_noninv':'size_active', 'mosfet_gate':'size_active',
    'i2c_pullup':'size_interfaces', 'tvs':'size_interfaces',
}


def _fields(obj, required, name, optional=()):
    require(isinstance(obj, dict), f"{name}: expected an object")
    missing = required.difference(obj)
    extra = set(obj).difference(required, optional)
    require(not missing, f"{name}: missing {sorted(missing)}")
    require(not extra, f"{name}: unknown fields {sorted(map(str,extra))}")


def _number(value, name, *, zero=False):
    # Keep decimal thresholds exact for decisions, even at equality.
    require(type(value) is int or (type(value) is float and isfinite(value)),
            f"{name}: expected a finite number")
    require(value > 0 or (zero and value == 0), f"{name}: out of range")
    return Fraction(str(value))


def _band(spec, name, *, zero=False, allow_open=False):
    pair = spec[name]
    require(isinstance(pair, list) and len(pair) == 2, f"{name}: expected [min,max]")
    low = _number(pair[0], name, zero=zero)
    if allow_open and pair[1] is None:
        return low, None
    high = _number(pair[1], name)
    require(low <= high, f"{name}: reversed limits")
    return low, high


def _resistor(part):
    ref = part["ref"]
    require(identifier(ref), "expected a resistor designator")
    tol = _number(part["tol_pct"], f"{ref}.tol_pct", zero=True) / 100
    require(tol < 1, f"{ref}: expected tol_pct below 100")
    budget = _number(part["max_power_mw"], f"{ref}.max_power_mw")
    options = part["candidates_ohm"]
    require(isinstance(options, list) and options, f"{ref}: empty candidates_ohm")
    values = [_number(x, f"{ref}.candidates_ohm") for x in options]
    require(len(set(values)) == len(values), f"{ref}: duplicate nominal resistance")
    return ref, values, tol, budget


def _check_band(actual, target, field):
    reasons = []
    if actual[0] < target[0]:
        reasons.append(field + " below minimum")
    if actual[1] > target[1]:
        reasons.append(field + " above maximum")
    return reasons


def _row(values, reasons, powers, **measurements):
    # Each peak is a separate extremum and need not occur at the same corner.
    for ref, (peak, _, budget) in powers.items():
        if peak > budget:
            reasons.append(f"{ref} exceeds max_power_mw")
    return {"values_ohm": values, "pass": not reasons, "reasons": reasons,
            "power_max_mw": {ref: t[0] for ref, t in powers.items()},
            "peak_at_ohm": {ref: t[1] for ref, t in powers.items()}, **measurements}


def _led(spec):
    _fields(spec, RESISTOR | {"kind","supply_v","forward_v","current_ma"}, "led_series")
    vl, vh = _band(spec, "supply_v", zero=True)
    fl, fh = _band(spec, "forward_v")
    limits = _band(spec, "current_ma")
    ref, values, tol, budget = _resistor(spec)
    low, high = max(Fraction(0), vl-fh), max(Fraction(0), vh-fl)
    minimum = 1000 * max(high / limits[1], high**2 / budget) / (1-tol)
    maximum = 1000 * low / limits[0] / (1+tol)
    possible = low > 0 and minimum <= maximum
    rows = []
    for value in values:
        rmin, rmax = value*(1-tol), value*(1+tol)
        currents = [1000*low/rmax, 1000*high/rmin]
        reasons = _check_band(currents, limits, "current_ma")
        power = {ref: (1000*high**2/rmin, rmin, budget)}
        rows.append(_row({ref:value}, reasons, power, current_ma=currents))
    result = dict(candidates=rows, nominal_range_ohm=[minimum,maximum] if possible else None)
    if not possible:
        result["reason"] = ("insufficient forward headroom" if not low
                            else "current and power limits have no common nominal range")
    return result


def _parallel(r, load):
    return r if load is None else r*load/(r+load)


def _peak_r(equivalent, low, high):
    # Thevenin load power is proportional to r/(r+equivalent)^2.
    return min(high, max(low, equivalent))


def _divider(spec):
    _fields(spec, {"kind","supply_v","load_ohm","output_v","top","bottom"},
            "loaded_divider", {"max_input_ma"})
    _fields(spec["top"], RESISTOR, "top")
    _fields(spec["bottom"], RESISTOR, "bottom")
    top, upper, ta, pa = _resistor(spec["top"])
    bottom, lower, tb, pb = _resistor(spec["bottom"])
    require(top != bottom, "top and bottom require distinct designators")
    vl, vh = _band(spec, "supply_v", zero=True)
    ll, lh = _band(spec, "load_ohm", allow_open=True)
    target = _band(spec, "output_v", zero=True)
    imax = _number(spec["max_input_ma"], "max_input_ma") if "max_input_ma" in spec else None
    rows = []
    for a in upper:
        amin, amax = a*(1-ta), a*(1+ta)
        for b in lower:
            bmin, bmax = b*(1-tb), b*(1+tb)
            lo, hi = _parallel(bmin,ll), _parallel(bmax,lh)
            volts = [vl*lo/(amax+lo), vh*hi/(amin+hi)]
            currents = [1000*vl/(amax+hi), 1000*vh/(amin+lo)]
            reasons = _check_band(volts, target, "output_v")
            if imax is not None and currents[1] > imax:
                reasons.append("input_current_ma above max_input_ma")
            # At fixed A, A's dissipation peaks at minimum B||load.
            # At fixed B, B's dissipation peaks at minimum A and maximum load.
            ar = _peak_r(lo, amin, amax)
            br = _peak_r(_parallel(amin,lh), bmin, bmax)
            par = _parallel(br,lh)
            powers = {top:(1000*vh**2*ar/(ar+lo)**2, ar, pa),
                      bottom:(1000*(vh*par/(amin+par))**2/br, br, pb)}
            rows.append(_row({top:a, bottom:b}, reasons, powers,
                             output_v=volts, input_current_ma=currents))
    return dict(candidates=rows)


def _report(value):
    """Convert only the public result, never intermediate comparison values."""
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return value.numerator
        n = float(value)
        require(isfinite(n) and n != 0, "result outside JSON numeric range")
        return n
    if isinstance(value, list):
        return [_report(x) for x in value]
    if isinstance(value, dict):
        return {k:_report(v) for k,v in value.items()}
    return value


def evaluate(spec):
    """Return all candidate checks in input order. Invalid or missing inputs raise ValueError."""
    require(isinstance(spec, dict), "expected an object")
    kind = spec.get("kind")
    require(isinstance(kind,str) and kind in ('led_series','loaded_divider',*MODELS),
            "unknown sizing kind: "+str(kind))
    try:
        if kind in MODELS:
            module=import_module(('.' if __package__ else '')+MODELS[kind],__package__)
            result=module.evaluate(spec)
        else:
            result = _led(spec) if kind == "led_series" else _divider(spec)
        feasible = any(row["pass"] for row in result["candidates"])
        result.update(kind=kind, status="feasible" if feasible else "no_match")
        result["passing_indices"]=[i for i,r in enumerate(result["candidates"]) if r["pass"]]
        if not feasible:
            result.setdefault("reason", "no supplied candidate meets every constraint")
        result=_report(result)
        json.dumps(result,allow_nan=False)
        return result
    except (ArithmeticError,KeyError,IndexError,TypeError,AttributeError) as exc:
        raise ValueError(f"{kind}: invalid field or unsupported numeric range: {exc}") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    args = parser.parse_args()
    try:
        spec, digest = read_json(args.spec)
        report = evaluate(spec)
        print(json.dumps(dict(report, spec_sha256=digest), indent=2, allow_nan=False))
    except (ValueError, OSError, RecursionError) as exc:
        print(json.dumps(dict(status="invalid", error=str(exc))))
        return 2
    return int(report["status"] != "feasible")


if __name__ == "__main__":
    raise SystemExit(main())

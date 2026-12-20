"""Measure the TLV9061 single-ended fixture. Use analog_spice.simulate() traces as-is."""
from bisect import bisect_left
from math import isclose, isfinite, log10


def _number(x):
    if type(x) not in (int, float) or not isfinite(x):
        raise ValueError("Expected finite SI data")
    return float(x)


def _xy(rows, width):
    x, y = [], []
    for row in rows:
        if len(row) != width:
            raise ValueError("Unexpected simulator columns")
        u, *_, v = map(_number, row)
        if x and u <= x[-1]:
            raise ValueError("Sweep points must increase")
        x.append(u)
        y.append(v)
    if len(x) < 2:
        raise ValueError("Missing sweep data")
    return x, y


def _frequency(rows, b):
    freq, db = _xy(rows, 3)
    start = 1.0
    edge, stop, end = (_number(b[k]) for k in ('pass_hz', 'stop_hz', 'stop_end_hz'))
    if not 0 < freq[0] <= start < edge < stop < end <= freq[-1]:
        raise ValueError("Invalid band limits or incomplete AC sweep")

    def at(x):
        i = bisect_left(freq, x)
        if x == freq[i]:
            return db[i]
        # Linear in dB against the logarithm of frequency, including band edges.
        f = log10(x/freq[i-1]) / log10(freq[i]/freq[i-1])
        return db[i-1] + (db[i]-db[i-1])*f

    def band(lo, hi):
        return [at(lo), *(v for x,v in zip(freq,db) if lo < x < hi), at(hi)]

    reference = at(start)
    pass_db = max(abs(y-reference) for y in band(start, edge))
    # A negative suppression is a gain in the stop band. Do not hide it by taking abs().
    stop_db = reference - max(band(stop, end))
    threshold = reference - 3.0103
    prev, a = start, reference
    for x, y in zip(freq, db):
        if x <= start:
            continue
        if a > threshold >= y:
            r = (a-threshold)/(a-y)
            return pass_db, stop_db, prev * (x/prev)**r
        prev, a = x, y
    raise ValueError("Missing downward -3.0103 dB crossing")


def _step(t, v, start, target, span, sign, name):
    if not t:
        raise ValueError(f"Missing {name} response")
    # Scan backwards. The first entry into tolerance may be followed by ringing.
    low, high = target - .01*span, target + .01*span
    last_bad = next((i for i in range(len(v)-1, -1, -1) if not low <= v[i] <= high), -1)
    if last_bad + 1 == len(v):
        raise ValueError(f"{name} response has not settled within 1% before the window ends")
    peak = max(0., max(sign*(x-target) for x in v))
    return 100.*peak/span, 1000.*(t[last_bad+1]-start)


def measure(data,b):
    """Return continuous metrics only. Settling and peaks are observed on saved time samples.

    DC error uses the requested endpoint-to-endpoint affine map. Overshoot and 1%
    settling use the two simulated DC endpoints, not the last transient sample.
    Time zero for each transition is the start of its input ramp.
    """
    x, y = _xy(data['dc'], 3)
    x0,x1 = map(_number,b['input_v'])
    y0,y1 = map(_number,b['output_v'])
    if not x0 < x1 or not y0 < y1 or len(x) != 29 or not all(
            isclose(xi,x0+(x1-x0)*i/28) for i,xi in enumerate(x)):
        raise ValueError("Expected 29 DC levels spanning the requested range")
    gain = (y1-y0)/(x1-x0)
    dc_mv = 1000.*max(abs(v-(y0+(u-x0)*gain)) for u,v in zip(x,y))
    span = y[-1]-y[0]
    if span <= 0:
        raise ValueError("Non-inverting stage needs a positive DC span")
    pass_db, stop_db, cutoff_hz = _frequency(data['ac'], b)
    t, v = _xy(data['tran'], 4)
    if t[0] != 0 or not isclose(t[-1], .007):
        raise ValueError("Expected transient data for the full 0 to 7 ms pulse fixture")
    rise, fall = .001, .004005
    i, j = bisect_left(t,rise), bisect_left(t,fall)
    rise_pct, rise_ms = _step(t[i:j],v[i:j],rise,y[-1],span,1,'rise')
    fall_pct, fall_ms = _step(t[j:],v[j:],fall,y[0],span,-1,'fall')
    result = dict(dc_mv=dc_mv, pass_db=pass_db, stop_db=stop_db, cutoff_hz=cutoff_hz,
                  rise_pct=rise_pct, fall_pct=fall_pct, rise_ms=rise_ms, fall_ms=fall_ms,
                  min_v=min(v), max_v=max(v))
    if not all(map(isfinite,result.values())):
        raise ValueError("Nonfinite computed measurement")
    return result

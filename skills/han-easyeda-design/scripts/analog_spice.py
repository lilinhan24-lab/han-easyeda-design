"""Run the 5 V non-inverting amplifier + unity Sallen-Key test fixture.

The TI TLV9061 product page links to SBOMAG1, a one-channel TLV9062
PSpice macromodel. Supply the unmodified tlv9062.lib from that archive.
https://www.ti.com/product/TLV9061  https://www.ti.com/lit/zip/SBOMAG1
Only the fixture and measurements are saved. Use a fresh output directory
per run. For replay put the same model beside the decks and copy
spiceinit.txt to .spiceinit in that directory before running ngspice -b.
"""

from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


MODEL_SHA256 = "94f6ec5479e928f03403c107df2b67c46a780cc541a2eac5c5e5e923230e2b90"
PASSIVES = {
    "R1": "AMP FB", "R2": "FB 0", "R3": "AMP MID", "R4": "MID LP",
    "C1": "MID VOUT", "C2": "LP 0", "C3": "VCC 0", "C4": "VCC 0", "C5": "VCC 0",
}
# One source per analysis. A pulse at its initial value must not set the AC bias.
RUNS = {
    "dc": ("dc 0.25", "dc Vsrc 0.25 0.95 0.025", "v-sweep v(amp) v(vout)"),
    "ac": ("dc 0.575 ac 1", "ac dec 100 1 1meg", "frequency db(v(amp)) db(v(vout))"),
    "tran": ("dc 0.25 PULSE(0.25 0.95 1m 5u 5u 3m 8m)", "tran 2u 7m 0 2u",
             "time v(src) v(amp) v(vout)"),
}
BAD_LOG = re.compile(r"\b(?:warning|error|fatal|failed|aborted|singular matrix|"
                     r"timestep too small|transient op started|no convergence)\b", re.I)


def _number(value):
    if type(value) not in (float, int) or not isfinite(value):
        raise ValueError("Expected finite SI values")
    return float(value)


def _deck(kind, values, rs, guess):
    source, analysis, columns = RUNS[kind]
    # These two *internal* nodes are specific to the pinned TI model. .nodeset
    # supplies initial guesses, then releases them. The AC bias is 0.325 V
    # higher at the input and needs a different initial guess for this fixture.
    seed = guess + 1.5 if kind == "ac" else guess
    lines = [
        "TLV9061 amplifier and low-pass filter, TI single-channel TLV9062 model",
        ".include tlv9062.lib", ".temp 25", "VDD VCC 0 dc 5", f"Vsrc SRC 0 {source}",
        f"Rs SRC VIN {rs}" if rs else "Vshort SRC VIN 0",
        "XU1 VIN FB VCC 0 AMP TLV9062", "XU2 LP VOUT VCC 0 VOUT TLV9062",
        *(f"{ref} {nets} {values[ref]}" for ref, nets in PASSIVES.items()),
        "RL VOUT 0 100k", "CL VOUT 0 20p",
        f".nodeset v(xu1.clamp)={seed} v(xu2.clamp)={seed}",
        ".control", "set wr_singlescale", "set wr_vecnames", "set numdgt=12",
        # ngspice manual 11.3. Avoid the short transient operating point fallback.
        "optran 1 0 0 0 0 0", analysis, f"wrdata {kind}.csv {columns.split(' ', 1)[1]}",
        "quit", ".endc", ".end", "",
    ]
    return "\n".join(lines)


def _parse(kind, text, log):
    if match := BAD_LOG.search(log):
        raise RuntimeError(f"{kind} ngspice diagnostic: {log[match.start():].splitlines()[0]}")
    lines = text.splitlines()
    header = RUNS[kind][2].split()
    if not lines or lines[0].lower().split() != header:
        raise ValueError(f"{kind} missing or unexpected wrdata columns")
    rows = [[float(x) for x in line.split()] for line in lines[1:]]
    if not rows or re.findall(r"No\. of Data Rows\s*:\s*(\d+)", log) != [str(len(rows))]:
        raise ValueError(f"{kind} missing or inconsistent data row count")
    prev = None
    for i, row in enumerate(rows):
        if len(row) != len(header) or not all(map(isfinite, row)):
            raise ValueError(f"{kind} malformed measurement at row {i}")
        t = row[0]
        if prev is not None and (t <= prev or (kind == "tran" and t - prev > 2e-6 + 1e-14)):
            raise ValueError(f"{kind} invalid step at row {i}")
        if kind == "tran":
            level = max(0., min(1., (t - .001) / 5e-6, (.004010 - t) / 5e-6))
            if abs(row[1] - (.25 + .70 * level)) > 1e-7:
                raise ValueError(f"Unexpected transient input at {t} s")
        prev = t
    if kind == "tran":
        if rows[0][0] != 0 or not isclose(rows[-1][0], .007):
            raise ValueError("Transient must cover 0 to 7 ms")
    else:
        grid = ([.25 + i * .025 for i in range(29)] if kind == "dc"
                else [10 ** (i / 100) for i in range(601)])
        if len(rows) != len(grid) or any(not isclose(row[0], t) for row, t in zip(rows, grid)):
            raise ValueError(f"Unexpected {kind} sweep grid")
    return rows


def _check_response(data):
    # Data integrity only. Passband, error and settling limits belong to the design.
    for i in (-2, -1):
        lo, hi = data["dc"][0][i], data["dc"][-1][i]
        trace = data["tran"]
        if not (0 < lo < hi < 5) or abs(trace[0][i] - lo) > 1e-5:
            raise ValueError("Invalid DC limits or transient initial operating point")
        if max(row[i] for row in trace if .001 < row[0] <= .004005) <= lo:
            raise ValueError("Missing positive transient response")


def simulate(exe, model, out, values, rs=5000, guess=0.8):
    """Return dc [V,V,V], ac [Hz,dB,dB], tran [s,V,V,V] in source/AMP/VOUT order.

    AC is relative to the unit source. All component values are SI numbers.
    Use guess=0.5 for an independent initialization check on this fixture.
    """
    exe, out = Path(exe).resolve(strict=True), Path(out)
    if not isinstance(values, dict) or values.keys() != PASSIVES.keys():
        raise ValueError("Expected exactly R1..R4 and C1..C5")
    values = {ref: _number(v) for ref, v in values.items()}
    rs, guess = _number(rs), _number(guess)
    if min(values.values()) <= 0 or rs < 0:
        raise ValueError("Passives must be positive and source resistance nonnegative")
    lib = Path(model).read_bytes()
    if sha256(lib).hexdigest() != MODEL_SHA256:
        raise ValueError("Expected the verified TI SBOMAG1 tlv9062.lib SHA-256")
    out.mkdir(parents=True, exist_ok=True)
    data = {}
    # Run in isolation: no stale tables, user startup script or unquoted paths.
    with TemporaryDirectory(prefix="tlv9061-") as folder:
        work = Path(folder)
        (work / "tlv9062.lib").write_bytes(lib)
        init = b"set ngbehavior=ps\n"
        (work / ".spiceinit").write_bytes(init)
        with (out / "spiceinit.txt").open("xb") as f:
            f.write(init)
        for kind in RUNS:
            deck = _deck(kind, values, rs, guess)
            (work / f"{kind}.cir").write_text(deck, encoding="ascii")
            with (out / f"{kind}.cir").open("x", encoding="ascii") as f:
                f.write(deck)
            proc = subprocess.run([str(exe), "-b", "-o", f"{kind}.log", f"{kind}.cir"],
                                  cwd=work, capture_output=True, timeout=60)
            logfile = work / f"{kind}.log"
            raw = logfile.read_bytes() if logfile.exists() else b""
            log = (raw + b"\n" + proc.stdout + b"\n" + proc.stderr).decode(errors="replace")
            with (out / f"{kind}.log").open("x", encoding="utf-8") as f:
                f.write(log)
            if proc.returncode or not raw or not re.search(r"Compatibility modes selected:\s+ps\b", log):
                raise RuntimeError(f"ngspice failed or PSpice mode inactive, see {out / (kind + '.log')}")
            table = work / f"{kind}.csv"
            text = table.read_text(encoding="ascii") if table.exists() else ""
            data[kind] = _parse(kind, text, log)
            with (out / f"{kind}.csv").open("x", encoding="ascii") as f:
                f.write(text)
    _check_response(data)
    return data

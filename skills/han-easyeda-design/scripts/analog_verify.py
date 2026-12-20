"""Replay a supported 5 V sensor fixture against a saved EasyEDA netlist and TI model."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from analog_build import requests
from analog_design import solve,variants
from analog_spice import simulate,PASSIVES,MODEL_SHA256
from check_schematic import index_netlist,read_json,require
from library_match import _rating
from sizing_plan import _pf,_ohms


def bind(doc,queries):
    """Independent model port order and passive connectivity, before running any simulator."""
    parts,pins,members=index_netlist(doc)
    require(set(parts)==set(queries)==set(PASSIVES)|{'U1','U2','J1','J2','J3'} and
            len(pins)==34 and len(members)==8,'unexpected device, pin or net count')
    for ref,q in queries.items():
        a=parts[ref]
        require(a.get('Supplier Part')==q['code'] and a.get('FootprintName')==q['footprint']
                and (not q.get('mpn') or a.get('Manufacturer Part')==q['mpn']),ref+' part mismatch')
    def circuit(ref,order):
        return ' '.join('0' if pins[ref+'.'+n]=='GND' else pins[ref+'.'+n] for n in order)
    for ref,nets in {'U1':'VIN FB VCC 0 AMP','U2':'LP VOUT VCC 0 VOUT'}.items():
        require(circuit(ref,'13524')==nets,ref+' DCK pin map differs from model ports')
    for ref,nets in {**PASSIVES,'J1':'VIN 0','J2':'VOUT 0','J3':'VCC 0'}.items():
        require(circuit(ref,'12')==nets,ref+' terminals differ from test bench')
    values={}
    for ref in PASSIVES:
        q=queries[ref]
        a=parts[ref]
        convert=_ohms if ref[0]=='R' else _pf
        value=convert(ref,a.get('Value'))
        require(value==convert(ref,q['value']),ref+' differs from selected value')
        tol=_rating(a,'max_tol_pct')
        require(tol is not None and float(tol)<=q['max_tol_pct'],ref+' tolerance')
        for field,v in q.get('properties',{}).items():
            require(a.get(field)==v,ref+' '+field)
        for key in ('min_voltage_v','min_power_mw'):
            if key in q:
                rating=_rating(a,key)
                require(rating is not None and rating>=q[key],ref+' '+key)
        values[ref]=float(value if ref[0]=='R' else value/10**12)
    return values


def fixture(b):
    required=dict(input_v=[0.25,0.95],output_v=[1,3.8],source_ohm=[0,5000],load_ohm=100000,
                  load_pf=20,supply_v=5,temperature_c=25,signal='single_ended_dc')
    require(all(b.get(k)==v for k,v in required.items()) and 1<b['pass_hz'] and b['stop_end_hz']<=1e6,
            'Source, bias, load or sweep outside this fixture. Adapt the test bench and assertions first.')


def write(path,obj):
    with path.open('x',encoding='utf8') as f:
        json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)


def prepare(brief,pool,netlist):
    b,bh=read_json(brief)
    p,ph=read_json(pool)
    doc,dh=read_json(netlist)
    fixture(b)
    r=solve(b,p)['selected']
    require(r and r['topology']=='gain_then_unity_sk','This SPICE fixture requires two separate stages.')
    v=bind(doc,requests(b,p,r))
    provenance=dict(netlist_sha256=dh,brief_sha256=bh,pool_sha256=ph,model_sha256=MODEL_SHA256,
                    model='SBOMAG1 TLV9062',physical_pin_order=[1,3,5,2,4],values_si=v,brief=b)
    return provenance,r


def runs(v,sel,corners):
    yield 'nominal',v,5000,0.8
    yield 'seed-check',v,5000,0.5
    yield 'ideal-source',v,0,0.8
    if corners:
        for n,x in enumerate(variants(sel['parts'])):
            yield f'corner-{n:02d}',{**v,**x},5000,0.8
    # Deliberate fault. Never modify the schematic and never score it as a production run.
    yield 'control-cap-swap',dict(v,C1=v['C2'],C2=v['C1']),5000,0.8


def sweep(brief,pool,netlist,exe,model,out,corners):
    manifest,sel=prepare(brief,pool,netlist)
    experiments=list(runs(manifest['values_si'],sel,corners))
    manifest['ngspice_sha256']=sha256(exe.read_bytes()).hexdigest()
    manifest['runs']={name:dict(values_si={k:float(value) for k,value in v.items()},
                                source_ohm=rs,guess_v=seed) for name,v,rs,seed in experiments}
    out.mkdir(parents=True,exist_ok=False)
    write(out/'inputs.json',manifest)
    def execute(row):
        name,v,rs,seed=row
        data=simulate(exe,model,out/name,v,rs=rs,guess=seed)
        return name,{k:len(rows) for k,rows in data.items()}
    with ThreadPoolExecutor(max_workers=3) as executor:
        summary=dict(executor.map(execute,experiments))
    write(out/'completed.json',summary)
    return summary


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('brief','pool','netlist','exe','model','out'):
        ap.add_argument('--'+name,type=Path,required=True)
    ap.add_argument('--corners',action='store_true')
    args=ap.parse_args()
    try:
        summary=sweep(**vars(args))
        print('Completed simulations:',len(summary),summary['nominal'])
        from analog_report import report
        return 0 if report(args.out) else 1
    except (OSError,TypeError,ValueError,KeyError,ArithmeticError,RuntimeError,subprocess.SubprocessError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())

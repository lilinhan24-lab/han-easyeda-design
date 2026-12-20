"""Bridge the derived two-stage DC front end to the read-only CLI and compose_sheet."""
import argparse
from pathlib import Path
import subprocess
import sys
from analog_design import solve
from check_schematic import read_json,require
from library_match import requirements
from query_library import connect,search_library
from run_design import dump

PINS=dict(plus='1',minus='3',out='4',vcc='5',gnd='2')
OP='TLV9061IDCKR'
PACKAGE='SC-70-5_L2.1-W1.3-P0.65-LS2.2-BR'
AUX={'C3':[1e-7,10,'C14663'],'C4':[1e-7,10,'C14663'],'C5':[1e-6,10,'C15849']}
ENDS={
    'U1':'VIN GND FB AMP VCC','U2':'LP GND VOUT VOUT VCC',
    'J1':'VIN GND','J2':'VOUT GND','J3':'VCC GND',
    'R1':'AMP FB','R2':'FB GND','R3':'AMP MID','R4':'MID LP',
    'C1':'MID VOUT','C2':'LP GND','C3':'VCC GND','C4':'VCC GND','C5':'VCC GND'
}


def connections(selection):
    require(selection and selection['topology'] in ('gain_then_unity_sk','gain_sk','rc_then_gain'),
            'No supported response. Review synthesis.json before layout.')
    if selection['topology']=='gain_then_unity_sk':
        return ENDS.copy()
    single={k:v for k,v in ENDS.items() if k not in ('U2','C4')}
    single.update(U1='LP GND FB VOUT VCC',R1='VOUT FB',R3='VIN MID')
    if selection['topology']=='rc_then_gain':
        del single['C1'],single['R4']
        single['R3']='VIN LP'
    return single


def requests(b,p,selection):
    require(b['supply_v']==5 and b['temperature_c']==25 and p['offset_limit_mv']>=1.6,
            'Requalify device and offset limits for new operating conditions.')
    rows=[]
    for ref in connections(selection):
        if ref.startswith('U'):
            q=dict(code='C398357',mpn=OP,footprint=PACKAGE)
        elif ref.startswith('J'):
            q=dict(code='C49661',footprint='HDR-TH_2P-P2.54-V-F')
        else:
            value,tol,code={**selection['parts'],**AUX}[ref]
            q=dict(max_tol_pct=tol,footprint=ref[0]+'0603',code=code)
            if ref.startswith('R'):
                q.update(value=f'{value:.12g}Ω',min_power_mw=100)
            else:
                dielectric={'C3':'X7R','C4':'X7R','C5':'X5R'}.get(ref,'C0G')
                q.update(value=f'{value*1e12:.12g}pF',min_voltage_v=b['supply_v'],
                         properties={'Temperature Coefficient':dielectric})
        rows.append(dict(q,ref=ref,wd=q['code']))
    return requirements(rows)


def build(b,selection,hits):
    parts=[]
    groups={}
    fields={}
    for ref,names in connections(selection).items():
        item=hits[ref]
        matches=item['matches']
        require(len(matches)==1,f'{ref}: expected one verified library part, got {len(matches)}. {item["rejected_by"]}')
        part=matches[0]['part']
        parts.append(part)
        props={'Supplier Part':part['code'],'Manufacturer Part':part['mpn']}
        if ref[0] in 'RC':
            props['Value']=matches[0]['attributes']['Value']
        fields[ref]=props
        for number,net in enumerate(names.split(),1):
            groups.setdefault(net,{'required':[]})['required'].append(f'{ref}.{number}')
    scope='Single-ended sensor | 5 V | TLV9061 DCK | review schematic'
    rules=dict(scope=scope,source='TI SBOS839N Table 5-1 and SLOA024B low-pass equations. See synthesis.json.',
               groups=groups,parts=fields)
    m=selection['nominal']
    gain=dict(kind='noninv',title=f"GAIN   /   {m['gain']:.4g} V/V",refs=['U1','R1','R2'],op_pins=PINS)
    bypass=dict(kind='bank',title='BYPASS   /   U1    BULK',refs=['C3','C5'],top='VCC')
    if selection['topology']=='gain_then_unity_sk':
        direct=['AMP']
        cells=[gain,dict(kind='sallen_key',title=f"LOW PASS   /   f0 {m['f0_hz']:.0f} Hz     Q {m['q']:.3f}",
                         refs=['U2','R3','R4','C1','C2'],op_pins=PINS)]
        bypass.update(title='BYPASS   /   U1    U2    BULK',refs=['C3','C4','C5'])
    elif selection['topology']=='rc_then_gain':
        direct=['LP']
        cells=[dict(kind='filter',title='RC LOW PASS',refs=['R3','C2'],left='VIN'),gain]
    else:
        direct=[]
        cells=[dict(kind='gain_sk',title=f"ACTIVE LOW PASS   /   {m['gain']:.4g} V/V",
                    refs=['U1','R3','R4','C1','C2','R1','R2'],op_pins=PINS)]
    cells.extend([
        dict(kind='io',title='SENSOR IN',refs=['J1'],mirror=True),
        dict(kind='io',title='SIGNAL OUT',refs=['J2']),
        dict(kind='io',title='5 V INPUT',refs=['J3'],mirror=True),
        bypass])
    if selection['topology']!='gain_then_unity_sk':
        # With one amplifier, keep both connectors on the signal row, IN on the left.
        cells.insert(0,cells.pop(-4))
        direct=['VIN',*direct,'VOUT']
    sheet=dict(scope=scope,title='SENSOR FRONT END',
               subtitle=f"DC - {b['pass_hz']:g} Hz   /   {b['min_stop_db']:g} dB at {b['stop_hz']:g} Hz   /   REVIEW",
               view=[60,1080,150,750],step=5,gap=15,direct=direct,groups=cells)
    return dict(parts=parts,rules=rules),sheet


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('brief',type=Path)
    ap.add_argument('pool',type=Path)
    ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('--session',required=True)
    args=ap.parse_args()
    try:
        require(not args.out.exists(),'choose a fresh directory')
        b,bh=read_json(args.brief)
        p,ph=read_json(args.pool)
        r=solve(b,p)
        args.out.mkdir(parents=True)
        dump(args.out/'synthesis.json',dict(brief_sha256=bh,pool_sha256=ph,**r))
        queries=requests(b,p,r['selected'])
        info={}
        report=search_library(queries,connect(None,args.session,info),20,0)
        dump(args.out/'search.json',dict(info=info,**report))
        catalog,sheet=build(b,r['selected'],report['results'])
        dump(args.out/'catalog.json',catalog)
        dump(args.out/'sheet.json',sheet)
        print('Read-only catalog and sheet:',args.out)
        return 0
    except (OSError,ValueError,TypeError,KeyError,ArithmeticError,subprocess.SubprocessError) as exc:
        print('Stopped:',exc,file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())

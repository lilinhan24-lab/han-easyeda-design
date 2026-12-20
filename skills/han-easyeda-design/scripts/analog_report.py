"""Re-parse completed SPICE runs, including an intentionally bad capacitor swap."""
from math import isclose
from analog_spice import _parse,_deck,_check_response,MODEL_SHA256
from analog_metrics import measure
from analog_view import render
from check_schematic import require,read_json

LIMITS=[
    ('dc_mv','直流最大误差','mV','max_dc_error_mv'),
    ('pass_db','通带最大偏差','dB','max_pass_db'),
    ('stop_db','阻带最小衰减','dB','min_stop_db'),
    ('rise_pct','上升过冲','%','max_overshoot_pct'),
    ('fall_pct','下降过冲','%','max_overshoot_pct'),
    ('rise_ms','上升建立时间','ms','settle_1pct_ms'),
    ('fall_ms','下降建立时间','ms','settle_1pct_ms')
]


def failures(m,b):
    return [key for key,_,_,limit in LIMITS if
            (m[key]<b[limit] if limit=='min_stop_db' else m[key]>b[limit])]


def read_run(folder,parameters,completed):
    data={}
    for k in ('dc','ac','tran'):
        expected=_deck(k,parameters['values_si'],float(parameters['source_ohm']),float(parameters['guess_v']))
        require((folder/(k+'.cir')).read_text('ascii')==expected,'unexpected deck '+folder.name+'/'+k)
        data[k]=_parse(k,(folder/(k+'.csv')).read_text('ascii'),(folder/(k+'.log')).read_text('utf8'))
        require(completed[k]==len(data[k]),'incomplete output '+folder.name+'/'+k)
    _check_response(data)
    return data


def graph(b,nom,bad,samples,checks,corner_count):
    def curve(name,rows,fn):
        return dict(name=name,xy=[fn(*r) for r in rows])
    def plot(title,x,y,*traces,log=False):
        return dict(title=title,x_label=x,y_label=y,log_x=log,traces=list(traces))
    def ac(name,d,top):
        dc=d['ac'][0][2]
        return curve(name,[r for r in d['ac'] if r[0]<=top],lambda f,a,y:[f,y-dc])
    def step(name,d):
        return curve(name,d['tran'],lambda t,s,a,y:[t*1000,y])
    worst=max(samples,key=lambda k:samples[k][0]['rise_pct'])
    worst_dc=max(samples,key=lambda k:samples[k][0]['dc_mv'])
    worst_ac=max(samples,key=lambda k:samples[k][0]['pass_db'])
    def err(name,d):
        return curve(name,d['dc'],lambda x,a,y:[x,(y-4*x)*1000])
    plots=[
        plot('频率响应 · 相对 1 Hz','频率 / Hz','增益 / dB',
             ac('标称',nom,1e5),ac('C1、C2 互换',bad,1e5),log=True),
        plot('通带细节 · 采样至边界附近','频率 / Hz','增益 / dB',
             ac('标称',nom,b['pass_hz']),ac(worst_ac,samples[worst_ac][1],b['pass_hz'])),
        plot('双向阶跃 · 5 μs 边沿','时间 / ms','电压 / V',
             step('输出',nom),curve('前级',nom['tran'],lambda t,s,a,y:[t*1000,a]),step('电容互换',bad)),
        plot('上升沿 · 过冲与恢复','时间 / ms','电压 / V',
             *[curve(name,[r for r in d['tran'] if .0013<=r[0]<=.0026],
                     lambda t,s,a,y:[t*1000,y]) for name,d in [('标称',nom),(worst,samples[worst][1])]]),
        plot('直流传输 · 29 点','输入 / V','电压 / V',
             curve('输出',nom['dc'],lambda x,a,y:[x,y]),curve('输入',nom['dc'],lambda x,a,y:[x,x])),
        plot('直流误差 · VOUT − 4 VIN','输入 / V','误差 / mV',
             err('标称',nom),err(worst_dc,samples[worst_dc][1]))]
    return dict(title='传感器前端   /   四倍放大与二阶低通',
                model='TLV9061 DCK  ·  TI SBOMAG1 单通道 TLV9062 宏模型',
                conditions=f'5 V   ·   25 °C   ·   100 kΩ ∥ 20 pF   ·   标称与 {corner_count} 组容差端点采用 5 kΩ 源阻抗。另测 0 Ω 源与不同求解初值。电容互换仅作故障对照。',
                plots=plots,checks=checks)


def report(folder):
    from analog_verify import write
    doc=read_json(folder/'inputs.json')[0]
    done=read_json(folder/'completed.json')[0]
    b=doc['brief']
    require(doc['model_sha256']==MODEL_SHA256 and set(doc['runs'])==set(done),'model or runs changed')
    base={'nominal','seed-check','ideal-source','control-cap-swap'}
    corners=set(done)-base
    require(base<=set(done) and (not corners or corners=={f'corner-{n:02d}' for n in range(64)}),
            'missing simulation or partial corner sweep')
    results={}
    selected={}
    for name,config in doc['runs'].items():
        data=read_run(folder/name,config,done[name])
        results[name]=measure(data,b)
        if name in base:
            selected[name]=data
    good={n:m for n,m in results.items() if n!='control-cap-swap'}
    nom=good['nominal']
    ctrl=results['control-cap-swap']
    detected=failures(ctrl,b)
    consistent=all(isclose(val,good['seed-check'][k],rel_tol=1e-5,abs_tol=1e-6) for k,val in nom.items())
    checks=[]
    extremes={}
    def add(name,value,limit,status):
        checks.append({'metric':name,'value':value,'limit':limit,'pass':status})
    for key,label,unit,limit in LIMITS:
        low=limit=='min_stop_db'
        case=(min if low else max)(good,key=lambda n:good[n][key])
        val=good[case][key]
        extremes[key]=dict(run=case,value=val)
        add(label,f'{val:.4f} {unit}  ·  {case}',('≥ ' if low else '≤ ')+f'{b[limit]:g} {unit}',
            key not in failures(good[case],b))
    add('初值复跑','一致' if consistent else '不一致','逐项复核',consistent)
    add('故障对照识别',f"交换后偏差 {ctrl['pass_db']:.3f} dB",'须检出通带超限','pass_db' in detected)
    passed=all(c['pass'] for c in checks)
    samples={}
    for key in ('rise_pct','pass_db','dc_mv'):
        n=extremes[key]['run']
        if n not in samples:
            samples[n]=(good[n],selected[n] if n in selected else read_run(folder/n,doc['runs'][n],done[n]))
    view=graph(b,selected['nominal'],selected['control-cap-swap'],samples,checks,len(corners))
    write(folder/'metrics.json',dict(passed=passed,extremes=extremes,checks=checks,
           corner_count=len(corners),control_detected=detected,results=results))
    write(folder/'waveforms.json',view)
    with (folder/'waveforms.html').open('x',encoding='utf-8') as f:
        f.write(render(view))
    print('Checks:',passed,'| corner cases:',len(corners),'| injected fault:',detected)
    return passed

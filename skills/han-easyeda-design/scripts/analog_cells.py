"""Orthogonal single-op-amp cells. No topology inferred from part prefixes or pin order."""
if __package__:
    from .check_schematic import require,text
else:
    from check_schematic import require,text


_NAMES={
    'plus':('IN+','VIN+','+IN','+'),
    'minus':('IN-','VIN-','-IN','-'),
    'vcc':('V+','VCC','VDD','VCC+'),
    'gnd':('V-','VSS','GND','VEE','VCC-'),
    'out':('OUT','VOUT')
}


def _op(cell,block):
    ref=cell.refs[0]
    roles=block.get('op_pins')
    require(isinstance(roles,dict) and roles.keys()==_NAMES.keys() and all(map(text,roles.values())),
            f'{ref}: provide plus, minus, vcc, gnd, out pin numbers')
    keys={role:ref+'.'+num for role,num in roles.items()}
    pins=cell.raw[ref]
    require(len(pins)==5 and set(keys.values())==pins.keys() and pins.keys()<=cell.nets.keys(),
            f'{ref}: expected all five numbered op-amp terminals')
    for role,key in keys.items():
        label=str(pins[key].get('pinName','')).upper().strip().replace('−','-')
        require(not any(label in names and role!=name for name,names in _NAMES.items()),
                f'{key}: pin name {label} conflicts with {role}')
    sides=tuple(pins[keys[k]]['side'] for k in ('plus','minus','out','vcc','gnd'))
    triangle=sides==('left','left','right','top','bottom')
    package=sides==('left','right','left','right','left')
    require(triangle or package,f'{ref}: unsupported op-amp symbol orientation')
    placed=cell.place(ref,0)
    pos={role:cell.pins[key] for role,key in keys.items()}
    if triangle:
        # The stock DCK symbol puts the visible MPN through its vertical return stub.
        # Preserve the linked attribute. Only its anchor moves on this verified symbol.
        if placed.get('mpn')=='TLV9061IDCKR' and pos['gnd']==[0,-40]:
            placed['name_offset']=[15,-50]
        require(pos['minus'][1]!=pos['plus'][1],f'{ref}: inputs share an axis')
        cell.stub(keys['vcc'],0,1)
        cell.stub(keys['gnd'],0,-1)
    else:
        require(pos['out'][1]>pos['gnd'][1]>pos['plus'][1] and
                pos['vcc'][1]>pos['minus'][1]==pos['plus'][1],
                f'{ref}: unsupported package pin geometry')
        cell.stub(keys['vcc'],1,0)
        cell.stub(keys['gnd'],-1,0)
    return keys,pos,triangle


def _span(cell,ref):
    pins=cell.raw[ref]
    require(len(pins)==2 and pins.keys()<=cell.nets.keys(),f'{ref}: need two connected pins')
    p,q=pins.values()
    return abs(p['x']-q['x'])+abs(p['y']-q['y'])


def _ends(cell,ref):
    _span(cell,ref)
    nets={cell.nets[k] for k in cell.raw[ref]}
    require(len(nets)==2,f'{ref}: shorted two-terminal device')
    return nets


def _output(cell,net,start):
    # The free end is also the inter-cell routing port for sheet_layout._join.
    x,y=start
    d=cell.up(max(40,15+6*len(net)))
    cell.wire(net,start,cell.tip(x+d,y,1,0,net),branch=True)


def _divider(c,k,pos,feedback,lower,triangle):
    """Draw the negative feedback divider and return its output T point."""
    amp=c.refs[0]
    out,fb,gnd=map(c.nets.get,(k['out'],k['minus'],k['gnd']))
    require(_ends(c,feedback)=={fb,out} and _ends(c,lower)=={fb,gnd},
            f'{amp}: expected output-to-minus feedback and minus-to-ground lower arm')
    x,y=pos['minus']
    u,v=pos['out']
    span=_span(c,feedback)
    if triangle:
        side=1 if y>pos['plus'][1] else -1
        # Put the feedback arm beyond the supply stub on the inverting-input side.
        level=side*c.up(max(side*pt[1] for pt in c.gutter)+30)
        left=-c.up(span/2)
        node=[min(x-c.up(40),left-c.up(45)),level]
        tap=[max(u+c.up(45),left+span+c.up(45)),v]
        c.wire(out,k['out'],tap)
    else:
        node=[x+c.up(35),y-c.up(75)]
        left=node[0]+c.up(40)
        tap=[left+span+c.up(40),y]
        level=node[1]
        lane=u-c.up(35)
        upper=c.up(max(c.boxes[amp][3],v)+55)
        c.wire(out,k['out'],[lane,v],[lane,upper],[tap[0],upper],tap)
    a,b=c.pair(feedback,fb,(left,level),vertical=False)
    lo,hi=c.pair(lower,gnd,(node[0]-c.up(40)-_span(c,lower),level),vertical=False)
    c.wire(fb,a,node)
    c.wire(fb,node,hi,branch=True)
    c.wire(fb,node,[node[0],y],k['minus'],branch=True)
    c.wire(out,tap,[tap[0],level],b,branch=True)
    c.stub(lo,-1,0)
    return tap


def _noninv(c,k,pos,triangle):
    amp,feedback,lower=c.refs
    require(len({c.nets[p] for p in k.values()})==5,f'{amp}: unexpected short at non-inverting stage')
    c.stub(k['plus'],-1,0)
    tap=_divider(c,k,pos,feedback,lower,triangle)
    _output(c,c.nets[k['out']],tap)


def _sk(c,k,pos,triangle,gain):
    # The capacitor from the resistor midpoint goes to OUT, never to FB,
    # while the other capacitor terminates the non-inverting input to return.
    amp,first,second,cap,shunt=c.refs[:5]
    out,lp,gnd=map(c.nets.get,(k['out'],k['plus'],k['gnd']))
    nodes=_ends(c,first)&_ends(c,second)
    require(len(nodes)==1,f'{amp}: expected a single series junction')
    mid=next(iter(nodes))
    source=next(iter(_ends(c,first)-nodes))
    terminals={source,mid,lp,gnd,out,c.nets[k['vcc']]}
    require(len(terminals)==6 and
            _ends(c,second)=={mid,lp} and _ends(c,cap)=={mid,out} and _ends(c,shunt)=={lp,gnd},
            f'{amp}: check capacitor returns, resistor order and independent filter nodes')
    if gain:
        require(triangle,f'{amp}: gain_sk requires a triangular op-amp symbol')
        require(c.nets[k['minus']] not in terminals,f'{amp}: gain_sk requires an independent feedback node')
    else:
        require(c.nets[k['minus']]==out,f'{amp}: Sallen-Key cell expects a unity follower')
    x,y=pos['plus']
    xm,ym=pos['minus']
    xo,yo=pos['out']
    rail=[pt[1] for pt in c.gutter]
    side=1 if ym>y else -1
    # Keep the divider and shunt away from the rail labels and the minus return.
    lpnode=[x-c.up(100),y]
    p,q=c.pair(second,mid,(lpnode[0]-c.up(35)-_span(c,second),y),vertical=False)
    junction=[c.pins[p][0]-c.up(35),y]
    a,b=c.pair(first,source,(junction[0]-c.up(35)-_span(c,first),y),vertical=False)
    c.stub(a,-1,0)
    c.wire(mid,b,junction)
    c.wire(mid,junction,p,branch=True)
    c.wire(lp,k['plus'],lpnode)
    c.wire(lp,lpnode,q,branch=True)
    top=gnd if side>0 else lp
    s,t=c.pair(shunt,top,(lpnode[0],y+side*c.up(40+_span(c,shunt)/2)),center=True)
    line,ret=(t,s) if side>0 else (s,t)
    c.wire(lp,lpnode,line,branch=True)
    c.stub(ret,0,side)
    if triangle:
        # Two separate T points avoid an ambiguous 4-way junction.
        # The extra divider needs vertical space. Keep the capacitor outside
        # the rail's label gutter without pushing a second row off the page.
        level=-side*c.up(max(-side*v for v in rail)+(25 if gain else 35))
        if gain:
            # Place the divider after C2 so its route clears the shunt's return label.
            tap=_divider(c,k,pos,c.refs[5],c.refs[6],triangle)
        else:
            tap=[xo+c.up(45),yo]
            back=side*c.up(max(side*v for v in rail)+30)
            bend=xm-c.up(35)
            c.wire(out,k['out'],tap)
            c.wire(out,tap,[tap[0],back],[bend,back],[bend,ym],k['minus'],branch=True)
        port=[tap[0]+c.up(35),yo]
        c.wire(out,tap,port,branch=True)
    else:
        upper=c.up(max(c.boxes[amp][3],yo)+50)
        lane=xo-c.up(35)
        tap=[xm+c.up(80),upper]
        port=[tap[0],ym]
        level=upper+c.up(65)
        c.wire(out,k['out'],[lane,yo],[lane,upper],tap)
        c.wire(out,tap,port,branch=True)
        c.wire(out,port,k['minus'],branch=True)
    corner=port if triangle else tap
    start=c.up((junction[0]+corner[0]-_span(c,cap))/2)
    require(junction[0]<start and start+_span(c,cap)<corner[0],f'{cap}: capacitor too wide')
    f,h=c.pair(cap,mid,(start,level),vertical=False)
    c.wire(mid,junction,[junction[0],level],f,branch=True)
    c.wire(out,corner,[corner[0],level],h,branch=True)
    _output(c,out,port)


def draw_analog(cell,block):
    kind=block['kind']
    counts={'noninv':3,'sallen_key':5,'gain_sk':7}
    require(len(cell.refs)==counts.get(kind),f'{kind}: unexpected part count')
    keys,pos,triangle=_op(cell,block)
    if kind=='noninv':
        _noninv(cell,keys,pos,triangle)
    else:
        _sk(cell,keys,pos,triangle,kind=='gain_sk')

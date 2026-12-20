"""Place and connect one functional block in local, Y-up schematic coordinates."""
from collections import defaultdict
from itertools import groupby
from math import ceil

if __package__:
    from .check_schematic import require, text, identifier
    from .check_sch_grid import grid_spec, on_grid
    from .library_match import _position
    from .sheet_review import review
else:
    from check_schematic import require, text, identifier
    from check_sch_grid import grid_spec, on_grid
    from library_match import _position
    from sheet_review import review


OUT={'left':(-1,0),'right':(1,0),'top':(0,1),'bottom':(0,-1)}


def _label(net):
    # Estimated group-name span only. Recheck the actual font in the native rendering.
    return 15+sum(6 if ord(c)<128 else 10 for c in net)


def _text_width(value):
    return 5+sum(5 if ord(c)<128 else 8 for c in value)


class _Cell:
    def __init__(self,block,parts,symbols,nets,step):
        self.grid=grid_spec(step,(0,0))
        self.refs=block['refs']
        require(isinstance(self.refs,list) and self.refs and all(map(identifier,self.refs))
                and len(set(self.refs))==len(self.refs),'expected distinct refs in block')
        self.parts,self.symbols,self.nets=parts,symbols,nets
        self.placed,self.wires,self.gutter=[],[],[]
        self.pins,self.boxes,self.raw={},{},{}
        for ref in self.refs:
            require(ref in parts and parts[ref]['ref']==ref and ref in symbols,f'{ref}: missing part or symbol')
            b=symbols[ref]['bodyBBox']
            pins={}
            for p in symbols[ref]['pins']:
                num=str(p.get('pinNumber','')).strip()
                key=ref+'.'+num
                require(p.get('pinNumber') is not None and identifier(num) and key not in pins,
                        f'{ref}: blank or duplicate pin')
                require(p.get('side') in OUT and on_grid([p['x'],p['y']],self.grid),
                        f'{key}: unsupported pin side or incompatible grid')
                require({'left':p['x']<=b['minX'],'right':p['x']>=b['maxX'],
                         'top':p['y']>=b['maxY'],'bottom':p['y']<=b['minY']}[p['side']],
                        f'{key}: pin would route through symbol body')
                if key in nets:
                    require(text(nets[key]),f'{key}: missing net name')
                pins[key]=p
            require(pins and all(key in pins for key in nets if key.startswith(ref+'.')),
                    f'{ref}: missing symbol pins')
            self.raw[ref]=pins

    def up(self,x):
        return ceil(x/self.grid[0])*self.grid[0]

    def place(self,ref,angle,mirror=False,anchor=None,target=(0,0)):
        p=dict(self.parts[ref],rotation=angle,mirror=mirror,x=0,y=0)
        if anchor:
            a=self.raw[ref][anchor]
            x,y=_position(p,a['x'],a['y'])
            p.update(x=target[0]-x,y=target[1]-y)
        self.placed.append(p)
        for key,pin in self.raw[ref].items():
            self.pins[key]=_position(p,pin['x'],pin['y'])
        box=self.symbols[ref]['bodyBBox']
        xy=[_position(p,box[x],box[y]) for x in ('minX','maxX') for y in ('minY','maxY')]
        xs,ys=zip(*xy)
        self.boxes[ref]=[min(xs),min(ys),max(xs),max(ys)]
        return p

    def pair(self,ref,incoming,target,vertical=True,center=False):
        """The selected network determines the input terminal, never pin order or ref prefix."""
        keys=self.raw[ref]
        require(len(keys)==2 and all(k in self.nets for k in keys),f'{ref}: need two connected pins')
        by_net={self.nets[k]:k for k in keys}
        require(len(by_net)==2 and incoming in by_net,f'{ref}: cannot enter on {incoming}')
        a=by_net.pop(incoming)
        b=next(iter(by_net.values()))
        direction=OUT['top' if vertical else 'left']
        for angle in (0,90,180,270):
            pose=dict(ref=ref,x=0,y=0,rotation=angle)
            if tuple(_position(pose,*OUT[keys[a]['side']]))==direction:
                break
        if center:
            span=sum(abs(keys[a][dim]-keys[b][dim]) for dim in ('x','y'))
            target=(target[0],target[1]+self.up(span/2))
        self.place(ref,angle,anchor=a,target=target)
        axis=int(vertical)
        require(tuple(_position(pose,*OUT[keys[b]['side']]))==tuple(-n for n in direction)
                and self.pins[a][1-axis]==self.pins[b][1-axis]
                and (self.pins[a][axis]-self.pins[b][axis])*direction[axis]>0,
                f'{ref}: expected opposing collinear pins')
        return a,b

    def wire(self,net,*points,branch=False):
        # The host merges consecutive collinear segments in one create(). T points
        # must survive as endpoints of separate calls, with only one named group.
        row=dict(net=net,points=list(points))
        if branch:
            row['branch']=True
        elif any(w['net']==net for w in self.wires):
            row['label']=True
        self.wires.append(row)

    def stub(self,key,dx,dy):
        x,y=self.pins[key]
        net=self.nets[key]
        d=self.up(max(35,_label(net)))
        self.wire(net,key,self.tip(x+dx*d,y+dy*d,dx,dy,net))

    def tip(self,x,y,dx,dy,net):
        # The offline viewer can put names beyond free ends. Leave that area free
        # even though the editor may center the same name along the actual wire.
        span=_text_width(net)
        if dx:
            self.gutter.append([x+dx*span,y])
        else:
            self.gutter.extend(([x-span/2,y+dy*16],[x+span/2,y+dy*16]))
        return [x,y]

    def io(self,block):
        require(len(self.refs)==1,'io: expected a single symbol')
        ref=self.refs[0]
        p=self.place(ref,block.get('rotation',0),block.get('mirror',False))
        sides=defaultdict(list)
        for key,pin in self.raw[ref].items():
            direction=tuple(_position(p,*OUT[pin['side']]))
            sides[direction].append(key)
        for (dx,dy),keys in sides.items():
            axis=int(dy!=0)
            keys.sort(key=lambda k:self.pins[k][1-axis],reverse=bool(dx))
            reach=self.up(max([50]+[_label(self.nets[k])+15 for k in keys if k in self.nets]))
            def group(k):
                return self.nets.get(k),self.pins[k][axis]
            for (net,_),items in groupby(keys,group):
                if net is None:
                    continue
                run=list(items)
                x,y=self.pins[run[0]]
                tip=self.tip(x+dx*reach,y+dy*reach,dx,dy,net)
                if len(run)==1:
                    self.wire(net,run[0],tip)
                    continue
                # Merge adjacent equal-net pins into a local bus, stopping at NC gaps.
                d=reach-self.up(15)
                require(d>0,f'{net}: grid too coarse for bus tap')
                prev=[x+dx*d,y+dy*d]
                self.wire(net,run[0],prev)
                self.wire(net,prev,tip,branch=True)
                for k in run[1:]:
                    x,y=self.pins[k]
                    joint=[x+dx*d,y+dy*d]
                    self.wire(net,prev,joint,k,branch=True)
                    prev=joint

    def bank(self,top):
        upper,lower=[],[]
        x=0
        for ref in self.refs:
            a,b=self.pair(ref,top,(0,0),center=True)
            require(not lower or self.nets[b]==self.nets[lower[0]],f'{ref}: different bank returns')
            # Both bodies contribute to the pitch. A wider next symbol must not
            # cover the preceding symbol, its reference/value or the rail lead.
            if lower:
                prev=self.boxes[self.placed[-2]['ref']]
                box=self.boxes[ref]
                x=self.up(max(x+80,prev[2]+55-box[0]))
                self.placed[-1]['x']+=x
                self.pins[a][0]+=x
                self.pins[b][0]+=x
                box[0]+=x
                box[2]+=x
            upper.append(a)
            lower.append(b)
        for keys,sign in ((upper,1),(lower,-1)):
            if len(keys)==1:
                self.stub(keys[0],0,sign)
                continue
            y=sign*(max(sign*self.pins[k][1] for k in keys)+self.up(35))
            net=self.nets[keys[0]]
            taps=[[self.pins[k][0],y] for k in keys]
            for i in range(1,len(keys)):
                points=([keys[0]] if i==1 else [])+[taps[i-1],taps[i]]
                if i==len(keys)-1:
                    points.append(keys[i])
                self.wire(net,*points,branch=i>1)
                if i<len(keys)-1:
                    self.wire(net,taps[i],keys[i],branch=True)

    def chain(self,top):
        prev=None
        y=0
        for ref in self.refs:
            a,b=self.pair(ref,top,(0,y))
            if prev:
                self.wire(top,prev,a)
            else:
                self.stub(a,0,1)
            prev,top=b,self.nets[b]
            y=self.pins[b][1]-self.up(max(40,_label(top)))
        self.stub(prev,0,-1)

    def filter(self,left):
        require(len(self.refs)==2,'filter: expected series and shunt parts')
        a,b=self.pair(self.refs[0],left,(0,0),vertical=False)
        output=self.nets[b]
        x=self.pins[b][0]+self.up(max(55,_label(output)))
        c,d=self.pair(self.refs[1],output,(x,-self.up(35)))
        require(self.nets[d]!=left,'filter: return equals input')
        self.stub(a,-1,0)
        joint=[x,0]
        self.wire(output,b,joint)
        self.wire(output,joint,self.tip(x+self.up(45),0,1,0,output),branch=True)
        self.wire(output,joint,c,branch=True)
        self.stub(d,0,-1)

    def result(self):
        require(len(set(map(tuple,self.pins.values())))==len(self.pins),'coincident pins')
        groups=defaultdict(lambda:{'required':[]})
        for key in self.pins.keys() & self.nets.keys():
            groups[self.nets[key]]['required'].append(key)
        rules=dict(groups=groups,no_connect=list(self.pins.keys()-self.nets.keys()))
        plan=dict(parts=self.placed,wires=self.wires,rules=rules)
        report=review(plan,dict(pins=self.pins,body_boxes=self.boxes))
        require(not report['findings'],f"inspect block {self.refs}: {report['findings'][:1]}")
        xy=list(self.pins.values())+[p for w in self.wires for p in w['points'] if not isinstance(p,str)]
        for x,y,u,v in self.boxes.values():
            xy.extend(([x,y],[u,v]))
        xs,ys=zip(*xy)
        # Include a gutter for value, reference and pin text. No bounding-box
        # estimate can replace checking the EDA rendering after placement.
        right=max(max(xs)+10,max(b[2] for b in self.boxes.values())+45)
        gx,gy=zip(*self.gutter,[0,0])
        bounds=[-self.up(max(15-min(xs),-min(gx))),-self.up(max(15-min(ys),-min(gy))),
                self.up(max(right,max(gx))),self.up(max(max(ys)+20,max(gy)))]
        return dict(parts=self.placed,wires=self.wires,bounds=bounds)


def draw_cell(block,parts,symbols,nets,step=5):
    """Build a local block. The enclosing sheet assigns labels across blocks."""
    cell=_Cell(block,parts,symbols,nets,step)
    kind=block['kind']
    if kind=='io':
        cell.io(block)
    elif kind=='bank':
        cell.bank(block.get('top'))
    elif kind=='chain':
        cell.chain(block.get('top'))
    elif kind=='filter':
        cell.filter(block.get('left'))
    elif kind in ('noninv','sallen_key','gain_sk'):
        if __package__:
            from .analog_cells import draw_analog
        else:
            from analog_cells import draw_analog
        draw_analog(cell,block)
    else:
        raise ValueError(f'unsupported cell {kind}')
    return cell.result()

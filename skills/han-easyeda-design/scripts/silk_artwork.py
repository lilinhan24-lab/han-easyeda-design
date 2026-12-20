"""Strict subset of EasyEDA Pro metric artwork for the silk/mask overlay only."""
import math
import re

import shapely as sh
from shapely.geometry import LineString, Point, Polygon, box

if __package__:
    from .gerber_regions import _contour, require
else:
    from gerber_regions import _contour, require

# Exact macro identity matters. The same aperture name can have a different definition.
ROUND_RECT = ('%AMRoundRect*1,1,$1,$2,$3*1,1,$1,$4,$5*1,1,$1,0-$2,0-$3*1,1,$1,0-$4,0-$5*'
              '20,1,$1,$2,$3,$4,$5,0*20,1,$1,$4,$5,0-$2,0-$3,0*20,1,$1,0-$2,0-$3,0-$4,0-$5,0*'
              '20,1,$1,0-$4,0-$5,$2,$3,0*4,1,4,$2,$3,$4,$5,0-$2,0-$3,0-$4,0-$5,$2,$3,0*%')
NUM = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)'
DRAW = re.compile(r'G0([123])X([+-]?\d{1,9})Y([+-]?\d{1,9})'
                  r'(?:I([+-]?\d{1,9})J([+-]?\d{1,9}))?D0([123])\*')
LAYERS = {'GTO': ('TopSilkscreenLayer','TopSilkLayer'), 'GTS': ('TopSolderMaskLayer',),
          'GBO': ('BottomSilkscreenLayer','BottomSilkLayer'), 'GBS': ('BottomSolderMaskLayer',)}
# Chord error budget per circular boundary. Not a manufacturing clearance.
EPS = 0.0001


def _buffer(shape, radius):
    require(0 < radius < 1000, 'bad aperture radius')
    n = max(32, math.ceil(math.pi/4 * math.sqrt(radius/(2*EPS))))
    return shape.buffer(radius, quad_segs=n)


def _flash(pt, tool):
    kind, w, *dims = tool
    x,y = pt
    if kind == 'RoundRect':
        a,b,c,d = dims
        poly = Polygon([(x+a,y+b),(x+c,y+d),(x-a,y-b),(x-c,y-d)])
        require(poly.area > 0 and poly.is_valid, 'degenerate RoundRect')
        return _buffer(poly,w/2)
    if kind == 'C':
        return _buffer(Point(pt),w/2)
    h, = dims
    if kind == 'R':
        return box(x-w/2,y-h/2,x+w/2,y+h/2)
    dx,dy = max(w-h,0)/2, max(h-w,0)/2
    return _buffer(Point(pt) if w == h else LineString([(x-dx,y-dy),(x+dx,y+dy)]), min(w,h)/2)


def _curve(start, end, i, j, ccw):
    x,y = start[0]+i,start[1]+j
    radius = math.hypot(i,j)
    require(0 < radius and abs(math.dist((x,y),end)-radius) <= .00005, 'arc radius mismatch')
    a,b = math.atan2(-j,-i), math.atan2(end[1]-y,end[0]-x)
    sign = 1 if ccw else -1
    sweep = ((b-a)*sign) % math.tau or math.tau
    count = max(2, math.ceil(sweep / min(.04, math.sqrt(8*EPS/radius))))
    require(count <= 65536, 'arc too large')
    return [(x+radius*math.cos(a+sign*sweep*k/count), y+radius*math.sin(a+sign*sweep*k/count))
            for k in range(1,count)] + [end]


def artwork(raw, layer):
    """Reconstruct ink/openings in mm. Reject unknown polarity, commands and macros."""
    lines = [s.strip() for s in raw.decode('utf-8-sig').splitlines() if s.strip()]
    names = [s[11:-1] for s in lines if s.startswith('G04 Layer: ')]
    require(len(names)==1 and names[0] in LAYERS[layer], 'layer name mismatch or missing')
    require(lines[-1]=='M02*' and lines.count('M02*')==1, 'missing or repeated M02')
    headers = {'%FSLAX45Y45*%', '%MOMM*%'}
    tools, pending, notes = {}, [], []
    shape = sh.GeometryCollection()
    clear = macro = multi = False
    region = last = tool = None

    def flush():
        nonlocal shape
        if pending:
            batch = sh.union_all(pending)
            shape = shape.difference(batch) if clear else shape.union(batch)
            pending.clear()

    for pos,s in enumerate(lines[:-1],1):
        if re.fullmatch(r'G04[^*]*\*',s):
            continue
        if s in headers:
            headers.remove(s)
            continue
        require(not headers, 'expected metric FSLAX45Y45 header before drawing')
        if s in ('G75*','G01*','G90*'):
            multi |= s == 'G75*'
            continue
        if s in ('%LPD*%', '%LPC*%'):
            require(region is None, 'polarity switch inside G36')
            flush()
            clear = s == '%LPC*%'
            continue
        if s == ROUND_RECT:
            require(not macro and region is None, 'invalid macro redefinition')
            macro = True
            continue
        m = re.fullmatch(r'%ADD([1-9]\d+)(C|O|R|RoundRect),(.+)\*%',s)
        if m:
            key,kind,spec = m.groups()
            dims = spec.split('X')
            require(key not in tools and region is None and all(re.fullmatch(NUM,v) for v in dims),
                    'duplicate or invalid aperture')
            require(len(dims)=={'C':1,'O':2,'R':2,'RoundRect':5}[kind], 'aperture parameters')
            vals = list(map(float,dims))
            require(all(math.isfinite(x) for x in vals) and vals[0]>0 and
                    (macro if kind=='RoundRect' else min(vals)>0), 'unsupported aperture')
            tools[key] = (kind,*vals)
            continue
        m = re.fullmatch(r'(?:G54)?D(\d+)\*',s)
        if m:
            require(region is None and m[1] in tools, 'invalid tool selection')
            tool = tools[m[1]]
            continue
        if s == 'G36*':
            require(region is None,'nested region')
            region = []
            continue
        if s == 'G37*':
            require(region and len(region)>=4 and region[0]==region[-1], 'open region')
            try:
                poly = _contour(region)
            except ValueError:
                # A microscopic closing retrace along the first edge is seen in some Pro glyphs.
                require(layer in ('GTO','GBO') and len(region)>=5 and
                        0 < math.dist(region[0],region[-2]) <= .00005 and
                        LineString(region[:2]).covers(Point(region[-2])), 'ambiguous region')
                poly = _contour([region[-2],*region[1:-1]])
                notes.append({'line':pos,'closing_retrace_mm':math.dist(region[0],region[-2])})
            pending.append(poly)
            region = None
            continue
        m = DRAW.fullmatch(s)
        require(m, f'unsupported command at line {pos}: {s[:60]}')
        mode,x,y,i,j,op = m.groups()
        pt = int(x)/1e5,int(y)/1e5
        require((mode=='1' and i is None) or (mode!='1' and multi and i is not None and op=='1'),
                'ambiguous interpolation')
        if op=='2':
            if region is not None:
                require(not region,'multiple contours inside G36')
                region.append(pt)
        elif op=='3':
            require(tool and region is None,'flash without aperture or in region')
            pending.append(_flash(pt,tool))
        else:
            require(last is not None, 'no stroke start')
            points = [pt] if mode=='1' else _curve(last,pt,int(i)/1e5,int(j)/1e5,mode=='3')
            if region is not None:
                require(region, 'missing initial D02')
                region.extend(points)
            else:
                require(tool and tool[0]=='C','unsupported stroke aperture')
                pending.append(_buffer(LineString([last,*points]),tool[1]/2))
        last = pt
    require(not headers and region is None, 'incomplete artwork')
    flush()
    require(shape.is_valid,'invalid final geometry')
    return shape,notes

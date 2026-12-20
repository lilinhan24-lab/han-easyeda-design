"""Compare pre-close vs reopened editor geometry, including disconnected ground stubs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

if __package__:
    from .check_schematic import read_json, require
    from .route_style import xy, positive, name
else:
    from check_schematic import read_json, require
    from route_style import xy, positive, name


def inventory(receipt):
    require(isinstance(receipt,dict) and isinstance(receipt.get('lines'),list)
            and receipt['lines'] and isinstance(receipt.get('vs'),list), "need lines/vs readback")
    lines, vias, ids = Counter(), Counter(), set()
    for n,l,x,y,u,v,w,i in receipt['lines']:
        a,b = sorted((xy(x,y),xy(u,v)))
        require(type(l) is int and l in (1,2) and a!=b and name(i) not in ids,
                "unsupported layer, zero length or duplicate ID")
        ids.add(i)
        lines[name(n),l,round(positive(w),6),a,b] += 1
    for n,x,y,d,h,i in receipt['vs']:
        require(positive(d)>positive(h) and name(i) not in ids,"invalid via or duplicate ID")
        ids.add(i)
        vias[name(n),xy(x,y),round(d,6),round(h,6)] += 1
    return lines,vias


def compare(before,after):
    a,b=inventory(before),inventory(after)
    result={}
    for label,x,y in zip(('lines','vs'),a,b):
        result[label]=dict(before=x.total(),after=y.total(),
                           missing=sorted((x-y).elements()),added=sorted((y-x).elements()))
    fields=('pcb','project','pose','pins','zones','rules')
    changed=[k for k in fields if (k in before or k in after) and
             (k not in before or k not in after or before[k]!=after[k])]
    result['changed_context']=changed
    result['unchecked_context']=[k for k in fields if k not in before and k not in after]
    result['same']=not changed and a==b
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before",type=Path)
    parser.add_argument("reopened",type=Path)
    args=parser.parse_args(argv)
    try:
        before,h1=read_json(args.before)
        after,h2=read_json(args.reopened)
        result=compare(before,after)
        result['sha256']=[h1,h2]
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
        return 0 if result['same'] else 1
    except (OSError,ValueError,TypeError,OverflowError,KeyError) as e:
        print(json.dumps(dict(status="invalid",reason=str(e)),ensure_ascii=False))
        return 2


if __name__=="__main__":
    sys.exit(main())


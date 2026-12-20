"""Read-only EasyEDA Pro silk/opening overlay. Never modifies a fabrication archive."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import zipfile

import shapely as sh

if __package__:
    from .silk_artwork import artwork, require, EPS, LAYERS
else:
    from silk_artwork import artwork, require, EPS, LAYERS

PAIRS = {'top': ('GTO','GTS'), 'bottom': ('GBO','GBS')}


def digest(raw):
    return sha256(raw).hexdigest()


def measure(silk, mask, layer, opening, gap):
    ink, fixes = artwork(silk, layer)
    windows, more = artwork(mask, opening)
    out = dict(silk_sha256=digest(silk), mask_sha256=digest(mask), ink_mm2=ink.area,
               openings_mm2=windows.area, contour_notes=fixes+more, contacts=[],
               minimum_mm=None, intersection_count=0, overlap_mm2=0.0)
    if ink.is_empty or windows.is_empty:
        # An omitted or accidentally blank plot is not a positive clearance result.
        out['status'] = 'no_ink' if ink.is_empty else 'empty_mask'
        return out
    cross = ink.intersection(windows)
    distance = ink.distance(windows)
    # Locations are in the exported coordinate system (before drilling). One opening
    # may be hit multiple times. Never infer a component name by nearest neighbour.
    for geom in sh.get_parts(cross):
        if geom.area > 0:
            out['contacts'].append(dict(bounds_mm=list(geom.bounds),area_mm2=geom.area))
    out['contacts'].sort(key=lambda c:c['bounds_mm'])
    out.update(minimum_mm=distance, intersection_count=len(out['contacts']), overlap_mm2=cross.area)
    if not cross.is_empty:
        out['status'] = 'overlap' if cross.area else 'touch'
    elif distance < gap:
        out['status'] = 'below_clearance'
    elif distance <= gap + 6*EPS:
        out['status'] = 'near_limit'
    else:
        out['status'] = 'clear'
    return out


def screen_layers(files, clearance_mm=0.0):
    """Use only paired native layers from one export. Report unsupported data per side."""
    require(type(clearance_mm) in (int,float) and math.isfinite(clearance_mm) and clearance_mm>=0,
            'clearance must be finite, nonnegative and expressed in millimetres')
    result = dict(scope='silk_vs_openings_before_drill',clearance_mm=clearance_mm,sides={})
    by_ext = {ext:[name for name in files if name.upper().endswith('.'+ext)] for ext in LAYERS}
    for side,(ink,opening) in PAIRS.items():
        names = {k:by_ext[k] for k in (ink,opening)}
        row = {'files':names}
        result['sides'][side] = row
        if not any(names.values()):
            row['status']='missing_side'
        elif not all(len(lst)==1 for lst in names.values()):
            row['status']='missing_or_ambiguous'
        else:
            try:
                row.update(measure(files[names[ink][0]],files[names[opening][0]],ink,opening,clearance_mm))
            except (ValueError,OverflowError,sh.errors.GEOSException) as error:
                row.update(status='unsupported',reason=str(error))
    states = [s['status'] for s in result['sides'].values()]
    result['status'] = ('clear' if 'clear' in states and set(states)<={'clear','no_ink'} else 'review')
    return result


def check_package(raw, gap=0.0, *, candidate=None):
    with zipfile.ZipFile(BytesIO(raw)) as z:
        files = {}
        for item in z.infolist():
            if item.is_dir() or not item.filename.upper().endswith(tuple('.'+e for e in LAYERS)):
                continue
            require(item.filename not in files, 'duplicate layer in zip')
            files[item.filename]=z.read(item)
    result=screen_layers(files,gap)
    result['archive_sha256']=digest(raw)
    if candidate:
        name,data=candidate
        ext=Path(name).suffix.upper().lstrip('.')
        require(ext in ('GTO','GBO'), 'candidate must be a GTO or GBO')
        side='top' if ext=='GTO' else 'bottom'
        ink,opening=PAIRS[side]
        native=result['sides'][side]['files']
        require(all(len(names)==1 for names in native.values()), 'no unique native pair for comparison')
        trial=measure(data, files[native[opening][0]],ink,opening,gap)
        result['separate_candidate']=dict(name=name,side=side,**trial)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--clearance-mm',type=float,default=0.0)
    parser.add_argument('--candidate',type=Path,help='separate review plot, never overrides native results')
    args=parser.parse_args()
    try:
        other=(args.candidate.name,args.candidate.read_bytes()) if args.candidate else None
        report=check_package(args.archive.read_bytes(),args.clearance_mm,candidate=other)
    except (OSError,ValueError,RuntimeError,OverflowError,zipfile.BadZipFile,sh.errors.GEOSException) as error:
        print(json.dumps({'status':'invalid','reason':str(error)},ensure_ascii=False))
        return 2
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
    if any(s['status'] in ('unsupported','missing_or_ambiguous','missing_side') for s in report['sides'].values()):
        return 2
    return int(report['status']!='clear' or report.get('separate_candidate',{}).get('status','clear')!='clear')


if __name__=='__main__':
    raise SystemExit(main())

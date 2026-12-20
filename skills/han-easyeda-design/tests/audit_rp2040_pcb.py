"""Read-only RP2040 Minimal R3/S1 conversion checks. See rp2040-pcb.md for scope."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import sys
import zipfile

try:
    from shapely import LineString, Point, Polygon, make_valid, unary_union
    from shapely.affinity import rotate, translate
    from shapely.errors import GEOSException
except ImportError:
    print("Requires Python 3.10+ and Shapely 2.x.", file=sys.stderr)
    sys.exit(2)

_fixture = os.environ.get("HAN_EASYEDA_FIXTURE", "").strip()
DEFAULT = Path(_fixture) if _fixture else None
STEM = "RPI-RP2040-MINIMAL_R3-S1"
ARCHIVE = "bafb1716833aacafcfe633947912ce39cc1cd8c85ea962b9f6061e84627b4ad4"
# Only these four archived artifacts may be associated implicitly.
EXPORTS = {
    "rules": ("repair-final-rules.json", "a36f278896d452a3f190ccb9a57236c35f8d189c410f7632caba54b3c1db9955"),
    "sch_netlist": ("repair-final-sch-netlist.json", "af3ef6fa36ccdd23c92ab7c98c9a17f375ef81543030347f469c6518207c3a48"),
    "pcb_netlist": ("repair-final-pcb-netlist.json", "3ee629f6ce6d7338ebdb0e905c837087afaeda21f5794c4780d5a4394bb95b70"),
}
MIL = 0.0254
EPS = 1e-5  # mm, serialization only
EDGE = 0.003  # mm, exclude the boundary of discretized circles and arcs
AREA = 0.001  # mm²
USB = ("USB_D+", "USB_D-")
LIMITS = ("只比对本案例选定的归档数据，未运行编辑器、重铺、DRC 或生产输出。"
          "铜形指包内 POURED 记录，不推断重铺后状态、USB 阻抗或实物性能。"
          "未核验钢网、阻焊、实际装配或全部规则。")


class Report:
    def __init__(self):
        self.inputs, self.rows = {}, []

    def add(self, check, ok, detail):
        status = "unknown" if ok is None else ("pass" if ok else "fail")
        self.rows.append(dict(check=check, status=status, detail=detail))

    def run(self, fn, *args):
        try:
            fn(self, *args)
        except (ValueError, TypeError, IndexError, KeyError, StopIteration, AttributeError,
                GEOSException, ArithmeticError) as e:
            self.add(fn.__name__, None, f"格式或证据不完整 {type(e).__name__} {e}")

    def read(self, path):
        data = path.read_bytes()
        self.inputs[str(path.resolve())] = hashlib.sha256(data).hexdigest()
        return data

    def finish(self, as_json):
        counts = Counter(row["status"] for row in self.rows)
        rc = 1 if counts["fail"] else 2 if counts["unknown"] or not self.rows else 0
        if as_json:
            print(json.dumps(dict(inputs=self.inputs, checks=self.rows, summary=counts,
                                  limitations=LIMITS, exit_code=rc), ensure_ascii=False, indent=2))
        else:
            for path, digest in self.inputs.items():
                print(digest, path)
            for row in self.rows:
                print(f"[{row['status']}] {row['check']}  {row['detail']}")
            print(dict(counts), f"exit={rc}", LIMITS)
        return rc


def sexpr(data):
    """Parse the UTF-8 S-expression subset used by this KiCad fixture."""
    stack, root = [], None
    for t in re.findall(r'"(?:\\.|[^"\\])*"|[()]|[^\s()]+', data.decode("utf-8-sig")):
        if t == "(":
            node = []
            if stack:
                stack[-1].append(node)
            elif root is not None:
                raise ValueError("多个根节点")
            else:
                root = node
            stack.append(node)
        elif t == ")":
            stack.pop()
        else:
            stack[-1].append(json.loads(t) if t.startswith('"') else t)
    if stack or not root:
        raise ValueError("KiCad S 表达式不完整")
    return root


def parts(node, key):
    return [v for v in node if isinstance(v, list) and v and v[0] == key]


def one(node, key):
    return next(iter(parts(node, key)), [key])


def val(node, key, default=None):
    return (one(node, key) + [default])[1]


def xy(node, key="at"):
    return tuple(map(float, one(node, key)[1:3]))


def ref(node):
    return next(p[2] for p in parts(node, "property") if p[1] == "Reference")


def ki_poly(node):
    return Polygon([tuple(map(float, p[1:])) for p in parts(one(node, "pts"), "xy")])


def attributes(doc):
    out = defaultdict(dict)
    for a in doc["ATTR"].values():
        out[a["parentId"]][a["key"]] = a["value"]
    return out


class Board:
    """Read embedded component definitions and PCB primitives from this package only."""
    def __init__(self, data):
        with zipfile.ZipFile(BytesIO(data)) as z:
            src, = [p for p in z.namelist() if p.endswith(".epru")]
            lines = z.read(src).decode("utf-8-sig").splitlines()
        docs = defaultdict(dict)
        doc_type = None
        for line in lines:
            if not line.strip():
                continue
            left, right = line.split("||", 1)
            head = json.loads(left)
            value = right.removesuffix("|")
            kind = head["type"]
            if not value:
                # 4.1.128 can emit an empty CONFIG/META trailer. This audit
                # uses PCB/RULE and the matched CLI export, never CONFIG.
                if doc_type == "CONFIG" and kind == "META" and head.get("id") == "META":
                    continue
                raise ValueError("不支持带删除增量的工程记录")
            obj = json.loads(value)
            if kind == "DOCHEAD":
                doc_type = obj["docType"]
                doc = defaultdict(dict)
                docs[obj["docType"]][obj["uuid"]] = doc
            if kind in ("PAD", "PAD_NET", "POUR", "POURED", "LINE", "VIA") and head["id"] in doc[kind]:
                raise ValueError(f"重复记录 {kind} {head['id']}")
            doc[kind][head.get("id")] = obj
        self.pcb, = docs["PCB"].values()
        self.sch, = docs["SCH_PAGE"].values()
        attrs = attributes(self.pcb)
        self.components = {}
        for cid, c in self.pcb["COMPONENT"].items():
            name = attrs[cid]["Designator"]
            if name in self.components or c["layerId"] != 1:
                raise ValueError(f"重复位号或非顶层器件 {name}")
            self.components[name] = (cid, c, docs["FOOTPRINT"][attrs[cid]["Footprint"]])


def path_points(path, unit):
    """JLC coordinates use upward Y. Flatten circular arcs before changing handedness."""
    if path[0] == "CIRCLE":
        _, x, y, r = path
        return list(Point(x * unit, -y * unit).buffer(r * unit, quad_segs=256).exterior.coords)
    start = complex(*path[:2])
    points, i = [start], 2
    while i < len(path):
        op = "L"
        if isinstance(path[i], str):
            op, i = path[i], i + 1
        if op == "ARC":
            angle = math.radians(path[i])
            i += 1
            end = complex(*path[i:i+2])
            center = (start + end) / 2 + 1j * (end - start) / (2 * math.tan(angle / 2))
            steps = math.ceil(abs(angle) / .01)
            for j in range(1, steps):
                a = angle * j / steps
                points.append(center + (start - center) * complex(math.cos(a), math.sin(a)))
        elif op != "L":
            raise ValueError(f"未知轮廓命令 {op}")
        start = complex(*path[i:i+2])
        points.append(start)
        i += 2
    return [(p.real * unit, -p.imag * unit) for p in points]


def polygon(paths, unit=MIL):
    rings = [path_points(p, unit) for p in paths]
    return make_valid(Polygon(rings[0], rings[1:]))


def stored_copper(report, board):
    pours = board.pcb["POUR"]
    geometries = {}
    for key, record in board.pcb["POURED"].items():
        _, uid = json.loads(key)
        if uid not in pours:
            report.add("POURED", False, f"无对应铜区的旧填充 {uid}")
            continue
        pieces = []
        for f in record["pourFill"]:
            if f["fill"]:
                pieces.append(polygon(f["path"], MIL * 10))
            else:
                pieces.extend(LineString(path_points(p, MIL * 10)).buffer(f["strokeWidth"] * MIL * 5)
                              for p in f["path"])
        if pieces:
            geometries[uid] = unary_union(pieces)
    missing = sorted(pours.keys() - geometries.keys())
    report.add("POURED", True if pours and not missing else None,
               f"{len(geometries)}/{len(pours)} 有包内填充，缺失 {missing}")
    if not pours or missing:
        return None
    by_net = defaultdict(list)
    for uid, g in geometries.items():
        p = pours[uid]
        by_net[p["layerId"], p["netName"]].append(g)
    return {key: unary_union(items) for key, items in by_net.items()}


def world(geom, component):
    if component is None:
        return geom
    return translate(rotate(geom, -component["angle"], origin=(0, 0)),
                     component["x"] * MIL, -component["y"] * MIL)


def mounts(report, native, board, copper):
    holes, regions = [], defaultdict(list)
    for c, doc in [(None, board.pcb)] + [(c, fp) for _, c, fp in board.components.values()]:
        for p in doc["PAD"].values():
            h = p.get("hole") or {}
            if (p["layerId"] == 12 and p.get("plated") in (False, 0)
                    and h.get("holeType") == "ROUND" and h["width"] == h["height"]):
                holes.append((world(Point(p["centerX"] * MIL, -p["centerY"] * MIL), c), h["width"] * MIL))
        for r in doc["REGION"].values():
            if (r.get("regionType", "PROHIBIT") == "PROHIBIT"
                    and {4, 7, "COPPER"}.intersection(r.get("prohibitType", []))):
                for layer in ([1, 2] if r["layerId"] == 12 else [r["layerId"]]):
                    regions[layer].append(world(polygon(r["path"]), c))
        if doc["HOLE"]:
            report.add("NPTH 格式", None, "存在未适配的独立 HOLE 记录，须核对钻孔表")
    refs = sorted(r for r in native if r.startswith("MH"))
    if refs != ["MH1", "MH2", "MH3", "MH4"]:
        raise ValueError("原生安装孔位号不符合 R3/S1")
    for r in refs:
        fp = native[r]
        p, = [p for p in parts(fp, "pad") if p[2] == "np_thru_hole"]
        zone, = parts(fp, "zone")
        arc, = parts(one(one(zone, "polygon"), "pts"), "arc")
        center = Point(*xy(fp))
        radius = math.dist(xy(arc, "start"), xy(arc, "mid")) / 2
        if (xy(p) != (0, 0) or xy(arc, "start") != xy(arc, "end")
                or abs(center.distance(Point(xy(arc, "start"))) - radius) > EPS
                or val(one(zone, "keepout"), "copperpour") != "not_allowed"
                or set(one(zone, "layers")[1:]) != {"F.Cu", "B.Cu"}):
            raise ValueError("不支持此原生孔位或禁铜区形状")
        diam = float(val(p, "drill"))
        hits = [d for pt, d in holes if pt.distance(center) < EPS]
        ok = len(hits) == 1 and abs(hits[0] - diam) < EPS
        report.add(f"{r} NPTH", ok, f"{xy(fp)} mm，要求 Φ{diam:g} mm，识别到 {hits} mm")
        interior = center.buffer(radius - EDGE, quad_segs=256)
        for layer in (1, 2):
            gap = interior.difference(unary_union(regions[layer])).area
            report.add(f"{r} L{layer} 禁铺铜规则", gap < AREA, f"Φ{2*radius:g} mm 内未保护 {gap:.5f} mm²")
            if copper is None:
                report.add(f"{r} L{layer} 铺铜", None, "包内填充缺失")
                continue
            pours = unary_union([g for (k, _), g in copper.items() if layer == k])
            area = pours.intersection(center.buffer(radius, quad_segs=256)).area
            overlap = pours.intersection(interior).area
            report.add(f"{r} L{layer} 铺铜", overlap < AREA,
                       f"整圆覆盖 {area:.5f} mm²，向内缩 {EDGE} mm 后 {overlap:.5f} mm²")


def pads(report, native, board, names):
    by_pad = {tuple(json.loads(k)[1:]): v["padNet"] for k, v in board.pcb["PAD_NET"].items()}
    matched, modes, mismatches, net_errors, deviations = 0, Counter(), [], [], []
    report.add("器件位号", native.keys() == board.components.keys(),
               f"{len(native)} → {len(board.components)}，差异 {sorted(native.keys() ^ board.components.keys())}")
    for r in sorted(native.keys() & board.components.keys()):
        fp = native[r]
        cid, c, eda = board.components[r]
        candidates = {i: p for i, p in eda["PAD"].items() if p.get("plated") not in (False, 0)}
        angle = math.radians(float((one(fp, "at") + [0])[3]))
        ca, sa = math.cos(angle), math.sin(angle)
        for p in parts(fp, "pad"):
            if p[2] == "np_thru_hole":
                continue
            x, y = xy(fp)
            dx, dy = xy(p)
            center = Point(x + ca * dx + sa * dy, y - sa * dx + ca * dy)
            layer = 12 if p[2] == "thru_hole" else 1
            label = f"{r}.{p[1]} {p[2]} {dx:g},{dy:g}"
            hits = []
            for i, g in candidates.items():
                if str(g["num"]) == p[1] and g["layerId"] == layer:
                    dist = world(Point(g["centerX"] * MIL, -g["centerY"] * MIL), c).distance(center)
                    if dist < EPS:
                        hits.append((i, dist))
            if len(hits) != 1:
                mismatches.append(f"{label} 匹配 {len(hits)} 个")
                continue
            i, dist = hits[0]
            g = candidates.pop(i)
            matched += 1
            deviations.append(dist)
            expected = {None: None, "2": "DIRECT", "0": "NON_CONNECT"}[val(p, "zone_connect")]
            actual = g.get("connectMode")
            modes[expected or "继承"] += 1
            if actual != expected:
                mismatches.append(f"{label} {i} {expected or '继承'}→{actual or '继承'}")
            native_net = val(p, "net")
            actual_net = by_pad.get((cid, p[1], i))
            if (r, p[1]) == ("J1", "4") and actual_net == "":
                continue  # explicit NC in this reference schematic
            if not actual_net or names.setdefault(native_net, actual_net) != actual_net:
                net_errors.append(label)
        if candidates:
            mismatches.append(f"{r} 额外焊盘 {sorted(candidates)}")
    report.add("逐焊盘匹配与独立连接", not mismatches and matched == 215,
               f"匹配 {matched} 个，最大中心差 {max(deviations, default=0):.8g} mm，"
               f"原生 {dict(modes)}，差异 {len(mismatches)} 项 {mismatches[:12]}")
    report.add("焊盘网络分组", not net_errors and len(names) == len(set(names.values())) and matched == 215,
               f"源到目标一一映射 {len(names)} 个网络，异常 {net_errors[:12]}")


def routing(report, pcb, board, names, pro):
    old, new = defaultdict(list), defaultdict(list)
    for s in parts(pcb, "segment"):
        k = (names[val(s, "net")], {"F.Cu": 1, "B.Cu": 2}[val(s, "layer")], float(val(s, "width")))
        old[k].append(LineString([xy(s, "start"), xy(s, "end")]))
    for s in board.pcb["LINE"].values():
        if s["layerId"] in (1, 2):
            k = (s["netName"], s["layerId"], round(s["width"] * MIL, 5))
            new[k].append(LineString([(s[t+"X"] * MIL, -s[t+"Y"] * MIL) for t in ("start", "end")]))
    paths = {k: unary_union(ss) for k, ss in new.items()}
    delta = max(unary_union(old[k]).hausdorff_distance(paths[k]) for k in old.keys() & paths.keys())
    report.add("走线中心线", old.keys() == new.keys() and delta < EPS,
               f"网络/层/线宽 {len(old)}→{len(new)} 组，最大离散 Hausdorff 距离 {delta:.8g} mm")
    min_width = min(v["width"] * MIL for v in board.pcb["LINE"].values() if v["layerId"] in (1, 2))
    min_gap = min(a.distance(b) - (w + width) / 2
                  for (net, layer, w), a in paths.items() for (other, side, width), b in paths.items()
                  if net < other and layer == side)
    rules = pro["board"]["design_settings"]["rules"]
    default, = [c for c in pro["net_settings"]["classes"] if c["name"] == "Default"]
    report.add("现有直线几何", min_width + EPS >= rules["min_track_width"] and min_gap + EPS >= default["clearance"],
               f"最小线宽 {min_width:.8g} mm，同层异网最小线间距约 {min_gap:.8g} mm，仅比对源板默认要求")
    old_vias = parts(pcb, "via")
    new_vias = list(board.pcb["VIA"].values())
    for v in old_vias:
        hits = [u for u in new_vias if u["netName"] == names[val(v, "net")]
                and math.dist(xy(v), (u["centerX"] * MIL, -u["centerY"] * MIL)) < EPS
                and abs(float(val(v, "drill")) - u["holeDiameter"] * MIL) < EPS
                and abs(float(val(v, "size")) - u["viaDiameter"] * MIL) < EPS]
        if len(hits) == 1:
            new_vias.remove(hits[0])
    report.add("过孔网络和几何", not new_vias and len(old_vias) == len(board.pcb["VIA"]),
               f"原生 {len(old_vias)} 个，目标未匹配 {len(new_vias)} 个")


def zones(report, pcb, board, copper):
    main, = [z for z in parts(pcb, "zone") if val(z, "net") == "+3V3" and len(parts(z, "polygon")) == 3]
    outer, *holes = [ki_poly(p) for p in parts(main, "polygon")]
    target = outer.difference(unary_union(holes))
    # Include every same-net zone, regardless of client-specific IDs or splitting.
    source = unary_union([target] + [ki_poly(one(z, "polygon")) for z in parts(pcb, "zone")
                                    if z is not main and val(z, "net") == "+3V3" and val(z, "layer") == "F.Cu"])
    actual = unary_union([polygon(v["path"]) for v in board.pcb["POUR"].values()
                          if v["layerId"] == 1 and v["netName"] == "+3V3"])
    delta = source.symmetric_difference(actual).area
    report.add("+3V3 铜区轮廓", delta < AREA, f"顶层同网轮廓并集对称差 {delta:.8g} mm²")
    if copper is None:
        report.add("内孔与 USB 投影", None, "缺少完整的实际铺铜")
        return
    power = copper[1, "+3V3"]
    mcu, = [f for f in parts(pcb, "footprint") if ref(f) == "U3"]
    pin, = [p for p in parts(mcu, "pad") if p[1] == "42"]
    if (one(mcu, "at") + ["0"])[3] != "0" or val(pin, "net") != "+3V3":
        raise ValueError("参考芯片位置或引脚变更")
    center = Point(*(a+b for a, b in zip(xy(mcu), xy(pin))))
    report.add("U3.42 局部铜覆盖", power.covers(center), f"原生焊盘中心 {center}，仅检查顶层 +3V3 铜覆盖")
    for i, hole in enumerate(holes, 1):
        blank = hole.buffer(-EDGE)
        overlap = power.intersection(blank).area
        report.add(f"+3V3 内孔 {i}", overlap < AREA,
                   f"原生 {hole.area:.6f} mm²，内缩 {EDGE} mm 后有铜 {overlap:.6g} mm²")
    ground = copper[2, "GND"]
    for net in USB:
        tracks = [s for s in board.pcb["LINE"].values() if s["netName"].lstrip("/") == net]
        projection = unary_union([
            LineString([(s[t+"X"] * MIL, -s[t+"Y"] * MIL) for t in ("start", "end")]).buffer(s["width"] * MIL / 2)
            for s in tracks if s["layerId"] == 1])
        outside = projection.difference(ground).area
        ok = projection.area > 0 and all(s["layerId"] == 1 for s in tracks) and outside < AREA
        report.add(f"{net} 局部地铜覆盖", ok, f"连接器至串联电阻 {len(tracks)} 段，投影落在底层地铜外 {outside:.7g} mm²")


def rules(report, pro, board, exports):
    native = pro["board"]["design_settings"]["rules"]
    classes = {c["name"]: c for c in pro["net_settings"]["classes"]}
    base = classes["Default"]
    # In this 4.1.x serialization, these raw fields use mil and radii;
    # the API's exported form uses mm and diameters. Compare both sources.
    raw = {json.loads(k)[1]: v["ruleContext"] for k, v in board.pcb["RULE"].items()
           if v["ruleState"] == "DEFAULT"}
    tt = raw["SAFE"]["safeSpacing"][0]["content"]
    w = raw["TRACK"]["track"]["content"][0]
    v = raw["RADIUS"]
    expected = [base["clearance"], base["clearance"], native["min_track_width"], base["track_width"],
                native["min_through_hole_diameter"], native["min_via_diameter"], base["via_drill"], base["via_diameter"]]
    actual = [MIL * n for n in [tt[0][0], tt[5][0], w["stroMin"], w["stroDef"], 2*v["minInner"],
                                2*v["minRadius"], 2*v["defInner"], 2*v["defRadius"]]]
    labels = ["Track/Track", "Track/Via", "最小线宽", "默认线宽", "最小孔径", "最小外径", "默认孔径", "默认外径"]
    for name, a, b in zip(labels, expected, actual):
        report.add(name, abs(a-b) < EPS, f"原生 {a:g} mm，包内 {b:.8g} mm")
    if "rules" in exports:
        cfg = exports["rules"]["config"]
        safe = cfg["Spacing"]["Safe Spacing"]["copperThickness1oz"]
        track = cfg["Physics"]["Track"]["copperThickness1oz"]
        via = cfg["Physics"]["Via Size"]["viaSize"]
        if any(x["unit"] != "mm" for x in (safe, track, via)):
            raise ValueError("规则 API 单位不是 mm")
        table = safe["tables"]["1"]["content"]
        width = track["form"]["data"]["1"]
        d = via["form"]
        api = [table[safe["row"].index(row)][safe["column"].index("Track")] for row in ("Track", "Via")]
        api += [width["minValue"], width["defaultValue"]]
        api += [d[f"via{part}diameter{key}"] for key in ("Min", "Default") for part in ("Inner", "Outer")]
        mismatches = [label for label, a, b in zip(labels, actual, api) if abs(a-b) > EPS]
        report.add("包内规则与 API 导出", not mismatches, f"8 个字段，差异 {mismatches}")
    if "pcb_netlist" in exports:
        usb_rule(report, board.pcb, classes["USB_DIFF_90"], exports)


def usb_rule(report, pcb, pair, exports):
    """Check a direct differential pair selector. Other selector hierarchies require review."""
    source = f"源差分线宽 {pair['diff_pair_width']} mm、间距 {pair['diff_pair_gap']} mm"
    netlist = exports["pcb_netlist"]
    if not netlist.get("netClass") and not netlist.get("differentialPair"):
        report.add("USB_DIFF_90", False, source + "，PCB 网表中类及差分对均为空")
        return
    nets = {json.loads(k)[1].lstrip("/"): v for k, v in pcb["NET"].items()}
    plus, minus = (nets[k] for k in USB)
    name = plus.get("differentialName")
    if not name or minus.get("differentialName") != name:
        report.add("USB_DIFF_90", None, source + "，包内未找到两根 USB 线共享的差分对，需核对类绑定")
        return
    if not plus["isPositiveNet"] or minus["isPositiveNet"]:
        report.add("USB_DIFF_90", False, f"{name} 差分对极性错误")
        return
    selectors = [s["ruleKeyValue"].get("DIFFER_ENTAIL") for key, s in pcb["RULE_SELECTOR"].items()
                 if json.loads(key)[1] == ["DIFF_PAIR", name]]
    if len(selectors) != 1 or not selectors[0] or "rules" not in exports:
        report.add("USB_DIFF_90", None, source + f"，{name} 需核对规则选择器及当前配置")
        return
    rule_name = selectors[0]
    item, = [v for key, v in pcb["RULE"].items() if json.loads(key)[1:] == ["DIFFER_ENTAIL", rule_name]]
    api = exports["rules"]["config"]["Physics"]["Differential Pair"][rule_name]
    stored = item["ruleContext"]
    if (api["unit"] != "mm" or item["ruleState"] not in ("DEFAULT", "NORMAL")
            or not all(stored[k]["isOpen"] for k in ("stroWidth", "spacing"))):
        report.add("USB_DIFF_90", None, source + "，规则单位或启用状态待核")
        return
    width = stored["stroWidth"]["content"][0]["stroDef"] * MIL
    gap = stored["spacing"]["content"][0]["spacDef"] * MIL
    width_read = api["form"]["strokeWidthTables"]["data"]["1"]["defaultValue"]
    gap_read = api["form"]["diffPairSpacingTables"]["data"]["1"]["defaultValue"]
    ok = (abs(width - pair["diff_pair_width"]) < EPS and abs(gap - pair["diff_pair_gap"]) < EPS
          and abs(width - width_read) < EPS and abs(gap - gap_read) < EPS)
    report.add("USB_DIFF_90", ok, source + f"，{name} 直绑 {rule_name} 顶层默认值 {width:g}/{gap:g} mm")


def assembly(report, sch, board, exports):
    r2, = [s for s in parts(sch, "symbol") if ref(s) == "R2"]
    if val(r2, "dnp") != "yes":
        raise ValueError("参考工件 R2 装配状态不符合预期")
    saved, = [a for a in attributes(board.sch).values() if a.get("Designator") == "R2"]
    if "sch_netlist" not in exports:
        report.add("R2 DNP", None, "缺少同次原理图网表，不能仅凭图面标记判定")
        return
    comps = exports["sch_netlist"]["components"].values()
    props, = [c["props"] for c in comps if c["props"].get("Designator") == "R2"]
    if saved.get("Unique ID") != props.get("Unique ID") or saved.get("Value") != props.get("Value"):
        report.add("R2 身份", False, "原理图网表与工程包内的 R2 身份或标称值不同")
        return
    in_bom = props.get("Add into BOM")
    def dnp(row):
        return next((str(v).strip().lower() for k, v in row.items()
                     if k.lower() in ("dnp", "do not populate", "do not place")), None)
    flags = (dnp(saved), dnp(props))
    result = None
    if all(x in ("yes", "true", "1") for x in flags):
        result = True
    elif any(x in ("no", "false", "0") for x in flags):
        result = False
    report.add("R2 DNP", result, f"原生 dnp=yes，工程及导出 DNP={flags}，Add into BOM={in_bom}。"
               "BOM 收录与否不能单独证明贴装状态，需核对实际装配清单。")


def load_exports(report, args, archive):
    evidence = {}
    for key, (filename, digest) in EXPORTS.items():
        path = getattr(args, key)
        if path is None and archive and args.project is None:
            path = args.fixture / "evidence" / filename
        if path is None:
            report.add(key, None, f"未提供 --{key.replace('_', '-')}，未借用旧导出")
            continue
        try:
            data = report.read(path)
            original = hashlib.sha256(data).hexdigest() == digest
            if getattr(args, key) is None and not original:
                raise ValueError("归档数据指纹不符，未自动关联")
            if not archive and original:
                raise ValueError("导出物与历史包完全相同，新包需独立核验来源")
            evidence[key] = json.loads(data.decode("utf-8-sig"))
        except (OSError, ValueError) as e:
            report.add(key, None, str(e))
    a, b = [evidence.get(k, {}).get("projectId") for k in ("pcb_netlist", "sch_netlist")]
    if a and b and a != b:
        report.add("网表归属", False, "两份网表的 projectId 不一致，停止使用这两份网表")
        del evidence["pcb_netlist"], evidence["sch_netlist"]
    return evidence


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=DEFAULT,
                        help="含 original 和 evidence 的参考目录，缺省读取 HAN_EASYEDA_FIXTURE")
    parser.add_argument("--project", type=Path, help="指定检查的 .epro2，明确指定时关闭历史数据自动关联")
    for key in EXPORTS:
        parser.add_argument("--" + key.replace("_", "-"), type=Path, help="与当前包配套的 JSON")
    parser.add_argument("--json", action="store_true", help="向标准输出打印结构化结果")
    args = parser.parse_args()
    report = Report()
    if args.fixture is None:
        report.add("输入", None, "请用 --fixture 或 HAN_EASYEDA_FIXTURE 指定外部归档根目录")
        return report.finish(args.json)
    try:
        root = args.fixture / "original" / (STEM + "_public")
        pcb = sexpr(report.read(root / (STEM + ".kicad_pcb")))
        sch = sexpr(report.read(root / (STEM + ".kicad_sch")))
        pro = json.loads(report.read(root / (STEM + ".kicad_pro")).decode("utf-8-sig"))
        native = {ref(f): f for f in parts(pcb, "footprint")}
        data = report.read(args.project or args.fixture / "evidence" / "rp2040-repaired-final.epro2")
        archive = hashlib.sha256(data).hexdigest() == ARCHIVE
        exports = load_exports(report, args, archive)
        board = Board(data)
        copper = None
        try:
            copper = stored_copper(report, board)
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, GEOSException) as e:
            report.add("POURED", None, f"无法还原全部填充 {e}")
        names = {}
        report.run(mounts, native, board, copper)
        report.run(pads, native, board, names)
        report.run(routing, pcb, board, names, pro)
        report.run(zones, pcb, board, copper)
        report.run(rules, pro, board, exports)
        report.run(assembly, sch, board, exports)
    except (OSError, ValueError, KeyError, IndexError, TypeError, StopIteration, zipfile.BadZipFile) as e:
        report.add("输入", None, f"{type(e).__name__} {e}")
    return report.finish(args.json)


if __name__ == "__main__":
    sys.exit(main())

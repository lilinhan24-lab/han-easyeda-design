# 两层板布线几何复核

[route_style.py](../scripts/route_style.py) 用于找出需要目检的短折线、绕行和可疑短跳层。先按[试布流程](route-trials.md)确认目标网表、间距和连接，复核[实际参考铜](reference-check.md)后，再在同一组可行方案中比较线形。文中的阈值用于筛选案例，可调整，不能当作工艺限制。

## 跨线段收整与落盘复核

普通信号优先按[成组排线](route-alignment.md)处理。下述按长度、减弯修整的工具只用于产生备选，保留修整前的原始组。不要让后处理拆散等距主干、拉长斜角或错开成排拐点。只对明确有长度约束或需要排查的支路复核长度。


1. 在**同布局**原版上记录换层、地孔、分支、参考铜及线形。固定不可移动的器件、阻抗线、差分对、等长线、电流分流、护环和关键回路。授权可调整的普通网络逐一加入白名单。先试同层直走、同组扇出错位和成束转弯。若挤占其他网络，整体撤销该次尝试，再换顺序。
2. [route_polish.py](../scripts/route_polish.py) 接受本页 R/V 候选和焊盘表，在同层同宽线中跨图元搜索局部替代路径。它固定端点和焊盘、过孔的出线方向，跳过可识别的分支和变宽点。按减弯、长度和合并段数依次排序。下例的搜索走廊及边数仅为尝试参数，按封装和可用通道调整。碰到精细分支、铜区接点、颈缩和锁定线段时应主动排除该网。非精确接点需要独立检查。
3. `feasible` 是项目提供的验证函数，只有明确返回 `True` 才会采纳。每次采纳都重建候选再试下一处。传入独立的机械、连接和参考铜校验，缺少必要数据的候选只供人工预览。回调保持只读。脚本不能代替编辑器和 CAM 检查。

```python
from route_polish import polish
from route_trials import rank

def feasible(candidate, patch):
    trial = rank(pads, {"patch": candidate}, gap=gap, critical=critical,
                 track_keepouts=zones, min_widths=widths)
    return (trial["best"] == "patch" and board_constraints(candidate, patch)
            and compare_return_to_baseline(candidate))

selected, edits = polish(baseline, pads, editable, feasible=feasible,
                         corridor=20, window=7)
```

4. 写入副本后重铺两面，保持飞线计算。保存完成后读取线、孔及可用的工程身份、焊盘、规则、器件位置和区域。确认文档已保存后关闭再打开，重建铜区并重新读取。用 `python -B scripts/route_readback.py saved.json reopened.json` 对比。0 表示所给字段匹配，1 表示有差异，2 表示输入错误。结果忽略直线方向、线孔图元 ID 和六位小数以下的坐标浮动，保留重数，`unchecked_context` 标记没提供的字段。重开多了分段也先复核，不自动删除或重画。
5. 出现差异先核实工程、约束和用户编辑是否改变，再按网名、层、宽度、端点和实际铜形区分共线合并与真实丢段。仅在授权的副本中修补确认丢失的铜，禁止盲目覆盖整板。修复后重复保存与重开，核对实际焊盘和过孔，再按[录屏流程](visible-routing.md)执行飞线统计、DRC、导出、铜层与钻孔复查。有过丢段时增加一次独立重开，检查地护线等不一定有飞线的几何。
6. 4.1.128 的一次实际重布，首次提交显示无飞线且 DRC 通过，重开读到 603 段与 17 条飞线，提交前回执为 626 段。按差异恢复后复核通过。后续二次优化版连续重开均为 625 段、108 孔。这个记录说明只检查当前画布会漏掉问题，尚不能判定软件内部原因。回归见 [test_route_polish.py](../tests/test_route_polish.py)。

## 开源板观察

实际查看 [Feather STM32F405](https://github.com/adafruit/Adafruit-Feather-STM32F405-Express-PCB/blob/master/Adafruit%20Feather%20STM32F405%20Express.brd) 和 [Metro M4](https://github.com/adafruit/Adafruit-Metro-M4-Express-PCB/blob/master/Adafruit%20Metro%20M4%20Express.brd) 的板文件。前者普通 SPI 三条线各换层一次，后者各有两个过孔。先对照引脚顺序、通道和连接方向，再判断同组转折与换层能否协调。借鉴处理方法，不能将孔数、宽度或几何位置变成全板指标。回流复核可参照 [TI 高速布局指南](https://www.ti.com/lit/an/scaa082a/scaa082a.pdf)。

## 运行

在 Skill 目录执行，依赖 Python 3.10+、Shapely 2 和 GEOS 3.10+。脚本只读，向标准输出写入 JSON。只给第一个文件时输出单版分析。输入错误返回 2，分析完成返回 0。即使出现提示，也由设计者判断是否调整。

```powershell
python -B scripts/route_style.py old/final.json new/final.json --short-mil 10 --hop-mil 100 --detour-ratio 1.4
python -B scripts/route_style.py a.json b.json --pads pads2.json
```

- 编辑器回执使用 `lines` 每行 [网络, 层, 起点x, 起点y, 终点x, 终点y, 线宽, ID]、`vs` 每行 [网络, x, y, 外径, 孔径, ID] 及 `pins` 按焊盘物理 ID 索引的 [脚号, 网络, x, y, 层, 旋转角度, [形状, 宽, 高, …], …]。坐标及线宽单位为 mil。图形支持 RECT、OVAL、ELLIPSE。以旋转后的外包矩形排除焊盘区，编辑器通孔尺寸字段可能混用单位，按较大读数作为方形遮罩边长，并报告数量。仅适用于已核过字段单位与轴向的回执。不会据此推断焊盘加工尺寸。
- 候选使用 `R` 每行 [网络, 层, 线宽, [[x,y],…]]、`V` 每行 [网络, x, y, 外径, 孔径]。另给真实焊盘表，每行 [物理标识, 网络, x, y, 板上横向尺寸, 板上纵向尺寸, 层, 形状]，均为 mil、PCB 绝对坐标。换布局后用 `--after-pads` 指定第二版坐标。脚本不验证焊盘表与候选是否同版。引脚层 12 为通孔，1、2 为顶底层。仅处理直线和贯穿孔。
- 在 Python 中调用 `analyze(doc, pads=None, short_mil=10, hop_mil=100, detour_ratio=1.4)`。结果含 total、nets、flags，明细坐标为 mil。两份报告交给 `compare(a,b)` 得到后减前的差值。CLI 会附带输入文件摘要。网络新增或消失时，需先追查改名、漏线、换用铜区等情况。

## 如何判断

1. 同网同层中心线按交点分开，合并同向共线段。分叉、可识别的偏置接入、线宽改变、接触焊盘或过孔处截断。以这些位置为端点的区段用于分析。单纯把一条线拆成更多图元不会增加转折数。走线总长按原始线段相加，包含重复走线，未计垂直孔深、平面和封装内部。
2. `turns` 计区段内部转折，`sharp_turns` 单列方向改变超过 45° 的位置。仅当两个真实折点之间距离不大于 short_mil，才计入 `short_links`，其中前后反向转折的数量为 `short_zigzags`。不要把这个数和包含焊盘内转角的原始图元统计混用。
3. `short_hops` 要求两端为不同过孔、两孔在两层各只有一个走线出口、中间无分支且区段长度不大于 hop_mil。两孔之间上下层均有相连区段时列为 `parallel_via_pairs`，不作为普通短跳层。先查是否承担载流、接地和返回路径，再考虑省孔。
4. `detours` 比较区段长度与无障碍水平、垂直、45° 路径下界。下界为较大坐标差加上 (√2 − 1) × 较小坐标差。达到 detour_ratio 才提示。excess_mm 仅表示与下界的差距。保护器件、等长、净空及参考面均可能使绕行合理。首尾相同的区段记录为 `closed_chains`。
5. 对照每个网络的坐标和真实铜层逐段检查。先试同层直出、移动成组转折或就近接入同网铜，再看是否能少换层。保留确有用途的短线和回流过孔。调整后重新执行 DRC、网表与地铜检查。

此工具忽略未显式提供的铜区、孤岛、禁布和阻抗。铜边缘恰好接触、复杂叠线及贴近焊盘的分支可能漏判。无法替代拓扑、制造与电气验收。回归用例见 [test_route_style.py](../tests/test_route_style.py)。


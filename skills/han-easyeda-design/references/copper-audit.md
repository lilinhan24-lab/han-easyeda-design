# 双面地铜和走线读回

[检查函数](../scripts/copper_audit.py)依赖 Shapely 2。适用于两层、单一目标 GND、有明确网络映射、已验证的正片坐标和镀孔表。它接受解析后的几何对象，不能直接把一包未知 Gerber 当作已分网铜形。四层、负片、独立地、网桥、盲埋孔等应换用匹配的模型。

1. [重建铺铜](https://prodocs.lceda.cn/cn/pcb/place-copper-region/)，保存后等待标签变为无未保存修改。重新读取 PCB 和导出的 EPRU，确认项目、PCB、版本、两面实填及区域。关闭保留孤岛也要查所有接地引脚。焊盘或过孔本身可能让孤立的一块铜被保留。
2. 按层由焊盘、过孔、走线、填充和实际 GND 铺铜组成目标铜形。必须有每片铺铜的分网依据，无法确认的片段列为未判定。钻孔中心和槽孔方向与加工数据一致后，调用 `islands(ground, planes, pads, drills, npth)`。两套字典均以 1、2 为键，分别提供全部目标铜、仅铺铜的 Shapely 几何，坐标用 mm。锚点用 `id,net,pos,layer`，通孔层 12 另带 `hole.width,height`，这两个封装字段为 mil。镀孔带 `pos,d,len,shape`，直径、全长及几何均用 mm。非镀孔只需 `shape`。样例见[回归测试](../tests/test_copper_audit.py)。
3. 从铜形扣除钻孔。只有与实孔对齐且两面接触孔壁的目标网镀孔才能接通两层。先核对 `checks` 和主地电源入口，再看 `clusters`、`off_main_clusters_with_component_pads`、各层 `off_main_pour_mm2` 和无锚点铜。最大面积仅是主地候选。0.25 mm² 只是显示小片的筛选值。即使全部连通，仍要查回流绕路、细颈和热焊盘。
4. 补孔前检查两面是否有同网实铜、离异网和孔的余量、禁铜区及焊接空间。必要时在同一大片可填区两端分置过孔。重建后重新导出并重算，防止产生另一组断开的地。尖细悬臂铜按局部修整或禁铺处理。
5. 用 `snapshot(path)` 读取编辑器 `lines` 或 `line` 回执。按层、宽度、方向归一的分段事件与 EPRU、Gerber 三方核对。`compare_track_metal(actual,wanted,exact,other_art)` 接收同层走线列表 `(线宽,起点,终点)`，宽与坐标均为 X4.5 mm 的整数计数，`exact` 必须来自已执行的事件比对，`other_art` 返回其余真实铜形的函数。保留事件差异，区分单纯分段、重复叠线、被其它铜覆盖和裸露缺段。即便几何重合也不能跳过网表、重开或 DRC。

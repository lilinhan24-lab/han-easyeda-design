# 边布线边微调布局

目标是让引脚出线顺序、走线通道和返回路径彼此配合。已定板框的改版先留下原工程、原网表和实际走线，所有尝试在副本完成。

## 在布线中作决定

1. **冻结功能和机械条件**　明确可移动清单。接口的固定条件包含中心、面别、引脚方向、板边开口及插拔空间。螺丝孔还要检查螺帽、铜环和工具空间。IMU 轴向、光学中心、面板开孔、多排灯及高度限制按项目决定。不要因为器件在编辑器中没有锁定就推断可以挪动。
2. **找到造成绕行的对象**　将[线形检查](route-style.md)的坐标与过孔、焊盘和关键路径对照。检查整条网以及各分支。沿引脚出线方向试移一颗阻容、将上拉贴近所属支路、调整去耦方向，或将成组电阻按服务引脚节距排成一列。如果问题是主芯片扇出方向或多总线交叉，再试主芯片与必要伴随元件的成组调整。涉及新机械位置和电气拓扑的实质变更需符合任务范围。
3. **依据反馈重布**　用读回的真实焊盘推导新位置。排除封装、过孔、板边、孔槽、丝印、禁布、散热和回流条件冲突的候选。断开并重算受影响支路以及与新器件空间冲突的邻网。移去旧走线和废弃过孔，保留原有主干上仍需连接的分支、地护线和并联载流孔。用引脚的网络和实际位置确定目的端，不根据编号顺序猜测。
4. **同时核对去回路径**　对每一个完整候选核对原理图到 PCB 网络和逐引脚要求、线宽与电流瓶颈、快速信号过参考面、去耦回路、采样取点、开关区及真实铺铜。核实回流孔与两侧参考铜可靠相接。按网、按层看缺铜及与返回端的距离。若某条线缩短却使其他网失去参考，优先回退或连同邻线一起试布。禁止因为总指标变好而隐去关键路径恶化。
5. **保留、回退或继续移位**　把可行更优候选作为下一组的基准。把不通过的原因转为下一次试摆的条件。若同一通道继续受阻，换组、换出线顺序或回到上一个可行态。小步调整无收益时保留原状。局部候选之间同时移动了不同器件时，合并后须重新检查整板。
6. **写回与重开**　先比对工程、版次和未保存状态。实际修改过程中将受影响走线、孔、器件、位号和关联禁区一起处理。移动后重新读取焊盘，核对绑定网络、封装局部坐标和实际朝向。按[录屏与检查时机](visible-routing.md)控制可见性。重新铺铜，保存，关闭已保存的副本文档再打开。按[重开检查](route-style.md)逐段对比落盘几何，复核 DRC、飞线、丝印、Gerber、钻孔、装配面和 3D。发现丢线时按差异恢复并重复验证。

## 两层板离线试验 API

[联合试验脚本](../scripts/joint_trials.py) 支持顶面元件、90° 整数倍旋转、直线和贯穿孔。依赖 Shapely 2。用调用方提供的实际寻路函数或预计算的整板走线。它不会连接 EDA。四层板使用实际叠层的回流检查，不能用双层参考铜预筛代替。数据单位 mil，走线 R、过孔 V 和 pads 见[输入格式](route-style.md)。同号焊盘允许重复，保留独立物理标识，还要按来源 ID 单独比较。校验允许列表乱序，但归属、编号、网、层、形状、尺寸以及位置必须唯一匹配。位置容差只用于确认过的坐标量化。

```python
from joint_trials import neighborhood, improve
from route_alignment import visual_key

# 本例选择一组刚性平移候选。步距和可选角度由工程提供。
trials = neighborhood(state["pose"], refs, offsets, turns=allowed_angles)
result = improve(
    state, trials, independent=True, locked=locked, outline=outline,
    bodies=bodies, circular_bodies=screw_radii, body_gap=assembly_gap,
    gap=clearance, critical=critical, track_keepouts=track_zones,
    route=route_local, validator=check_returns,
    board_key=visual_key(lane),  # 本次调整的一条普通信号或同向线组的网名列表
)
next_state = result["best"]
```

- `state` 是具有 pose、pads、R、V 的字典。pose 用位号映射到绝对坐标与角度 [x,y,a]。bodies 给出各器件在未旋转时相对锚点的包络矩形 [xmin,ymin,xmax,ymax]。outline 用实际轮廓的顶点表示，圆弧可保守离散。circular_bodies 给出以锚点为圆心的机械包络半径。overhang 仅授予已核准伸出板边的固定器件，焊盘仍要在板内。板内孔槽和避让区另传 body_keepouts、copper_keepouts 和 track_keepouts。
- `neighborhood` 从同一个姿态生成绝对补丁。偏移为允许的 (dx,dy) 列表，旋转为相对逆时针角度。多件默认绕首件旋转，可另传 pivot 或整组 anchors。横排阻容逐件转向时先按关联引脚产生 anchors，再整体微移。每个试验也可显式提供 patch 和额外允许重布的 extra_nets。
- `route_local(new_state, affected_nets, trial)` 接收新位置、新焊盘与旧走线的独立副本。返回完整 R、V，也可返回实际 pads、issues、fails。回调内先移除对应的旧支路和过孔。脚本会拦截未授权网改动、重叠过孔及同层同宽同网重复线。若未提供回调，给每个试验附完整 R、V。
- `check_returns(previous, candidate)` 仅在项目验收条件满足时返回 True。它会取代缺省的对层投影比较，因此必须自行覆盖关键网、地铜、敏感区及局部瓶颈。保留预测和实际制造图形两份结果，检查它们的差异。脚本不推断电流、阻抗、实际热性能或任何未输入的约束。
- 同一组备选位置用 independent=True，每次都从该组基准重新寻路，避免重复叠加旧铜。顺序改进用 False，经验证的结果才传给下一轮。本技能绘制普通信号时显式传入下文的 `board_key`。不传时保留旧版脚本的保守筛选，可能因布线略长而错过更整齐的方案。自定义排序用 `key(metrics)` 或 `board_key(state, metrics)` 二选一，值越小越优。用 history 查看每组被拒原因、selected_index 和 delta，不能把降分视为电气认证。
- 同源副本保留图元 ID 时，用 `local_pin_specs(receipt)` 比较 CLI 复读的 pose 和 pins。pose 每项含 [x,y,角度,器件ID]，pins 以物理焊盘 ID 索引，记录 [编号,网络,x,y,层,角度,形状,孔,可选ID]。按元件局部坐标数值比较，避免 180 与 180.0 或负零造成误报。ID 重建时先以位号和独立物理焊盘建立映射。锁定件另外校验绝对坐标、角度和孔位。
- 多端网络分别列出全网铜线总长、关键两点间路径和支线。减少上拉支线时仍可能增加主线长度。合计指标改善也要逐网检查参考铜缺口。
- 测试使用 `python -B -m unittest discover -s tests -p test_joint_trials.py`。

## 人工设计与实测教训

[Adafruit TB6612 驱动板](https://github.com/adafruit/Adafruit-TB6612-Motor-Driver-Breakout-PCB) 将驱动芯片与两侧接线排的引脚顺序相配。实读板文件的 AIN1/2、BIN1/2、PWMA/B 都未换层。对照 [Feather STM32F405](https://github.com/adafruit/Adafruit-Feather-STM32F405-Express-PCB) 上的 SPI、Flash 和去耦，先按用途决定邻近关系，再选择各支路的转角和换层。结合 [TI 电机驱动板布局指南](https://www.ti.com/lit/an/slva959a/slva959a.pdf) 复核供电、去耦和地铜。不同板形和引脚排列不能直接套用孔数。

在一块 73.3 × 55 mm 复核板上，把 USB 配置电阻移到 CC 对应脚旁、旋转二极管，比在原位置继续优化路径更有效。另一个试验虽能减少两孔，却使两颗去耦电容的地铜与主地分离，因此淘汰。嘉立创 4.1.128 在一次修改中将跨焊盘直线合并，保存重开后少两段并产生四条飞线。根据前后差异补回后，连续重开验证一致。以上为个案观察。

## 同向成组布线

普通信号默认按[同向成组和斜角复核](route-alignment.md)先分配整组通道，再优化扇出和转角。逐层比较长斜线清单、正交长度占比、同组共行长度与短折，保留同尺度前后视图。按整组扇出、主干、转角的视觉效果取舍。若为了排齐需要挪动元件，只调整已获准的对象，重读焊盘后再布。长度、转角和过孔总数不淘汰候选，也不用于同分决策。

# 转板或更新 PCB 后复读双网表

在同步前记录变更依据，同步后重新从对应板卡分别导出原理图和 PCB 网表。从技能根目录运行[只读比较器](../scripts/check_transfer.py)，使用 Python 3.10+ 标准库。输入为嘉立创专业版 JSON 网表中的 `components`、`props`、`pinInfoMap`，按位号和脚号比对。不要把原理图网表本身复制成 PCB 侧输入。

```powershell
python -B scripts/check_transfer.py --sch "$batch/final-sch-netlist.json" --pcb "$batch/final-pcb-netlist.json"
$LASTEXITCODE
python -B tests/test_transfer.py --recheck $batch
```

这里的 `$batch` 为同批 RP2040 R3/S1 归档目录。其它项目替换两个输入路径，测试可省略归档参数。

### 明确声明的定位孔

无号焊盘可能折叠在同一个空键。单独比较双网表时仍列待核。新板计划可在 `pcb.mechanical_npth` 按位号声明源封装内已确认的定位孔数。转板后、布局恢复及最终导出时，执行器用同批工程包的目标 PCB、Unique ID、Footprint、PAD_NET、物理焊盘和网表交叉核对，并保留相应的 `mechanical-check.json`。只在电气检查副本里分开已核实的空号空网行。

自动识别仅涵盖无铜环、无编号、无网络、非金属化的圆形定位孔。数量、归属、形状或属性不符时暂停核对。独立钻孔、槽孔、屏蔽脚和承载电流的焊盘分别按图元与制造输出查验。原理图脚号与电气焊盘仍逐一核对，最终还要检查实际钻孔文件。

| 结果 | 核对动作 |
|---|---|
| 0 · `match` | 已导出对象中，共有位号的 Unique ID、Footprint、Value，带号端点和网名分组在本次范围一致。 |
| 1 · `review` | 查看 `review`。完整端点组相同但网络名称不同，先核对同步、网络规则绑定和标签。字段缺失、身份不唯一或无编号焊盘也需另查。 |
| 1 · `different` | 同时读 `differences`、`review`。定位到器件差异、缺脚或多脚、空网与带网状态改变、端点换网、拆网及合网。一个脚位改动可触发多条相关诊断，结合端点定位根因。 |
| 2 · `invalid` | 项目号冲突、位号重复、空号焊盘带网、数据不合格式等，先核实输入。 |

- 只把原理图明确标注 `Convert to PCB=no` 且 PCB 不存在的对象计入 `sch_only_non_transfer`，在比较前剔除其端点。若对象两侧都未导出，用[角色覆盖检查](role-coverage.md)及工程包追查。DNP 或不进 BOM 不代表无需转板。
- PCB 中空编号且空网的记录单列 `unnumbered_empty_pads`，不计作编号引脚。两侧同一个脚都是空网，不能证明设计应当悬空。需依据[原理图独立预期](schematic-checks.md)另查。
- 比较器按完整带号端点集合判断改名，不因网名相同或总数相等认定一致。两侧同样接错、同脚号的多个实体焊盘、实际铜连接、飞线、回流及 DRC 需独立核实。文件摘要及相同项目号不能证明修订、板卡或装配变体相同。
- RP2040 双层案例的 4.1.128 两份网表各 34 个位号，202 个带号端点，51 个非空网络，1 个端点两侧均为空网。额外四个空号空网行对应 MH1–MH4，状态为 `review`。仅在内存副本交换 J3.1 与 J3.2 的网名，数量不变，状态变为 `different`。

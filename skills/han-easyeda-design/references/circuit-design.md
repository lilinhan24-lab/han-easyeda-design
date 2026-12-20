# 从指标生成电路初稿

先按[系统架构](architecture.md)确定信号链、供电来源、参考地和模块依赖。计算结果要回代整机负载预算。用[自动排版](automatic-sheet.md)时可直接附加本页的 `--circuits`，逐脚校验选值与网络。

先由执行者从系统需求和原厂资料推导电路结构、器件边界、工作模式、引脚与候选集。用户只需补充会改变设计方向的需求。简单审图可直接计算当前选值，不必编制整板计划。

## 选择计算模型

| 任务 | 计算与案例 | 仍要检查 |
|---|---|---|
| 复位、使能、启动脚和普通 GPIO | [上拉下拉与 RC](size-passive.md)中的 `pull_resistor` | 上电时序、默认态、反向驱动、掉电漏电和采样时刻 |
| 一阶低通 | 同页 `rc_lowpass` | 信号源、实际负载、有效容量和 ADC 采样行为 |
| 去耦与局部储能 | [去耦与晶振](size-caps.md)中的 `decoupling` | 原厂逐脚要求、回路电感、稳压器稳定性和负载阶跃 |
| 无源晶体 | 同页 `crystal_load` | 晶体与主控的搭配、负阻、频偏、驱动功耗和温度边界 |
| 同相电压反馈运放 | [运放与低侧栅驱](size-active.md)中的 `opamp_noninv` | 实际电源和负载下的共模与摆幅、容性负载、噪声和相位裕度 |
| 单管低侧 NMOS | 同页 `mosfet_gate` | 对应工况的栅电荷、驱动器、开关应力、SOA 和温升 |
| 开漏通信线 | [接口与保护](size-interfaces.md)中的 `i2c_pullup` | SDA、SCL 分开核算，核实并联上拉、接插件、保护器件负载和输入阈值 |
| 单向两脚 TVS | 同页 `tvs` | 极性、相同测试条件的保证值、回流路径、过冲及受保护端瞬态限值 |
| LED、带电阻负载的分压 | [已有直流选值](component-sizing.md)的 `led_series`、`loaded_divider` | 沿用原有 `sizing` 格式。暂不使用下列片段生成器 |

### 先定边界，再比较器件

1. 以最难满足的要求反推器件能力。将每个工作点的电源、负载、温度、持续时间、波形、封装及电气限值写在同一行。另记录关键资料版本和图表。典型曲线只能支持估算，推荐工作范围与绝对最大值分别处理。
2. 优先用真实可采购的规格与库存建立候选。阻容候选可用所需系列中相邻标准值，但要回查实际料号的精度、耐压、温漂、温升和有效容量。不同有源器件、不同有效电容曲线或不同工况应分开建模。把拟选组合逐一回代每种工况，取同时符合全部条件的组合。
3. 按实际装配版本追踪其他支路。检查分压、并联终端、掉电反灌、电平不兼容、共用复位、调试夹具和外接板。一个网络多承担一种作用，就要复查相关模型的输入。无解时根据淘汰原因修改方案或扩大有依据的候选集，不暗改目标或额定值。
4. 选择时列出限制项、剩余裕量和成本口径。换料需重新核实原厂型号、封装、引脚、供应编号和库几何，再回查选型及布局。程序不会自行联网获取库存、价格或器件曲线。

## 操作方式

从下列三个入口中选择与任务相符的一种。在技能根目录执行。

```powershell
# 单个模型，输入为对应资料页的 spec 对象
python -B scripts/component_sizing.py spec.json

# 从电气条件生成候选、推荐值、端点网络和选型检查，默认只输出到终端
python -B scripts/draft_circuit.py assets/rc-circuits.json
python -B scripts/draft_circuit.py assets/stm32-circuits.json --out proposed.json

# 将同一组约束与绘图计划交叉核对，下面两条都不会启动客户端
python -B scripts/run_design.py assets/rc-demo.json --circuits assets/rc-circuits.json
python -B scripts/run_design.py assets/stm32-intent.json --circuits assets/stm32-circuits.json --auto-config assets/stm32-config.json
```

单模型输出的 `passing_indices` 为从 0 开始的合格候选序号。完整输入见 [RC 低通](../assets/rc-circuits.json)和 [STM32 启动脚与去耦](../assets/stm32-circuits.json)。[片段生成器](../scripts/draft_circuit.py)读取数组。每个元素包含以下内容。

- `source` 写明资料版本、工况、可选报价的币种与数量、尚未确认的假设。演示条件不能自动提升为项目实测数据。
- `spec` 使用对应模型页中的对象。给真实候选值，保证阻值按 Ω、容量按 pF 输入。对保护器件、同值不同特性的电容按型号核实并绑定 `supplier_parts`。仅按数值匹配时仍须复核实际料号。
- `ports` 将每个功能端映射到独立的 `["外部位号.脚号","目标网名"]`。同相运放输入额外列信号源引脚，如 `"input":["U1.3","VIN","J1.1"]`。按当前器件与封装的引脚定义填写。程序不能通过名称判断一个脚是否确实是正输入或阴极。
- `pins` 按下表给每个待选件的两个物理脚号，使用字符串。RC 示例中 C1 的顺序为 `["2","1"]`。同名位号、相同位置或位号前缀都不能代替引脚表。
- 可选 `quotes` 按整套组合列出 `values_ohm`、`values_pf` 和 `supplier_parts` 中适用于该行的全部映射，另给非负 `cost`。如 `[{"values_ohm":{"R1":1000},"values_pf":{"C1":100000},"cost":0.12}]` 是演示格式。先过电气限制，再在有报价的可行组合中选总价最低者。有缺价会列出，不能声称全市场最便宜。无报价时暂取输入顺序中首个可行组合，须再看其他候选的裕量和装配成本。

| 模型 | 元件一端 → 另一端，对应 `pins` 的脚号顺序 | 额外的 `ports` |
|---|---|---|
| 普通上拉、下拉 | `ref` 接 signal → supply 或 signal → return | 按 direction 只提供其中一组 |
| RC | `ref` 接 input → output，`cap_ref` 接 output → return | 无 |
| 去耦 | `refs` 中每只电容接 supply → return | 使用实际服务的电源脚与回流脚 |
| 晶振直连 | 两只电容依次接 xin → return、xout → return | xtal_in、xtal_out 为晶体两端，分别与主控 xin、xout 同网。含串阻时单独核算并按分网拓扑审查 |
| 同相运放 | `feedback_ref` 接 output → inverting，`ground_ref` 接 inverting → return | input 是同一通道的同相输入，另核电源与偏置 |
| 低侧栅驱 | `gate_ref` 接 drive → gate，`pulldown_ref` 接 gate → source | gate 与 source 属于同一只 MOS 管 |
| I²C | `ref` 接 signal → supply | 多条信号线逐条建模 |
| TVS | `ref` 接 line → return，按阴极、阳极依次填 | 生成器按顺序产生 cathode、anode 供后续校验 |

## 从初稿到实际绘图

每个 `fragment` 的 `rules` 是局部必连表与选值，`comparison` 保留失败原因，`sizing` 是可带入计划的检查条件。检查各片段之间的冲突，未建模的主芯片、供电脚、保护、未用脚和其他分支按原厂资料补齐。不要将片段直接当整板网表或可写入的图纸。

把候选带到[嘉立创器件库](library-selection.md)，核对实际型号、额定值、封装和端点。多组可行时可用[小批量报价](lot-cost.md)比较同一批装配的采购费用。更换料号后重算实际参数，尤其注意容差与直流偏压后的有效容量。

按[新板执行流程](cli-design.md)核对真实引脚、元件值格式、坐标和导线。首次用 `--circuits` 加载约束，主执行器核对原计划与推荐值、锚点和网络，符合才追加检查。已经选定其他可行组合时，直接复用片段的 `sizing` 核验计划选值，避免同一条重复添加。续跑与离线回放直接读取保存的计划。

查看 `sizing-check.json` 或终端报告中的 `other_pins`、`parallel_review`、`pending` 和各项裕量。明确标注数值的部分并联支路会触发额外检查。型号不明、未列入必连的支路、未知内部上下拉、复用脚状态或跨连接器负载仍须核实。检查实际导出网表的属性、网络、漏脚和附加负载，再按[关键路径试布](functional-links.md)追踪需要控制的回路。

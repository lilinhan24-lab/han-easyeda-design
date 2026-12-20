# 静态上下拉与一阶 RC

从[电路初稿](circuit-design.md)进入。两份完整输入放在 [STM32 示例](../assets/stm32-circuits.json)第一项和 [RC 示例](../assets/rc-circuits.json)。每项的 `spec` 可独立交给 [component_sizing.py](../scripts/component_sizing.py)。输入参数都由设计者结合实际工况提供。

## 设定默认状态的电阻

**先查模式。** 上电复位、引脚高阻、正常驱动、下载调试、外接模块断电时分别核对。在需要默认低电平的输入上用下拉，需要默认高电平且允许该电压的输入上用上拉。开漏总线按[接口模型](size-interfaces.md)检查。若内部电阻、跨电源域、外部开关分压或钳位支路显著，先画完整等效电路，不能套用单电阻模型。

[TI SLVA485 第 2～4 页](https://www.ti.com/lit/an/slva485/slva485.pdf#page=3)结合开漏状态输出和使能输入，说明最小阻值取决于驱动能力，最大阻值受输入阈值和漏电约束。读数据手册规定的保证工作点，绝对最大灌电流不能直接当作逻辑电平保证。

- `rail_v` 是已稳定的共用电源范围。按全部接收器、温度、电源角点取最小 VIL(max) 和最大 VIH(min)，分别填 `vil_max_v` 与 `vih_min_v`。预留 `margin_v` 后，低门限 L 为 VIL 减余量，高门限 H 为 VIH 加余量。总反向漏电取 `leakage_ua`，含外接设备和估计板面漏电，节点最坏总电容填 `node_pf`。
- `direction=up` 时，最低静态电压为 `F=Vmin−I漏·Rmax`，从 0 V 释放到 H 所需时间为 `Rmax·C·ln[F/(F−H)]`。反向驱动按保证 VOL(max) 填 `driver_level_v`，要求不超过 L。
- `direction=down` 时，最高静态电压为 `F=I漏·Rmax`。从 Vmax 释放到 L 所需时间为 `Rmax·C·ln[(Vmax−F)/(L−F)]`。反向驱动填最差 VOH(min)，要求至少为 H 且不高于共用电源下限。实际驱动器的保证电平与 `driver_ma` 必须来自同一工作点。
- 以 `Vmax/Rmin + I漏` 保守估计强制反向驱动电流上限，电阻功耗上限为 `Vmax²/Rmin`。以最迟释放至最早采样的可用时间填写 `deadline_us`。电源爬升、复位锁存时序、施密特迟滞、慢沿重复触发和掉电反灌仍需另查。

**BOOT0 案例。** [ST AN4325 表 6 与图 9](https://www.st.com/resource/en/application_note/an4325-getting-started-with-stm32f030xx-and-stm32f070xx-series-hardware-development-stmicroelectronics.pdf#page=22)给出另一封装的启动选择参考设计。[开源 STM32F030F4P6 板](https://github.com/nathancharlesjones/STM32F030F4P6-breakout-board)在 J2、R4、R5 上区分跳帽选择与固定启动两种装配。分析哪种支路实际存在，不能将不同版本同时按已装处理。

在本技能 STM32F030F4P6 示例中，BOOT0 还引至 J1.1。按 [DS9773 Rev 5 表 46](https://www.st.com/resource/en/datasheet/stm32f030f4.pdf#page=61)的 BOOT0 专门条件，VIL(max) 为 `0.3·VDDIOx−0.3`，VIH(min) 为 `0.2·VDDIOx+0.95`。该表脚注说明相关数据基于设计仿真。假定供电 3.0～3.6 V，保守取 0.60 V 和 1.67 V。不能把通用端口的漏电直接当成 BOOT0 保证值。示例的总漏电 5 µA、电容 50 pF、采样时间 5 µs 及外接驱动条件均为练习假设。

试算 1 kΩ 时反向驱动预算不足，100 kΩ 时达不到含裕量的低门限。10 kΩ 的最差静态电压约 0.0505 V，估计释放后约 1.04 µs 达到目标。实际使用前应核实 J1.1 的负载与启动采样窗口。

## 带源阻和电阻负载的低通

[ADI Basic Linear Design 第 8 章](https://www.analog.com/media/en/training-seminars/design-handbooks/basic-linear-design/chapter8.pdf#page=68)讨论了高阻负载下的无源 RC 基本节。这里在电容端作戴维南等效，把源电阻 Rs、串阻 R、对地负载 RL 一起考虑。电容接输出与回流端。模型只适用于线性、单极点、从 0 V 起始的正阶跃。

1. 令 `A=Rs+R`，则直流传输增益为 `RL/(A+RL)`，时间常数为 `(A∥RL)·C`。相对直流增益的 −3 dB 频率为 `1/(2π·τ)`。开路用 `load_ohm: null`，此时增益为 1。输入源阻、负载分别填上下界。
2. `candidates_pf` 提供标称容量。把公差、直流偏压、温度、老化后的容量比例填入 `effective_factor`，再叠加 `stray_pf`。不同规格有效比例不同时分开计算。按最大、最小时间常数比较整个截止频率范围。另查 `min_dc_gain`，避免负载导致直流幅度不足。
3. 相对最终输出值的误差进入 `error_pct` % 需要 `τ·ln(100/error_pct)`。以最大时间常数核对 `max_settle_us`。这不包含源驱动限流及运放建立时间。对实物上的 ADC，按采样开关、保持电容、采集时间和允许误差再核算。
4. `step_v` 是从零到最高输入的幅度。初始电流上界取 `V/(Rs,min+Rmin)`，阻耗为 `V²·R/(Rs,min+R)²`，在允许区间内取最接近 Rs,min 的 R 计算峰值。按实际允许脉冲功耗、源峰值能力和电容使用电压分别给 `max_power_mw`、`max_peak_ma`、`cap_limit_v`。模型保守地按全幅核对耐压。对重复阶跃还需核对平均发热和放电路径。

[ADI CN0577 输出滤波](https://www.analog.com/en/resources/reference-designs/circuits-from-the-lab/cn0577.html)在高速 ADC 驱动中使用 24.9 Ω、82 pF。按单节理想计算得到约 77.95 MHz，与文中数值一致。这里的截止频率远高于采样率的一半，设计目的包括抑制采样瞬态及保持建立精度，不能照搬成通用抗混叠设计。

在[本地 RC 演示板](../assets/rc-demo.json)上，试算 6 组阻容，仅 1 kΩ 与 100 nF 满足示例约束。估算截止频率 1.379～1.824 kHz，最低直流增益 0.978，进入最终值 1% 的最迟时间约 531 µs。改变负载、再并电容或接入另一个采样通道后重新计算。

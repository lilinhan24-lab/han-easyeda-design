# 通信接口与保护器件

先画出从连接器到接收端的完整路径，标出信号方向、供电域、参考地、是否可热插拔、未上电端及其允许注入电流。明确线缆、节点数、速率、负载与测试条件，再选模型。以下 JSON 可分别保存为 `spec.json`，在技能根目录运行 `python -B scripts/component_sizing.py spec.json`。数值是演示工况，实际用料应查具体数据表、装配版本和被保护端的限值。

## I²C 开漏上拉

按 [NXP UM10204 Rev. 7 表 10、11 和第 7.1 节](https://www.nxp.com/docs/en/user-guide/UM10204.pdf#page=43)及 [TI SLVA689A 公式 1～6](https://www.ti.com/lit/an/slva689a/slva689a.pdf#page=3)分别核对 SDA、SCL。此模型限共用同一电源、供电下限大于 2 V、纯电阻上拉、30%～70% 上升时间和 VOL 保证值不超过 0.4 V 的单段总线。存在电平转换、加速器、分段缓冲或固定门限时，按实际器件重新建模。

```json
{
  "kind":"i2c_pullup", "ref":"R3",
  "mode":"fast", "clock_khz":400,
  "supply_v":[3.1,3.5], "vol_max_v":0.4, "iol_ma":3,
  "leakage_ua":10, "bus_pf":[90,200],
  "parallel_ohm":[{"ohm":4700,"tol_pct":1}],
  "candidates_ohm":[1000,2200,4700],
  "tol_pct":1, "max_power_mw":50
}
```

| 模式 | 频率上限 | 单线电容上限 | 上升时间 |
|---|---:|---:|---:|
| `standard` | 100 kHz | 400 pF | ≤1000 ns |
| `fast` | 400 kHz | 400 pF | 20～300 ns |
| `fast_plus` | 1000 kHz | 550 pF | ≤120 ns |

- 先查所有参与拉低的器件在对应 VOL 下能保证的 IOL，使用最弱一端。不要把短路电流或绝对最大额定电流填入 `iol_ma`。核实所有设备支持该模式和频率。模式降频时仍按所选模式检查。时序表的例外另行查证。
- 把引脚、走线、排线、插座、TVS 和实际接入的探头电容合到同一根线的 `bus_pf` 上下限。将全线上可能同时出现的漏电绝对值上界填入 `leakage_ua`。列出同电源并联上拉 `parallel_ohm`，无则填空列表。并联支路是外部条件，须另查是否实装与功耗，计算脚本只绑定 `ref` 这只新增电阻。
- 逐支路取总容差并联合成 `Rmin、Rmax`。拉低检查 `(Vmax−VOL)/Rmin + I漏 ≤ IOL`。新增上拉电阻按持续接地算 `Vmax²/R新,min`。高电平最差余量为 `0.3Vmin−I漏·Rmax`，按表 11 保留至少 `0.2Vmin`。
- 无漏电时 `tr = ln(7/3)·R·C`。考虑最坏漏电时由 RC 方程得到 `tr = RC·ln[1+0.4Vmin/(0.3Vmin ± I漏·R)]`。最快取加号及最小 R、C，最慢取减号及最大 R、C。最慢项分母非正时达不到 VIH，返回 `null` 并淘汰。下降沿、时钟延长、时序余量与掉电反灌需单独核实。

本例 1 kΩ 与已有上拉并联后灌电流超限，4.7 kΩ 上升沿过慢，2.2 kΩ 通过上述筛选。[SparkFun BMI270 原理图](https://docs.sparkfun.com/SparkFun_Qwiic_6DoF_BMI270/assets/BoardFiles/SparkFun_Qwiic_6DoF_BMI270-Schematic.pdf)的 R1、R2 各为 2.2 kΩ，接到同一上拉跳线。[硬件说明](https://docs.sparkfun.com/SparkFun_Qwiic_6DoF_BMI270/hardware_overview/)解释了多模块串接时的并联影响。实际设计应核实各板跳线状态并逐线重算，不直接沿用该阻值。

接入绘图计划时，用实际器件引脚作为独立锚点。例如 `ports` 填 `{"signal":"U1.7","supply":"U1.1"}`，`pin_nets` 填 `{"R3.1":"SDA","R3.2":"3V3"}`。该例假设 U1.7 位于 SDA、U1.1 位于 3V3。脚号仅演示格式。

## 单向 TVS 浪涌筛选

本模型只覆盖正常电压非负、单路跨接的两端单向 TVS，阴极接信号，阳极接参考地。单次输入只对应一种浪涌波形、温度和预偏电压。对所有关键工况逐一重算同一候选。ESD、EFT、持续误接电源、双向差分总线、多线阵列、轨到轨导流和串联限流网络需单独检查。

```json
{
  "kind":"tvs", "ref":"D3", "waveform":"8/20us",
  "temperature_c":25, "prebias_v":0, "signal_max_v":3.6,
  "peak_a":[5,4], "pin_limits_v":[-2,9], "overshoot_v":0.3,
  "cap_budget_pf":12, "leak_budget_ua":1,
  "candidates":[
    {"supplier_part":"C900000001", "basis":"limit", "waveform":"8/20us",
     "temperature_c":[0,70], "prebias_v":0, "vrwm_v":4,
     "rated_peak_a":[8,8], "clamp_at_a":[5,4], "clamp_max_v":[8.2,1.5],
     "cap_max_pf":10, "leak_max_ua":0.5, "vbr_max_v":6, "rdyn_max_ohm":0.5},
    {"supplier_part":"C900000002", "basis":"limit", "waveform":"8/20us",
     "temperature_c":[0,70], "prebias_v":0, "vrwm_v":4,
     "rated_peak_a":[8,8], "clamp_at_a":[5,4], "clamp_max_v":[8.8,1.5],
     "cap_max_pf":8, "leak_max_ua":0.5}
  ]
}
```

两个采购编号和所有参数均为虚构的回归样例，不用于采购。第一项考虑动态电阻后的正向电压上界取 8.5 V，再计入寄生过冲，得到受保护脚电压范围 −1.8～8.8 V。第二项同样满足耐流条件，计入过冲后正端达到 9.1 V，超过 9 V 预算。

例如 `ports` 填 `{"line":"U2.1","return":"U2.2","cathode":"D3.1","anode":"D3.2"}`，`pin_nets` 填 `{"D3.1":"IN","D3.2":"GND"}`。U2.1、U2.2 在此分别代表被保护端和其参考端。按真实料号查正负极与封装焊盘映射，不能默认 1 脚为阴极。

1. 按[TI SLVAE37 第 2 节](https://www.ti.com/lit/an/slvae37/slvae37.pdf#page=3)区分正常最高工作电压、反向工作电压 VRWM、击穿、峰值电流和钳位电压。按发生器波形、源阻抗、耦合与分流路径求 TVS 实际峰值电流上界。不能直接使用发生器开路电压替代电流。
2. `peak_a`、`rated_peak_a`、`clamp_at_a`、`clamp_max_v` 均按 **正脉冲、负脉冲幅值** 的顺序填正数，负向使用实际正向导通钳位数据。`pin_limits_v` 为受保护端带符号的下、上限，应有对应持续时间的器件依据并考虑余量。工况波形仅接受 `8/20us` 或 `10/1000us`。候选按温度覆盖范围、相同预偏、相同波形和相同钳位测试电流严格比对。若条件不同，回查厂家曲线和试验，不自动换算。
3. `basis` 取 `limit` 时，输入者须已核实所有上界和最低保证值的依据。只有典型值或推测值时分别用 `typical`、`estimate`，结果不得通过。可选的 VBR、Rdyn 必须成对提供，且在该波形、工作区和温度下适用。正向取 `max(Vclamp,max, VBR,max + I峰·Rdyn,max)` 作保守复核。不能仅靠线性估算确认钳位能力。
4. `overshoot_v` 为两方向额外电压绝对值上界，要考虑寄生电感、地弹与参考地差异。[TI SLVA680A 第 2 节](https://www.ti.com/lit/an/slva680a/slva680a.pdf#page=4)解释了 `L·di/dt`。核查连接器到保护件及其泄放路径，避免把冲击电流引入敏感区。将保护器件的最大电容和漏电计入对应接口总预算。还需复核正常信号斜率、重复冲击、热条件、失效模式及整机测试。

[TI TVS0500 数据表 Rev. C](https://www.ti.com/lit/ds/symlink/tvs0500.pdf#page=11)图 10 用 TVS 保护 TPS768 输入。第 7.6 节在正向 43 A、8/20 µs、27°C、零预偏下列出钳位典型值 9.2 V 和最大值 9.5 V。负向另有单独的测试条件。不能把正向典型值当成双向保证，或将多引脚器件直接塞进两脚拓扑。

## 其他接口的审图检查

| 接口及参考设计 | 先核对什么 |
|---|---|
| [FTDI FT232R 图 6.4](https://www.ftdichip.com/Support/Documents/DataSheets/ICs/DS_FT232R_V212.pdf#page=26) | 图中跳线决定 VCCIO，不能由 USB 的 5 V 推断串口输出电平。按方向检查 TX→RX，分别核 VOH,min ≥ VIH,min、VOL,max ≤ VIL,max、掉电与过压限制、参考地和硬件流控。板级 UART 与 RS-232 物理接口之间应核对转换器。 |
| [Raspberry Pi RP2040 硬件指南第 2.4.1 节](https://datasheets.raspberrypi.com/rp2040/hardware-design-with-rp2040.pdf#page=12) | 核对 DP/DM、VBUS、供电与角色。该芯片图 9 的 R3、R4 为靠近芯片的 27 Ω 串阻，内部已实现所需上下拉。换 PHY 后重查片内终端与上拉策略。把差分阻抗、连续参考面及保护件电容列入转板检查。 |
| [TI SLLA272D 图 6-1、7-1](https://www.ti.com/lit/an/slla272d/slla272d.pdf#page=3) | RS-485 先核真值表、半双工 DE 与接收使能在复位期间的状态、线缆阻抗和支线延时。图中 120 Ω 双端终端并联为 60 Ω。空闲偏置先算无接收负载的 `Vdiff=Vmin·60/(R上+60+R下)`，再计入节点负载、终端容差、噪声与驱动能力。偏置与终端不宜在每个节点重复装。 |
| [TI TIDA-00731 原理图及测试](https://www.ti.com/tool/TIDA-00731)和[设计指南](https://www.ti.com/lit/ug/tiduas1b/tiduas1b.pdf#page=18) | 该设计比较 RS-485 收发器、外接 TVS 和脉冲电阻组合。分别跟踪 A、B 对地及线间应力，共模范围允许负压时，不得套用上述单向模型。更换收发器、线缆或保护器后，重新核算残压、脉冲能量和正常信号衰减。 |

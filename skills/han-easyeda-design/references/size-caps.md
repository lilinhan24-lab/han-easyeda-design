# 去耦网络与晶振负载电容

先从器件手册确定用途、服务引脚和边界。每段 JSON 可单独保存为 `spec.json`，在技能根目录运行 `python -B scripts/component_sizing.py spec.json`。每行候选按 `refs` 的顺序给值，电容统一为 pF，100 nF 填 100000。若同值不同料号会改变结论，所有候选都应填写 `supplier_parts`，按位号给出实际采购编码。

## 去耦与局部储能

**先定电路。** 对每个供电脚查电压窗口、推荐电容、介质和放置要求，区分数字、模拟、基准、内置稳压器输入与输出。对照实际电源树检查上电顺序、回灌与启动浪涌。稳压器另核稳定所需的有效容量及 ESR 上下界。

[RP2040 最小系统图 5、6 和 §2.1.3](https://datasheets.raspberrypi.com/rp2040/hardware-design-with-rp2040.pdf#page=9)展示了两种取舍。因布线空间受限，48、49 脚共用 C9，需评估路径电感及供电噪声。VREG_IN 与 VREG_OUT 则各自使用 1 μF，并有稳定性条件。其他芯片需按各自手册重新设计。

**再算瞬态预算。** 单次只选一组确实可以在指定时间尺度共同供电的并联电容。不能把磁珠另一侧或同名网络远端的电容全部累加。根据 [ADI LT1585 数据手册图 1](https://www.analog.com/media/en/technical-documentation/data-sheets/158515fa.pdf#page=5)，分别估算 ESR、寄生电感和电荷缺口的电压项，再将幅值相加做一阶筛查。

```json
{
  "kind":"decoupling", "refs":["C1","C2"],
  "step_ma":80, "rise_ns":4, "unserved_ns":100,
  "rail_peak_v":3.6, "max_droop_mv":100,
  "candidates":[
    {"values_pf":[100000,22000], "effective_min_pf":[70000,15000],
     "voltage_limit_v":[6.3,6.3], "bank_esr_max_mohm":20, "loop_inductance_nh":0.8},
    {"values_pf":[100000,100000], "effective_min_pf":[70000,70000],
     "voltage_limit_v":[6.3,6.3], "bank_esr_max_mohm":20, "loop_inductance_nh":0.8}
  ]
}
```

- 上例为演示工况。用引脚最低工作电压与最差静态供电之差扣除其他噪声预算，得到允许下陷。给出实际电流增量、等效最快上升时间和上游来不及供电的等效时长。若有电流波形，按缺口积分求电荷，再除以电流增量得到 `unserved_ns`。
- `effective_min_pf` 是计入容差、实际直流偏压、温度和老化后的保守下限，按[村田偏压与温度示例](https://www.murata.com/-/media/webrenewal/tool/library/common-pdf/note/note_dynamic-model_mi101e.ashx?cvid=20250523010520000000&la=en-sg#page=3)所示方法查具体型号。注意典型曲线与保证值的差异。`voltage_limit_v` 为额定及降额后允许的电压，对比含过冲的 `rail_peak_v`。
- 在相关频段给出整组等效 ESR 与包含器件、供电和返回路径的等效电感。按 SI 单位计算 `ΔV ≈ ΔI·ESR + L·ΔI/tr + ΔI·tu/ΣCeff`。剩余压降预算为正时反算最小有效总容量。若前两项已经耗尽预算，结果为 `null`，应优先缩短回路、改善互连或调整边沿。目标阻抗 `ΔV允许/ΔI` 只用来指导后续检查。
- 本例两方案估算约 111.72 mV 和 74.74 mV。第二方案有效总容量 140 nF，高于本模型需要的约 97.09 nF。寄生项不一定同时达到峰值，实际电容间还会产生反谐振。待查电源网络阻抗、稳压环路、过流能力及上板负载阶跃。按[引脚对试布](functional-links.md)核对服务脚和回流，布局改变后重估电感。

## 无源石英晶体的负载与起振

仅适用于两侧各一只对地负载电容的并联谐振 Pierce 电路。先核对芯片支持频率、晶体振动模式、负载、ESR、驱动等级和配置位。检查晶体两有源引脚、外壳接地脚及限流电阻在原理图与封装中一一对应。外部有源时钟、集成负载或片内可调电容需另按型号处理。

[RP2040 图 8 与表 1](https://datasheets.raspberrypi.com/rp2040/hardware-design-with-rp2040.pdf#page=11)使用 12 MHz ABM8-272-T3。其标称负载 10 pF，两侧各 15 pF，原厂按等效杂散 3 pF 估得 10.5 pF。R5 为该器件与 3.3 V IOVDD 配套的串阻，降低供电时须重新检查起振。下例沿用晶体参数，杂散范围、电容容差、允许误差与另一组候选是演示假设。

**注意串阻两侧的网络。** 直连模板需要 MCU 的 XIN、XOUT 与晶体两个有源引脚分别同网。RP2040 归档中 X1.1 与 C2.1 接 XIN，X1.3、C3.1 与 R5.1 同网，R5.2 才接 XOUT。该案例可单独计算负载，连接需分网核对。使用串阻时不要把两侧并成一网去满足模板。

```json
{
  "kind":"crystal_load", "refs":["C2","C3"],
  "target_cl_pf":10, "allowed_error_pf":1, "stray_pf":[2.8,3.2],
  "resonator":{"esr_max_ohm":50, "drive_limit_uw":200},
  "candidates":[
    {"values_pf":[15,15], "tol_pct":[2,2]},
    {"values_pf":[18,18], "tol_pct":[2,2]}
  ]
}
```

1. 按 `CL = C1·C2/(C1+C2) + Cs` 计算上下界。Cs 为折算到晶体两端的**等效**杂散，包含引脚和布线影响。避免再把相同的寄生计入两侧。晶体自身并联电容 C0 单独用于起振计算。对称外接时可先看 `equal_cap_range_before_tolerance_pf`，再考虑容差和可采购的标准值。两方案得到 10.15～10.85 pF、11.62～12.38 pF。前者满足示例误差窗。允许误差需由晶体牵引特性、系统 ppm 预算及测试决定。
2. 可选 `resonator` 按晶体最大 ESR 和允许驱动功率反算电流上限，本例为 2 mA RMS。候选提供该方案有依据的晶体支路 `current_rms_ma` 时按 `P = I²R` 检查晶体功耗，R 只取晶体 ESR。没有电流证据时 `drive_uw` 保留空值。
3. **仅适用 ST 相应模型。** [AN2867 Rev 25 §3.3～3.5](https://www.st.com/resource/en/application_note/cd00221665.pdf#page=13)中，等值负载电容、晶体工作在标称 CL 时，`gmcrit = 4(ESR + Rext)(2πf)²(C0 + CL)²`。在 `resonator` 之外可追加顶层 `stm32`。例如该文 §3.4 的 8 MHz、ESR 80 Ω、CL 10 pF 示例，可用 `{"frequency_hz":8000000,"c0_max_pf":7,"external_max_ohm":0,"gm_min_us":25000}`，得临界跨导约 234 μS，增益裕量约 107。这里后缀 `_us` 表示微西门子。若手册给实际跨导下限，按 `gm/gmcrit > 5` 筛查。若直接给允许临界跨导上限，改用 `gm_crit_max_us`，只要求它大于 gmcrit，不能再除以五。先辨明手册定义。加串联电阻时以阻值上限重算。
4. 标称跨导检查不覆盖负载偏差下的起振。复核电源、温度、工艺和批次变化时的冷启动、启动时间、负阻裕量、驱动功耗与频率误差。两侧短走线、控制杂散并避开快速边沿。测量按原厂探头负载要求执行，防止探头本身改变振荡状态。

计算实现见 [size_caps.py](../scripts/size_caps.py)，公式、边界与样例见[离线测试](../tests/test_size_caps.py)。

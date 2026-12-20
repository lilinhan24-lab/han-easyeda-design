# 从指标到模拟滤波电路

## 官方依据与选型

[TI SLOA049D，第 1、6–8、11 节](https://www.ti.com/lit/an/sloa049d/sloa049d.pdf) 将响应特性和实现电路分开选择。优先通带平坦可比较 Butterworth，重视脉冲保真可比较 Bessel，允许纹波以换取陡峭过渡可比较 Chebyshev。先用实际源阻抗和负载验算简单 RC。需要复极点时，保极性、单位增益可选 Sallen-Key，允许反相且重视高频抑制时比较多重反馈（MFB）。记录淘汰理由，并在相同供电、负载和容差下复算入选方案。

## 开源案例与可复核检查

1. **从频带求阶数**。[SciPy 的模拟带通例题](https://github.com/scipy/scipy/blob/v1.15.2/scipy/signal/_filter_design.py#L3925)给出通带 20–50 rad/s、最大损失 3 dB，阻带边界 14 和 60 rad/s、最小衰减 40 dB。按 Butterworth 公式独立复算，低通原型为 13 阶，带通变换后共 26 个极点。若器件预算不允许，回看纹波和过渡带，比较其他响应。实际需求以 Hz 给出时先乘 2π，再用模拟域设计。仓库许可见 [BSD-3-Clause](https://github.com/scipy/scipy/blob/v1.15.2/LICENSE.txt)。

2. **逐级检查摆幅**。[Qucs-S 的 ngspice 有源滤波模板](https://github.com/ra3xdh/qucs_s/blob/99c80643a284f1b12cdc04fc4188e972851d2ba1/examples/templates_ngspice/AC_TRAN_Active_Filter_analysis.sch)串联两级 AD822，含交流扫频、群延迟与瞬态分析。第一级双 75 kΩ、反馈 10 nF、对地 390 pF。等阻单位增益 Sallen-Key 的理想 Q 为 √(反馈电容/对地电容)/2，故在约 1.075 kHz 处该级幅值为输入的 2.53 倍。按最大输入和直流偏置检查每一级余量，比较交换级序后的峰值。仓库附 [GPLv2](https://github.com/ra3xdh/qucs_s/blob/99c80643a284f1b12cdc04fc4188e972851d2ba1/COPYING)，第三方模型另核条款。

3. **检查模型能回答什么**。[PySpice 的基础运放](https://github.com/PySpice-org/PySpice/blob/fe08718d5a1a9af94576b5aef1fa81910f09b037/examples/operational-amplifier/OperationalAmplifier.py)以受控源、单极点与输出电阻描述小信号响应，未建模供电轨和压摆限制。用它筛查频响后，换目标器件模型，核对端口、偏置与负载，再测大信号阶跃、削顶和建立时间。仓库附 [GPLv3](https://github.com/PySpice-org/PySpice/blob/fe08718d5a1a9af94576b5aef1fa81910f09b037/LICENSE.txt)。

以上为源文件审阅与公式复算，未复制代码，未重跑上游仿真。元件值、扫描范围和许可均限各自案例。

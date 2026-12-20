# 从端口要求推导模拟电路

根据用途确定激励、测量点和通过条件。用户只给目标时由执行者整理规格、找器件、建模和实画。下文的 5 V 传感器是复跑样例，供电、精度、频段和电路选择均随项目改变。

## 推导与取舍

1. 定义输入的物理量、单位、极性、直流偏置、差模和共模范围、源阻抗随频率的变化、过载与断线状态。定义输出接的是电阻、电容、采样电容还是电缆，列出有效区间、误差、响应时间、供电、温度和启动要求。对 ADC 还要核对采样窗口、驱动恢复、参考与抗混叠频带。单凭采样率无法定出阻带衰减。
2. 从两端点求 `G=ΔVo/ΔVi`、`B=Vo1−G·Vi1`。要求保直流时不能直接串隔直电容。G 介于 0 和 1 时先算带源和负载的分压，再决定缓冲。G>1 且 B=0 可以比较同相级与增益并入滤波。若 B≠0，反相下臂参考需 `Vref=B/(1−G)`，查极性、参考阻抗、噪声和上电跟踪。正偏置可比较同相端加权混合后放大。差分桥先核 CM 范围和共模误差预算，比较匹配差分网络和仪放。电流输入先求跨阻，再按传感器、输入和布线电容检查噪声增益与补偿。峰值检波、滞回、积分等非线性或带状态需求另列触发、饱和和恢复测试。
3. 把总误差分配给传感器、参考、比例、失调、偏流、温漂、负载及采样。逐级列出直流点和叠加信号峰值，复算共模范围、输出电流、摆幅、失调放大、带宽、转换速率和容性负载。前置增益可隔离源阻抗，强带外信号也可能先使前级饱和。比较先滤后放、合并、先放后滤，必须用相同输入、负载和指标。查[官方与开源案例](analog-cases.md)理解适用边界。
4. 先按通带最大允许偏差 Ap、频率 fp、阻带最小衰减 As 与频率 fs 筛响应。令 `P=10^(Ap/10)−1`、`S=10^(As/10)−1`，一阶极点要求 `fp/√P ≤ fc ≤ fs/√S`。Butterworth 最低阶为 `ceil(log(S/P)/(2 log(fs/fp)))`，限定在该响应族。窄过渡带、允许纹波或重视阶跃波形时，对照 [ADI AN-649](https://www.analog.com/en/resources/app-notes/an-649.html) 和 [TI SLOA049D](https://www.ti.com/lit/an/sloa049d/sloa049d.pdf) 另选响应、分节和级序。
5. 用 [TI SLOA024B 的低通推导](https://www.ti.com/lit/an/sloa024b/sloa024b.pdf)。按连接命名 Ra、Rb 为顺序串联电阻，Cf 从两阻中点接输出，Cg 从同相端到地，K 为滤波器自身闭环增益。理想归一化传递函数为 `1/(1+d·s+a·s²)`，`a=Ra·Rb·Cf·Cg`，`d=Cg·(Ra+Rb)+(1−K)·Ra·Cf`。源直驱时把源电阻计入 Ra。单独增益级后接跟随器时 K=1。d≤0 时淘汰。否则 `f0=1/(2π√a)`、`Q=√a/d`。检查带内极值和频带端点，f0 与 −3.0103 dB 截止频率可能不同。交换电容可保持 f0 却改变 Q。
6. 把筛选中的器件值、允差和封装绑定到实际物料。选型前查库，绘制后重新读回脚号、网络与参数。把接点、两种反馈、参考与去耦画清楚。复核[原理图三轮](schematic-review.md)后再考虑转板。

## 当前可执行范围

- [推导器](../scripts/analog_design.py)读取[指标](../assets/analog-brief.json)与[可采购值候选](../assets/analog-pool.json)。后者各行是 SI 值、容差百分数、供应商编号。支持正增益、零偏置、单端直流低通，比较 RC 后放大、带增益 Sallen-Key、先同相放大后单位增益 Sallen-Key。改变值池会改变结论。其他输入给出后续推导方向，执行者需另建电路。任一族无解只代表这组候选与筛选条件。
- 各组合先算标称和非正阻尼，再查独立元件容差端点与直接驱动的源阻抗端点。失败计数按首个淘汰原因归类。通带取绝对偏差，阻带按相对低频的最小衰减。阶跃建立用理想二阶包络上界，可能保守。初步直流误差只计比例与输入失调预算。供电余量是设计输入。输出负载、反馈功耗和正弦斜率单列为器件要求。未包含真实增益带宽、偏流温漂和过载行为。
- 合格后默认先比较运放通道、信号阻容数量和不同料号，再比较 Q 与平坦响应的距离、固有频率与可用区间几何中心的距离、直流误差。此排序为样例偏好。用户指定成本、噪声或脉冲保真优先时，改目标并重排，核对真实采购成本。不能用料号少代替价格低。
- [绘图适配](../scripts/analog_build.py)限定已核 5 V、25 °C 条件、TLV9061IDCKR 与样例接口。三种拓扑均按入选结果生成端点、位号与[图面分组](automatic-sheet.md)。偏置、差分、其他型号和图框不匹配时调整器件与接口，拒绝静默替换。选择结果不依赖 EDA 能否画出该电路。

## 复跑

在技能目录中运行。下列变量由执行者按本次环境设置。$sid 取自已确认的活跃会话。输出目录用新名字。需要实画时走[独立工程流程](cli-design.md)，授权范围外不要创建在线项目。

```powershell
python -B scripts/analog_design.py assets/analog-brief.json assets/analog-pool.json --out synthesis.json
python -B scripts/analog_build.py assets/analog-brief.json assets/analog-pool.json --session $sid --out input
python -B scripts/compose_sheet.py --parts input/catalog.json --sheet input/sheet.json --session $sid --out draft
python -B scripts/run_design.py draft/plan.json --library draft/library.json --until inspect
```

以上仅查库、生成候选和预检。确认预览、目标及授权后，在最后一条追加 `--apply --name $newProject --out eda`。核对 `eda/sch.png`、`inspect.json`、`sch-drc.json` 和 `sch-check.json`。在线窗口可能先注册再取得用户信息。新建前只轮询账号就绪状态。写入调用若失联，查当前 UUID、工程树和回执，再确定是否已创建。

## 仿真与回查

专用 [SPICE 复核器](../scripts/analog_verify.py)只接受样例的双级拓扑和源、负载、供电、温度、输入范围。更改工况或拓扑时，另配激励、模型、连接、测量窗口和故障对照。未运行时报告未仿真。

- 核对 [TI TLV9061 数据手册](https://www.ti.com/lit/ds/symlink/tlv9061.pdf) SBOS839N 表 5-1 与 §6.10。DCK 的同相、反相、正电源、负电源、输出依次为 1、3、5、2、4。DBV 不同。5 V、25 °C 的 ±1.6 mV 失调上限依赖表中规定的工作点。10 MHz GBP、6.5 V/μs 及相位裕度为指定条件的典型值，不能代表整机保证。
- 取 [TLV9061 产品页](https://www.ti.com/product/TLV9061)列出的 [SBOMAG1](https://www.ti.com/lit/zip/SBOMAG1)。网页标 Rev. E，本次包内 tlv9062.lib 文件头标 Rev. D。用该系列单通道宏模型做近似。脚本核原文件 SHA-256、物理端点、网络名、值、料号、封装与额定属性。模型由使用者按原厂条款取得，未随技能分发。签名变化时重新核验模型，不能跳过校验。
- [ngspice 47](https://sourceforge.net/projects/ngspice/files/ng-spice-rework/47/) 控制台运行。参照[控制语言](https://ngspice.sourceforge.io/ngspice-control-language-tutorial.html)与[手册第 11 章](https://ngspice.sourceforge.io/docs/ngspice-manual.pdf)核查工作点与 optran。仅对锁定模型启用 ps 兼容并为两个内部 clamp 节点提供初猜。禁用短时暂态替代 DC，改变初猜复跑。查看退出码、警告、数据列、行数、激励轨迹、初态、时间步长与扫频范围。出现奇异矩阵、回退或不收敛先诊断，不能把缺数据补零。
- 以下 $exe 和 $model 分别指向 ngspice 控制台和原始 LIB。仿真用实际网表比对预先独立列出的每个端点和 9 个无源值后构建等效测试电路。不同项目不得直接复用此台架。

```powershell
python -B scripts/analog_verify.py --brief assets/analog-brief.json --pool assets/analog-pool.json --netlist eda/sch-netlist.json --exe $exe --model $model --corners --out simulation
```

`inputs.json` 记录输入哈希、工况和逐组元件值。保留各组 CIR、日志和空白分隔的 CSV。用 `metrics.json` 定位最不利样本，打开 `waveforms.html` 对照标称、容差和故障曲线。相对 1 Hz 计算通、阻带，频点间按对数频率插值。上升与下降按各自最后一次越界后持续回到 1% 范围计时。标称、改初猜、零源阻抗和 64 个阻容端点组是正常工况。故障组仅交换 C1/C2，要求检出通带超限。未给 `--corners` 时只跑前三组和故障组。

发现超限时按发生位置回查源和负载、阶数、极点 Q、反馈符号、元件容差、器件模型与映射。只修有证据的原因，再对同一指标重跑基线与故障对照。有限端点、典型宏模型、频率和时间采样均不能证明连续最坏情况、量产良率、全温性能或闭环稳定裕量。

# 从功能块到单页原理图

[生成器](../scripts/compose_sheet.py)把[架构求解](architecture.md)、[器件计算](circuit-design.md)、真实符号几何和单页排版接起来。执行者根据原厂资料准备输入，用户无需手填脚本参数。生成阶段只读库并输出本地文件。需要到客户端实画时再按[CLI 执行流程](cli-design.md)进入已授权的目标。

## 选输入

- 新设计用 `--architecture` 指向本次的功能要求与候选。每个功能块给出引脚的用途和网络归属。优先保留主信号链的实际连线，按功能拆开并联、参考和调试支路。分别核对芯片和板外设备的电平、负载以及共用引脚。输出 `connectivity_only` 的网络在架构层只核了连接。
- `--parts` 读取 `{"parts":[...]}`。每行含 `ref,code,mpn,footprint`，需要时带 `device,subPart`。先查[真实器件](library-selection.md)。允许从同一批已审定物料的旧计划取身份。架构模式忽略旧坐标、走线和原有功能假设。没有 `--architecture` 时沿用输入计划的 `rules` 和 `sizing`，在图面配置中给出覆盖全部位号的 `groups`，旧注释需按新图重排。
- 保留旧版接口或只变更部分器件时，用 `--preserve` 指定独立核实的旧计划。依次用 `--allow-remove R2 --allow-remove D1` 明列本次可删除的位号。检查保留位号的每个引脚及 NC 归属。网络别名或允许换脚需先核对映射。该选项不证明封装、物理位置或机械兼容性。
- 在[图面配置](../assets/stm32-sheet.json)中给本版 `scope`、已核实的可用区域 `view=[minX,maxX,minY,maxY]`，按实际网格给 `step`，可选 `gap,title,subtitle`。采用专业版原理图坐标，Y 向上，当前仅支持零原点正整数步长。预留标题栏和边框。把固定接插件说明写成独立引脚验收条件，文字本身不会参与电气检查。

## 组织与排版

优先按信号流或读图顺序提供功能块。架构的 `layout` 可省略。程序按实际拓扑识别单个符号、具有单一已声明返回网的并联支路和无分叉串联路径。无法确认时显式给出局部 `layout`，或在页配置中给全局 `groups`。不要按位号前缀猜极性、参考地和支路功能。即使同接一个电源，数字、模拟去耦也可按服务对象分组。

| `kind` | 约束与用途 |
|---|---|
| `io` | 单个符号，按真实引脚朝向正交引出。同侧相邻同网脚可局部合并。必要时为接口指定镜像或 90° 整数倍旋转。 |
| `bank` | 单个上下拉或共两条网络的并联器件。给 `top` 顶端网名，按真实脚号计算方向。 |
| `chain` | 给 `top` 和按路径先后排列的 `refs`，串联中点直接连线。 |
| `filter` | 给 `left` 输入网，以及串联件、并联件两个位号。输出主干与支线共享显式接点。见 [RC 示例](../assets/rc-sheet.json)。 |
| `noninv` | 依次给运放、输出到反相端的反馈电阻、反相端到地的电阻。 |
| `sallen_key` | 依次给跟随器、输入端串联的两只电阻、中点到输出的反馈电容、同相端到地的电容。 |
| `gain_sk` | 在上行顺序末尾加反馈及对地电阻。三角形符号，反相输入有独立反馈节点，电容回输出端。 |

三个[模拟单元](../scripts/analog_cells.py)均需 `op_pins` 给出 plus、minus、out、vcc、gnd 对应的实物脚号字符串。先读具体封装的引脚表，核对库脚名与方向。图面需要同时看见信号去向、反馈环和参考点。检查实际渲染的型号、位号、支路和网名。器件重叠检查可能漏掉型号压线。对已核符号可按原理图坐标给器件 `name_offset=[dx,dy]`，只移动可见的 Name 属性，复读坐标与表达式，并重新核对网表。见[实跑流程](analog-design.md)。

各块可指定 `order` 和短 `title`。按[真实引脚排块](../scripts/sheet_cells.py)，再[比较换行位置](../scripts/sheet_layout.py)。在能放入指定区域的切分中优先行宽均衡、关联块少跨行的方案。图面分值仅比较可读性。`direct` 可列出需跨相邻两块直连的网络，要求两端有可辨认的相向水平引出线。优先对齐引脚，必要时在块间转折。其他跨块网络保留同名标注，分支不重复命名。复杂模拟反馈、跨页层次、大规模总线或异形符号另做定向设计。

## 可复现实例

从技能根目录运行。指定已核实的活动会话 `$sid` 和一个新的本地目录 `$out`。同一组器件可用 `--records` 指向先前精查回执代替 `--session`，仅复用其中的原始库数据，重新投影到本版。旧回执无法确认当前库存和库版本。作为真实项目使用时重新查库。

```powershell
python -B scripts/compose_sheet.py --parts assets/stm32-intent.json --sheet assets/stm32-sheet.json --architecture assets/architecture-demo.json --preserve assets/stm32-intent.json --circuits assets/stm32-circuits.json --session $sid --out $out
python -B scripts/run_design.py "$out/plan.json" --library "$out/library.json" --until inspect
```

RC 示例的电气目标已在现有计划中，用图面配置重排并直接连接 VIN、VOUT。输出另选一个新目录。

```powershell
python -B scripts/compose_sheet.py --parts assets/rc-demo.json --sheet assets/rc-sheet.json --circuits assets/rc-circuits.json --session $sid --out "$out-rc"
```

1. 先看 `architecture.json`（有候选架构时）、`layout.json` 和 `preview.html`。核对入围与淘汰原因、各电源余量、只查连接的网络、选型待核项和漏标提示。无可行架构时退出 1，输入、几何或库不符时退出 2。目录、受保护引脚或功能冲突时会继续比较其他组合。若选中后才发现实物或排版问题，按证据更新备选与边界再算。
2. `plan.json` 不含推测的 PCB 约束，已附加的计算不重复传 `--circuits`。确认授权和预检后，在第二条命令后附加 `--apply --name <新工程名> --out <新回执目录>` 或用 `--target` 指定已核实的空板。不要在同一目标连用两种方法。
3. 在编辑器检查真实渲染图、局部支线、网标与位号位置、引脚方向、DRC 和导出网表。按[图面复查](sheet-review.md)比对同版工程包。执行器不会自动移动已有工程的图元。只重排现有工程时，先比较差异，再用 UUID 做定向修改。
4. 若目标还包括 PCB，先从三个审核环节关闭影响布局的问题，再加入独立设计的板框、层叠、接口和约束。对已生成的工程按实际文档执行定向转板。要在空白工程继续全流程，先合并 PCB 意图并重新精查，沿用[PCB 自动布局](automatic-pcb.md)。

## 依据

- [嘉立创导线 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivewire.html)与[网络标签](https://prodocs.lceda.cn/cn/schematic/place-net-label/)用于核对同组连接、支线与网络标注。编辑器可合并共线段，验收比较实际连线覆盖和网络归属。
- [Eclipse ELK Layered](https://eclipse.dev/elk/reference/algorithms/org-eclipse-elk-layered.html)和 [netlistsvg](https://github.com/nturley/netlistsvg)示范端口约束和有向排布。[SKiDL](https://github.com/devbisme/skidl)提供电路描述、连接表和图面分离的案例。这里采用独立实现，未移植开源项目代码或调用其布图引擎。

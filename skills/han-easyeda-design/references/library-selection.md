# 从计算值选实物并预检原理图

用在有明确器件约束的选型、新板或改版评估。执行者从[电路计算](circuit-design.md)得到候选及限制，先核对手册，再用嘉立创专业版系统库取得采购编号、厂商型号、符号和封装。讨论方案或只读旧回执时无需启动编辑器。查库只发关键词和必要的单件标识，使用已确认的会话，保留当前联网模式。

## 1　先找候选

在技能根目录用 PowerShell 执行，`$out` 为本次已选的输出目录，文件名需未占用。用 `lceda-pro.exe session list | Out-String` 核对窗口，把目标的活动 `sessionId` 赋给 `$sid`。命令不在 PATH 时给查询脚本加 `--cli` 和实际程序路径。

```powershell
python -B scripts/query_library.py --session $sid --find assets/rc-library.json --circuits assets/rc-circuits.json --out "$out/rc-find.json"
```

- [检索输入](../assets/rc-library.json)每个位号给唯一 `ref`、搜索词 `wd` 和准确库封装名 `footprint`，至少约束 `code`、`mpn` 或 `value` 之一。可用 `properties` 指定库原文字段，例如基础库分类、介质。电阻与电容用带单位的明确数值。选值与导出网表的字面值要分开核对。
- 有 `--circuits` 时为[初稿](../scripts/draft_circuit.py)覆盖的每个位号准备检索行。程序带入选中的标称值与已限定的采购编号，合并模型给出的电阻公差、功率预算、RC 电容耐压下限、晶振负载电容公差、去耦电容电压限制等。与显式 `max_tol_pct`、`min_power_mw`、`min_voltage_v` 取较严者。约束字段缺失、单位不识别或相互矛盾的结果剔除。库内额定功率和耐压只能初筛，温升降额、脉冲载荷、偏压曲线、ESR、ESL 和器件工作区另查原厂资料。
- 检查 `results[ref]` 下的 `total`、`examined`、`matches`、`rejected_by`。前两项分别为服务报告总量和本页实查量，一项可有多个淘汰原因。按需调整关键词或用 `--limit`、`--offset` 继续翻页，核对实际返回数和重复项。漏组或本页无合格项列入 `missing`，不能推断全库无货。全离线模式、接口不可用或有歧义时保留未决项，按[定向操作](eda-execution.md)另核。
- 在匹配结果中比较性能裕量、可替代性和[实际批量费用](lot-cost.md)。把选中项的 `part` 字段合并到本版计划对应位号，保留坐标、方向及电气规则。不能按搜索名次下单。计划已绑定正确编号、型号和封装且能唯一识别时，允许缺少 `device`。多个匹配时显式指定。若换了电气组合，更新计算输入并重跑检索。

## 2　读回选中器件并试排

```powershell
python -B scripts/query_library.py --session $sid --plan assets/rc-demo.json --selection "$out/rc-find.json" --angles C1 --out "$out/rc-library.json"
python -B scripts/preview_sheet.py assets/rc-demo.json "$out/rc-library.json" --out "$out/rc-preview.html"
python -B scripts/run_design.py assets/rc-demo.json --circuits assets/rc-circuits.json --library "$out/rc-library.json"
```

1. [精查](../scripts/query_library.py)输入为单页计划，含器件、位置、方向、导线、必连及禁接规则。`--selection` 可选，指定时检索回执中的每个位号须唯一匹配计划选择的器件、符号和封装，并用重新读到的属性复核过滤条件。未搜索的其他位号仍精查身份和几何。直接指定成熟设计料号时可省略该选项。
2. [几何核验](../scripts/library_match.py)要求符号引脚与封装焊盘编号一一对应，全部编号引脚有已知归属。多单元、同号多焊盘、无号定位孔及特殊映射改用定向方法。按原理图坐标先局部左右镜像，再逆时针旋转整倍 90°，最后加锚点。保留原始精度。引脚号集相等仍需查原厂引脚功能、极性、裸露焊盘和封装方向。
3. `--angles` 可重复，比较给定位号的四种朝向。每次只动一个器件的方向，保持锚点与折点，比较不合法线段、异网接点、遮挡及总线长。先满足连接与可读性，再比较线长。试算不更改计划。修改计划后重查。
4. [离线图](../scripts/preview_sheet.py)可点选网络、缩放和查看端点。能核对笔画与引脚坐标时绘制简单库图元，不支持时画本体虚框。文字为辅助标注。按[图面复查](sheet-review.md)检查视口、交叉、折返和穿越符号。精查退出 1 时存在缺项或几何风险，可读报告定位，不能直接写线。退出 2 时检查输入或接口错误。

## 3　交给绘图与布局

最后一条命令仅复算，不写工程。`--library` 只接收本版 **精查** 回执。检查计划摘要、器件选择、引脚投影与图面，若同时提供已绑定的计算输入还要核对其摘要。斜线、零长、未解析端点、异网重叠、异网接点或压到异网脚和 NC 脚均阻止执行。普通中段十字交叉仅提示核对。

确认写入范围后按[新板执行流程](cli-design.md)操作。放置前再次核对器件与符号封装标识，放置后拿实际引脚与预测逐一对照，差异未查明前不写线。转板前复核原生渲染、网表和 DRC。可用同一回执给[自动布局](automatic-pcb.md)提供或核对封装几何。实际布线必须以 PCB 的焊盘回读为准。

STM32 样例可用以下命令串联选型、原理图、布局目标和试布。第二条命令离线执行，首条使用真实库。

```powershell
python -B scripts/query_library.py --session $sid --plan assets/stm32-intent.json --out "$out/stm32-library.json"
python -B scripts/run_design.py assets/stm32-intent.json --circuits assets/stm32-circuits.json --library "$out/stm32-library.json" --auto-config assets/stm32-config.json --goals assets/stm32-goals.json
```

接口行为与适用版本见[官方资料索引](sources.md)及本机 `doc api`。测试范围见[验收记录](acceptance-cases.md)。

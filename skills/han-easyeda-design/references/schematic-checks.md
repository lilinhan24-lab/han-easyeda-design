# 原理图网表离线检查

在[原理图第一轮审核](schematic-review.md)中，按目标器件资料和确认的接线计划定义规则，再读取实际网表。第二轮或第三轮换料、改引脚后，重新执行受影响的检查。规则应独立于待审网表，不能从该网表自动生成期望值再证明自身正确。

## 检查范围

[通用脚本](../scripts/check_schematic.py)只读网表、规则和可选的 CLI 引脚回执，使用 Python 3 标准库。已核对嘉立创专业版 4.1.126.e878aa07 导出的 JSON 网表样本，网表版本为 `2.0.0`。适配的是下列结构，使用其他版本先检查真实数据。

- `components` 为对象，器件按 `props.Designator` 定位。位号唯一。每个器件有 `pinInfoMap`，无引脚的说明对象允许为空对象。
- `pinInfoMap` 按引脚号索引，每项读取字符串 `net`。如含 `number`，应和索引一致。位号和引脚号不能含英文句点。重复位号、多单元分拆或其他数据结构需先按实际工程核实映射。
- 导出范围须覆盖全部相关页及器件属性。确认文档和修订，按[保存及复读流程](eda-execution.md)核对本次实际改动已进入导出物。官方[导出网表](https://prodocs.lceda.cn/cn/schematic/export-netlist/)和[命令行指南](https://prodocs.lceda.cn/cn/api/guide/cli.html)说明导出范围、属性和连接断言思路。上述字段来自所检样本。

## 网表一致之后

- 按电源路径填写[供电检查](rail-checks.md)，逐个核对同网负载及参考端。低端开关、串联压降、模块自带电源和多源切换按工作状态另算。单改一档稳压值后要重查所有负载、电平和热损耗。已有板要求保留原图时记录风险，不擅改原理图。
- 分开查模拟/数字供电、参考引脚、复位、启动绑带、未用通道和接口上拉。对网表标 NC 的功能脚查实际料号的连接要求。对极性器件沿电流方向核对符号脚名、脚号、串联件、封装焊盘与实物标记。用必连、禁连和允许空脚规则固化已核实的连接。两个版本一致只能说明这些连接没有变。

## 项目规则

完整例子见 [RP2040 专用规则](../tests/rp2040-checks.json)。下例只用于说明格式。

```json
{
  "scope": "示例接口 Rev A，串联电阻两侧与保留脚",
  "source": "示例接线计划 IF-01、U1 对应型号手册引脚表、批准物料表 A",
  "no_connect": ["U1.8"],
  "groups": {
    "connector": {"required": ["J1.1", "R1.1"], "allow": ["TP1.1"]},
    "receiver": {"required": ["R1.2", "U1.7"]}
  },
  "parts": {
    "R1": {"Value": ["100", "100R"], "resistance": "100", "manufacturer_pn": "EXAMPLE-100R"}
  }
}
```

- `scope` 和 `source` 写明目标版本、适用范围和依据。每个功能节点单列一组，至少两个 `required` 端点必须有非空网名且同网。不同组禁止合网。跨串联元件分别列组，检查两侧的必连和禁连关系。
- 默认只许该组的必连端点。`allow` 数组中的可选端点可以缺席或悬空。一旦接网，必须接在该组必连端点所在的实际网络上。比如信号组允许 `TP1.1`，它接到开放地组或未列网络都会报 `optional_net_mismatch`，列出端点和实接网名。要求测试点一定接入时列入 `required`。
- 明确写 `"allow": "*"` 才放开该组的额外分支。开放组仍禁止合并不同组的必连端点，也不能覆盖别组对可选端点的限制。共用电源开放时记录未检查的分支。
- `parts` 可省略。列出的每个属性都要匹配，区分大小写。字符串数组只表示同一字段批准的等价写法，不自动换算单位。若多种型号需配套不同参数，按装配版本分别制订规则，以免交叉组合误放行。
- 非空网络整体改名保留了端点分组时，本检查允许通过。按设计另核网络名称、规则绑定和 PCB 同步。

## 明确要求悬空的引脚

`no_connect` 可省略。只列器件手册、接口定义或当前变体明确要求不外接的引脚，注明依据。仅查悬空脚时可以省略 `groups`。同一端点不得重复列入 `required`、显式 `allow` 或 `no_connect`。开放组的 `"allow": "*"` 也不能豁免禁接脚。

| 所列引脚的实际网表记录 | 判断与下一步 |
|---|---|
| 引脚存在，`net` 为 `""` | 通过本项网表检查。源图是否放置正确的未连接标志、PCB 有无残留铜线需另核 |
| 引脚或位号缺失 | `missing_pin`，核实导出范围、符号、封装与引脚编号 |
| 同网还有其他端点 | `connected_to` 给出其他端点，对照网名和原图定位误接 |
| 非空网名，仅此一个端点 | `single_pin_net_review`，暂不通过自动检查。核实是否为导出器生成的单端网、悬空线段或未连接标志的表示，不能据此判短路 |

未列出的空引脚和单端网不会自动认作 NC。不要依据网名中含 `NC`、`unconnected` 等字样豁免连接。字段缺失或 `null` 属于无效输入，无从确定该脚是否悬空。

## 运行和判读

下列 PowerShell 命令在技能根目录运行。将相对路径换成[外部归档根目录](../tests/rp2040-pcb.md)，也可使用已有的 `HAN_EASYEDA_FIXTURE` 环境变量。用于其他板子时替换为经核实的网表和对应项目规则。原始样本说明见[案例记录](acceptance-cases.md)。

```powershell
$base = if ($env:HAN_EASYEDA_FIXTURE) { $env:HAN_EASYEDA_FIXTURE } else { '../rp2040-official-20261210' }
$evidence = Join-Path $base 'evidence'
python -B scripts/check_schematic.py --netlist "$evidence/repair-final-sch-netlist.json" --rules tests/rp2040-checks.json
python -B tests/test_schematic.py --evidence $evidence
```

检查器向标准输出写 JSON。退出码 `0` 表示所列项通过，`1` 表示有不符、必需数据缺失或单端网待核，`2` 表示输入不可读、结构无效或调用错误。`checked` 按连接组、单个禁接脚和属性逐项计数。结合 `checks` 中的 `observed` 与 `errors` 定位。多个检查失败可能来自同一处误接。保存网表和规则的 SHA-256，结合工程修订记录。

同时查看 `coverage`，区分检查项数、端点覆盖与通过情况。

- `listed` 是这份网表列出的端点数。`required` 和 `no_connect` 是规则预期的必连和禁接端点数。`asserted_present` 为实际出现且有直接要求的端点数，包含接错的引脚。缺失的预期端点另列于 `missing_asserted`。
- `unasserted_count` 和 `unasserted` 给出未直接约束的端点数和各自网名。其中 `optional_present` 是规则中显式允许但不要求接入的端点，`unasserted_singletons` 是单端命名网的端点。器件属性验证与允许额外分支都不计作引脚直接覆盖。
- 局部审图可以保留未覆盖项。仅有规则和网表时，`unasserted_count=0` 也可能是两者漏掉了同一个引脚。整图复核应另查画布引脚清单。

[测试脚本](../tests/test_schematic.py)不带 `--evidence` 时只运行通用合成数据测试，并标出归档测试跳过。指定目录时还会读取真实归档文件，在内存副本中注入故障。脚本不会修改输入或调用 EDA。

## 整图引脚清点

使用同一修订的 CLI 回执，单页可用新板的 `inspect.json` 或 `sheetProgress` 结果，多页用 [inspectSheetSet](cli-preflight.md) 的全板结果。也可传单页的 `pins` 原始映射，如 `{"U1.1":[100,200]}`。直接传映射时缺少工程和图页信息，另核来源。不要从网表复制端点生成回执。

```powershell
python -B scripts/check_schematic.py --netlist sch-netlist.json --rules rules.json --pin-readback inspect.json
```

此模式多计一项 `pin_inventory`，记录回执的端点数和文件摘要 `pin_readback_sha256`，以下差异返回 1。

- `missing_in_netlist` 为画布有、导出网表缺少的端点。有图页信息时，`missing_in_netlist_pages` 给出端点对应的图页 UUID。反向缺失见 `missing_in_readback`。
- `unclassified` 为画布和网表都出现，但规则未列为必连、禁接或明确可选的端点。开放组的 `"*"` 不能说明分支意图。局部审图保留原命令，按实际范围报告。

例如在 STM32F030 归档副本里同时删除 BOOT0 规则和网表中的 `R1.1`，仅核二者仍通过。加入现场保存的 63 个端点后，检查会指出 `R1.1` 缺失。若符号本身漏脚、三方都漏掉某页或回执过期，仍需按器件手册、工程树和保存版本另核。此处只比较编号及分组，几何位置见下节。

## 图页网格和引脚复读

[网格脚本](../scripts/check_sch_grid.py)默认查组件锚点及按 WIRE 归组的 LINE 端点。要排查锚点在格、引脚离格的情况，可传同批 [CLI 读回](cli-preflight.md) 的 `sheetProgress` 单页结果或 `inspectSheetSet` 多页结果。传函数返回的对象本身，保留 `page`、`placements`、`pins`。示例步距、原点按实际图页修改。

```powershell
python -B scripts/check_sch_grid.py board.epro2 --step 5 --origin 0 0 --pin-readback sheets.json --drc sch-drc.json
```

- 同批图页须有相同网格，页 UUID 集合一致。脚本核对已报器件的图元 ID 和锚点，按存储坐标传原点。CLI 引脚坐标 `[x,y]` 转为文件坐标 `[x,-y]`。页面、锚点对不上时重新读取同一修订。另核姿态、读回时点及引脚清单完整性。
- `count` 与 `issues` 仅统计离格组件和导线，按图页及图元 ID 对照 DRC。`pins_checked` 和 `pin_issues` 单列读回引脚。即使 `count` 为 0，引脚离格也返回 1。查 `unchecked` 了解缺口，网标、端口、节点和 NC 标志仍需原生检查。网格结果不证明电气连通。
- `ignored_tombstones` 统计带整数 `ticket`、以 `|||` 结尾的独立空记录。相同图页、类型和 ID 的多条记录不能推断先后，按无效输入处理。删除记录不能作为有效线段或导线归属凭据。

## RP2040 回归边界

2026-12-12 使用 Python 3.12.4 离线复核。依据 [Hardware design with RP2040](https://datasheets.raspberrypi.com/rp2040/hardware-design-with-rp2040.pdf) 第 2 章、图 11 及[官方 Minimal-KiCAD](https://pip.raspberrypi.com/categories/814-rp2040) R3/S1。旧规则的 51 项包含 18 个连接组与 33 个属性，只直接约束 135 个端点，另有 67 个未覆盖。

本版按原生 PCB 的编号焊盘网络补入 GPIO0–29、RUN、SWD 和 SWCLK 共 33 组。原生原理图 `J1.4` 的 ID 脚在 `(36.83, 52.07)` 有 `no_connect` 标志，原生 PCB 以 `unconnected-(J1-ID-Pad4)` 表示，嘉立创导出网表中为空串。因此该脚在此版本单列禁接。新规则共 51 个连接组、1 个禁接脚和 12 个器件的 33 个属性，合计 85 项。网表列出的 202 个编号逻辑端点都有直接要求，其中 201 个必连、1 个禁接。

| 样本 | 观察结果 |
|---|---|
| 初次导出、故障回滚、最终修复的原理图网表 | 各 85 项通过，未覆盖和缺失的预期端点均为 0 |
| 在内存副本互换 J3.4 和 J3.6 的网名 | 旧 51 项全部通过，新规则分别定位 GPIO0 和 GPIO1 的分离、额外端点 |
| 在内存副本将 J1.4 接入 GPIO0 | 禁接检查列出 J3.4 和 U3.2，GPIO0 组同时报告多出 J1.4，对应同一故障 |
| 历史 R3 故障导出 | 发现 `Value`、`resistance` 均为 270，定位同一器件 |
| 内存独立故障 | 检出连接器侧或芯片侧 USB 两线合网、Flash 片选与启动分支分离、C2 两端接地、R3 显示值或电阻属性或料号单独异常 |
| 等价变化 | 同一组网名整体改变、R3 显示改为规则允许的 `27R`，检查通过 |
| 首次过期导出 | 与初始网表字节相同，检查器无法从此文件判断画布已改动 |

以上只验证列出的离线逻辑。GPIO 连接分组不涵盖固件复用、电气负载和动态行为。BOM 其余字段、装配状态、实铜连通和阻抗另核，R2 的焊盘和引脚参与连接检查，是否装配看 DNP 与装配文件。历史 DRC 记录另列，本次未重新运行 EDA、仿真或实物测试。

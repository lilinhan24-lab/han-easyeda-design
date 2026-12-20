# 器件角色覆盖检查

按[器件作用流程](component-roles.md)和[工程记录模板](../assets/design-record-template.md)建立清单。对已有工程先拿同一修订、同一装配变体的完整原理图和 PCB 网表。检查时取两份网表位号的并集，保留单侧对象、安装孔、选装件和说明对象。未形成 PCB 的设计先列原理图清单，待 PCB 有实际数据再执行双表检查。

## 如何登记

项目内使用 UTF-8 JSON，顶层 `scope` 写项目、修订及覆盖范围，`entries` 为非空记录数组。参考[RP2040 R3/S1 的角色表](../tests/rp2040-roles.json)。同一位号承担多个用途时在同条记录写全。只有作用、约束和验证方法相同的对象才合并，仍须逐个核查物理路径。

| 字段 | 填写要求 |
|---|---|
| `refs` | 非空数组，列实际位号，不能用范围或通配符 |
| `location` | `sch` 仅在原理图，`pcb` 仅在 PCB，`both` 两侧都有。是否装配单独查 |
| `role`、`targets` | 电路中的作用、工况，具体服务脚、回路或机械对象 |
| `basis` | 设计依据及版本、图号或实物记录，标出推断 |
| `layout`、`verify` | 位置、走线和返回路径的关注点，以及核查或测量方法 |
| `status`、`reason` | 已登记写 `recorded`。作用或依据不清写 `pending`，同时给出非空 `reason`，在 `verify` 中说明怎样核实 |

## 运行和判定

从技能根目录运行下面的 PowerShell 命令。将相对路径换成[外部归档根目录](../tests/rp2040-pcb.md)，也可使用已有的 `HAN_EASYEDA_FIXTURE` 环境变量。其他项目替换三个文件。只用 Python 3 标准库。[检查器](../scripts/check_roles.py)复用[网表读取函数](../scripts/check_schematic.py)，不会打开编辑器或修改文件。

```powershell
$base = if ($env:HAN_EASYEDA_FIXTURE) { $env:HAN_EASYEDA_FIXTURE } else { '../rp2040-official-20261210' }
$evidence = Join-Path $base 'evidence'
python -B scripts/check_roles.py --sch "$evidence/repair-final-sch-netlist.json" --pcb "$evidence/repair-final-pcb-netlist.json" --roles tests/rp2040-roles.json
$LASTEXITCODE
python -B tests/test_roles.py --evidence $evidence
```

输入适配嘉立创专业版 4.1.126.e878aa07 的 JSON 网表样本，按 `components` 对象中每个器件的 `props.Designator` 读取。若导出含 `projectId`，两侧应一致。相同项目号无法证明同一修订或数据已刷新，仍按[导出复读流程](eda-execution.md)核实。多单元器件若被拆成重复位号，先核对单元及映射。报告中记录三份输入的 SHA-256。

| 退出码和状态 | 解释 |
|---|---|
| 0 / `recorded` | 位号和记录对应，规定字段存在，无显式待查 |
| 1 / `pending` | 仍有待查项，或原理图 `Convert to PCB` 的 yes/no 与 PCB 实际存在情况不同 |
| 1 / `fail` | 出现漏记、多记、重复或两侧归属不符，报告保留行号及待查项 |
| 2 / `invalid` | 网表为空、位号重复或缺失、项目号冲突、角色字段缺失或文件不可读。命令参数错误同样返回 2 |

先看 `missing`、`extra`、`duplicate_rows` 和 `location_mismatch`，再查 `pending` 与 `transfer_differences`。记录行号从 1 开始。字段语义、引脚与电气有效性另按[端点检查](schematic-checks.md)及工程证据审核。工具默认只查两个网表，`bom_checked` 固定为 false。按变体另核实实际 BOM、CPL、DNP 和装配，不能从说明对象或安装孔的网表属性推定采购数量。

## 网表过滤了禁止转板的对象时

若手中有同批工程包，使用 `--project` 补充原理图证据。仍需核对导出时间、工程修订和图页范围。未传工程包时直接比对两份网表，角色表中额外出现的位号保留在 `extra`。以下命令针对嘉立创专业版 4.1.128 的新样本。

```powershell
$base = if ($env:HAN_EASYEDA_FIXTURE) { $env:HAN_EASYEDA_FIXTURE } else { '../rp2040-official-20261210' }
$batch = Join-Path $base 'recheck-20261212'
python -B scripts/check_roles.py --sch "$batch/final-sch-netlist.json" --pcb "$batch/final-pcb-netlist.json" --roles tests/rp2040-roles.json --project "$batch/final-board.epro2"
$LASTEXITCODE
python -B tests/test_roles.py --evidence "$base/evidence" --recheck $batch
```

- 本适配器读取一个 `.epru` 内的一块板、一份原理图、一至多个同属图页和一份 PCB。按图页 UUID、父图元 ID 关联属性，核实页、原理图和板卡父子关系。`project.page_counts` 给出各页器件数，允许跨页复用局部图元 ID。已识别的无位号图框按关联符号类型 20 和空身份排除。多板、跨页多单元共用位号或冲突属性需要另做映射。
- 可用 [`--inventory-only`](cli-preflight.md) 代替 `--roles` 单独核对清单，须有工程包。退出 0 仅代表清单检查完成。应转未转、未知缺件、禁止转板却上板、仅 PCB 有件需复核。该模式不核引脚、NC 标记和器件用途，不得声称已完成角色登记。
- 工程包没有直接保存网表中的 `projectId`。对 `*-board.epro2` 自动寻找同目录 `*-boards.json`，也可用 `--boards` 指定同批板卡清单。核对工程号和板、原理图、图页、PCB 的 UUID。清单缺失时 `board_list_checked` 为 false，须另证实同批来源。版本或来源不清的文件不能混用。
- 有工程包时，程序核对两侧导出位号的 Unique ID、Device、原理图 Value 和 PCB Footprint。工程原理图与原理图网表只要任一侧提供 `Manufacturer Part`，双方型号就须有效且一致。即使双方 Value 都是 `10k`，单边型号缺失也返回 `invalid` 并列出位号。两侧均缺型号时须有一致的非空 Value。两侧均缺 Value 时须有一致的非空型号。单边缺 Value 仍需查明原因。
- 只补入原理图图页中明确写有 `Convert to PCB=no` 且 PCB 没有的位号，记录在 `project.source_only`。补入后仍逐项查角色表。其他缺件、缺少转板证据或器件身份冲突会报错。此样本的 40 个电源符号按 `#PWR` 前缀和关联 SYMBOL 的 META 类型 18 同时识别，单列在 `project.power_symbols`。该分类只对本次格式核实。
- 新样本两份网表各导出 34 个位号。仅靠网表时 PCB1、SBREV1、VARIANT1 在 `extra`。读取工程包后，`project.sch_exported`、`project.pcb_exported`、`project.sch_added` 分别为 34、34、3。补入三者后 `counts.sch` 与 `counts.union` 均为 37，角色检查仍因四个电容待查返回 1。旧网表与新包配对时检测到清单中的工程号不匹配，返回 2。带两个样本目录执行回归共 11 个测试通过。

## 2026-12-12 离线复核

采用[原案例](acceptance-cases.md)首次导入及修复后各一对网表。25 条记录覆盖 37 个原理图位号和 34 个 PCB 位号，包含四个机械孔，无漏项、重复或多余记录。仅原理图有 PCB1、SBREV1、VARIANT1。首对网表中三个说明对象的转板标志均为 yes，修复后为 no。两次结果均为 `pending`，仍有四个位号需要进一步核实。[回归测试](../tests/test_roles.py)含这两组预期结果和合成反例。省略 `--evidence` 时跳过归档样本。

- C11、C15、C16 属于 3.3 V 去耦组，现有证据无法确认各自服务的引脚。C17 的 3.3 V 储能用途可由电路推断，专属负载未明确。它们的待查原因随记录保留。
- 对 C6、C7、C12、C13、C14，按原生 PCB 上的走线段和焊盘追踪局部支路。对于 C9，原厂明确说明两脚共用。C10 的同网最近焊盘为 U3.43，中心距约 2.96 mm，但图纸明确要求靠近 U3.44，中心距约 3.17 mm。该例说明最近距离不足以判断用途。走线和距离均不保证实际回路阻抗达标。
- 记录中的 H 指 [Hardware design with RP2040，Release 2](https://datasheets.raspberrypi.com/rp2040/hardware-design-with-rp2040.pdf) 第 2 章。S、P 分别指[官方 Minimal-KiCAD](https://pip.raspberrypi.com/categories/814-rp2040) R3/S1 的原理图和 PCB 源文件。N 指 [onsemi NCP1117/D Rev. 31](https://www.onsemi.com/pdf/datasheet/ncp1117-d.pdf) 的输出容量及 ESR 条件。记录中的验证方法供后续工程检查使用，本次未运行 EDA、仿真或实测。

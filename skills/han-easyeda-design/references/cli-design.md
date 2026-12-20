# 用专业版内置 CLI 从空白页画到 PCB

用户要求实际绘制时，由执行者完成需求分析、设计决策、绘制计划、客户端操作及验收。简单板复用计划和回执，不另造长表。只审图或只讨论时不执行写入。

## 1　确定执行路径

- 新板可先按[电路初稿](circuit-design.md)生成选值和局部必连表。在首次执行指令上附加 `--circuits 文件.json`，可与 `--auto-config`、`--goals` 同用。选型或网络不一致时会在创建工程前停止。若用户指定了其他符合条件的选值，按计划中 `sizing` 复算即可。后续沿用保存的计划，核对 `sizing-check.json` 与本次原理图回执。
- 当前[执行器](../scripts/run_design.py)适用于 Windows 专业版、独立 CLI 窗口、新建单页板、带可核采购编号和封装的库件、顶面放置、直线段与通孔、正片实心铜区。两层和四层均有实机案例。Python 3.10+，Shapely 2.x。Node.js 仅用于维护测试。
- 用 `Get-Command lceda-pro.exe` 或 `Get-Command easyeda-pro.exe` 查程序。未进 PATH 时可从正在运行的客户端读取 Path，传 `--cli`。先读 `--help`、`invoke --help`、`mode query`、`session list`。不改变全局联网模式。在线新建会写用户的工作区，核对已有授权与目标。只将本次设计所需的器件和绘图数据送入指定客户端。
- 已有工程、多页层次图、背面放置、异形槽孔、负片内电层、差分规则和复杂封装等，先看[定向操作与交付](eda-execution.md)。复用本技能对应模块和本机 `doc api` 写针对性操作，在授权副本上先读后改。不得将完整新板命令套到已有设计。多页按文档 UUID 定向分组操作，用[图页与整板核对](cli-preflight.md)复核清单、跨页网络和多单元。单页新板执行器不负责创建整套多页工程。
- 依据[官方 CLI 指南](https://github.com/easyeda/easyeda-client-cli/blob/main/cli-for-ai.md)查当前版本。方法示例可用 `lceda-pro.exe doc api --class-name PCB_Document --method-name importChanges | Out-String` 获取。脚本用 `invoke --session … --code-file -` 通过标准输入送代码，检查进程、JSON 外层和业务返回值。

用户要求可视化时，先按[录屏与中断](cli-preflight.md)确认目标窗口和分批显示方式。单页执行器每个阶段可能整批提交，需要展示逐模块变化时使用定向 CLI。

## 2　先设计，再形成计划

新板已有可查的系统库料号时，按[查库与图面预检](library-selection.md)读取符号和焊盘。首次执行可带 `--library` 指向同一输入计划的精查回执。先不加 `--apply` 做离线核验。执行时保留 `library-check.json`，放置后对比实际引脚，检查阶段另存 `sheet-review.json`。续跑不重新指定输入回执。

自动规划位置与路径时按[自动布局和布线](automatic-pcb.md)执行。每个双层板计划都需要顶层和底层的有效铜区，历史单面铺铜案例仅作历史记录。

以[RC 小板](../assets/rc-demo.json)为格式例子。其数值、工艺和布局只供回归。对新需求先读[原理图三轮审核](schematic-review.md)、[器件作用](component-roles.md)及[布局布线](pcb-workflow.md)。独立确定预期和允许的替代料。命令使用经过核查的计划，执行者需主动解决料号查询、引脚映射与走线规划。

| 字段 | 设计者给出的信息 | 如何检查 |
|---|---|---|
| scope、parts | 范围、位号 ref、立创编号 code、精确 mpn、footprint、锚点 x/y、rotation、mirror。可另给 device UUID 和 subPart | 查 lib_Device.search 的实际字段，核对数据手册和封装。先用 lib_Symbol.getGeometry 看符号体及引脚。多条候选不得盲选第一条。 |
| view | 原理图区域 [minX,maxX,minY,maxY]，单位 10 mil | 以实际图框边界、标题栏、器件文字为准，导出前看渲染结果。 |
| rules | 独立功能预期，groups 键用计划中的真实网络名，required 列必连端点，明确禁接的脚用 no_connect，parts 列要核的属性 | 设计模式需覆盖导出的编号端点。仅用于审查的宽松规则不能替代设计意图。只对 `no_connect` 明列的引脚写入 NC。先核实引脚存在且没有走线占用，再检查保存后、检查页和恢复时的标志。意外 NC、未连接警告或回读不符均需查明。 |
| sch_grid | 可选，实际电气网格 step 和 origin | 预检元件锚点和折点，布线前对照实际引脚，含未接脚，不自动取整。见[网格检查](cli-preflight.md) |
| pcb.mechanical_npth | 可选，按位号给出已核实的无号无网圆形定位孔数量，例如 `{"J5":2,"J6":2}` | 仅限[可验证的非金属化孔](transfer-checks.md)，不计编号电气孔，不按空键数量猜孔数。 |
| pcb.edge_ports | 可选，按位号指定开口朝向与板边限制 | 计划、布局与回读分别检查。见[接口检查](cli-preflight.md) |
| wires | 每条提供 net 和 points。用位号.引脚与折点组成正交路径。同网首条写网名，后续支线用 branch=true 并显式共用节点 | 引脚端点来自放置后的真实绝对坐标，保留小数。若需 T 接，主干明确列出连接点，避免同一组重复写网名。交叉不代表连接。 |
| pcb.layers、outline、placements | 铜层数，顺序排列的板框顶点，各位号的 [x,y,角度]。PCB 长度与坐标均为 mil | 先按致密区引脚出口、回流与结构分区试排，核实板框和丝印。锚点在板内不能替代外形、器件高度与插拔空间检查。 |
| pcb.routes、vias、pours、labels | 走线用 net、layer、width、points。过孔用 net、x、y、hole、diameter。实心铜区用 net、layer、polygon。顶层丝印用 x、y、text、size、stroke | 本机 4.1.128 层号为顶 1、底 2、内层 15/16、板框 11。依据实际 layer API、板厂层叠与项目约束校验。不得把演示线宽、过孔、铜厚或编辑器缺省间距当作设计依据。 |

在真实焊盘坐标未知时，第一份计划可暂留空 routes、vias，先按两面要求填好双层铜区，先到布局阶段，依据 layout.json 再规划路由。存在同号多焊盘时停止简写寻址，按物理 ID、局部坐标、层与孔形消除歧义。不得只取首个焊盘。

## 3　执行与分段复核

只画原理图时按[单页自动排版](automatic-sheet.md)生成计划。用 `--until inspect` 运行原理图预检，实际执行加 `--apply` 和已授权的新工程名或独立空白目标。依次放件、写线、保存并复核原理图，停在 PCB 转换之前。该模式不接受 PCB 自动配置或布局恢复。后续需要转入同一工程时用[定向操作](eda-execution.md)核对工程与图页，不在已画过的页面重跑空板放件。

在线 `--name` 指定显示名称，内部名由编辑器分配。`create.json` 记录建工程返回的 UUID，`init.json` 对应该工程的板与图页。若只有 `create.sent.json` 或命令超时，先核实原调用是否已结束，检查会话和目标工作区下实际创建结果，切勿直接重发。若已有 UUID 就按 UUID 查找项目。工程树刚打开时返回空数组不能单独证明无默认板。

在技能根目录执行。以下为命令格式，测试数据仅用于获准的验证。真实任务改用自行编制的计划与未占用输出目录。

```powershell
$plan = 'assets/rc-demo.json'
$out = Join-Path $env:TEMP ('eda-review-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
python -B scripts/run_design.py $plan
```

上一步只做本地计划预检。已有完整走线计划用下方命令。只有电路意图、封装和布局约束时，按[自动布局与布线](automatic-pcb.md)使用 `--auto-config` 或分段执行。选定一种执行方式，不要把创建命令依次运行。

**预检分两次进行。** 首次检查已知坐标上的线段、线宽、过孔外径及整个板框。含位号引脚的线段暂缓到 `layout.json` 可用后检查。绘板前按真实焊盘中心解析端点，检查异网同层铜线接触、异网通孔与各铜层走线接触、异网焊盘中心落在计划铜上、铜线或过孔伸出板框。报错会给出相应对象、层或坐标，修正后重查。成功时的 `copper-preflight.json` 仅统计这部分几何。焊盘边缘、工艺最小线距、异形孔、阻焊和实铺铜仍需单独复核。特殊板边工艺按定向操作处理。

**转板前核对三个来源。** 用 `inspect.json` 中画布回读的引脚对照原理图网表和设计规则。缺脚、跨页遗漏或未归类脚先定位到图页、位号和引脚，再决定是否转板。回读与网表可能共用同一库件，仍需根据器件手册核实封装引脚。只有局部材料时按[原理图检查](schematic-checks.md)报告实际覆盖范围。

```powershell
# 完整执行。项目名须唯一，使用英文字母、数字或短横线
python -B scripts/run_design.py $plan --name han-rc-test-01 --out $out --apply
```

```powershell
# 或者先试排，依据实际焊盘和走线通道细化计划后继续
python -B scripts/run_design.py $plan --name han-rc-trial-01 --out $out --apply --until layout
# 查看 layout.json，复核器件出口、朝向、结构、层与回流。调整副本的 routes、vias、pours、labels
python -B scripts/run_design.py $plan --out $out --apply --resume-layout
```

若已在专用 CLI 会话预建空板，使用 `--target target.json` 代替 `--name`。由当前客户端的 session list、getCurrentProjectInfo 和 getAllBoardsInfo 得出 session、project、board、schematic、page、pcb 六个字符串。必须核实目标为自己的空白板页，不能凭名称选择。没有自动清空或删除操作。一次在线实测中建工程后树起初为空，随后出现两个同名 Board1；现先等默认板出现再考虑创建。多候选停下复读，用 UUID 定位，不能重复新建。

## 4　运行中如何处理异常

1. [工程](../scripts/cli/project.js)校验会话、工程、页和 PCB 归属。图页与原理图实体的 UUID 用途不同。每个阶段有发送记录和返回回执。超时后调用可能仍在运行，先只读核对板页、命令返回及落盘状态，不能盲目重发。保留现场，按实际差异定向修复。暂停续跑仅适用于有完整 layout-pause.json 的计划暂停。
2. [原理图](../scripts/cli/schematic.js)在放件和保存后核对位号、坐标、旋转、镜像及实际引脚。布线前排除异网脚和意外 T 接。保存并等一致性后重读引脚和各网线段，按直线覆盖核对自动合并、拆分及反向记录。检查原理图 DRC、独立网络预期、属性和覆盖。渲染用 renderRegion，打开实际导出图确认。若同时存在同名原理图，先按 UUID 区分后再使用基于名称的渲染方法。
3. [转板](../scripts/cli/transfer.js)只对指定空板以原理图实体 UUID 执行 importChanges，等待实际位号和网表。检查[双网表](transfer-checks.md)后再放置。对仅缺 Value 的无标称值器件，只有双侧均无该字段、规则也未要求该值，且采购编号、型号和封装核实后才继续，保留 review。发现网络改名先核网络规则和物理映射。
4. [PCB](../scripts/cli/pcb.js)从实际焊盘复读位置和网络，按设计规划生成板框、走线、孔、铜区和丝印。检查实际拆段与预期路径双向覆盖。回流、压降、装配间隙、热及真实规则仍要按层数审查，路径搜索由离线布线模块根据实测布局执行。
5. [保存和导出](../scripts/cli/export.js)重开本次 PCB、重建铜，保存详细 DRC、规则、飞线、双网表、图像、BOM、坐标、Gerber 和工程包。对[装配清单](assembly-checks.md)按变体核实。新板执行器要求所有计划件在原始 BOM 和坐标中均列出，按同批 `board.epro2` 与目标 PCB 复核 CPL 面别、Ref 锚点和顶面角度。实际贴装清单、吸取中心与工厂方向另核。拒绝沿用失败批次的同名输出。
6. [离线复读](../scripts/check_build.py)按工程包内的文档关联核目标 PCB 的几何、网络、填充记录、DRC 及 Gerber 层文件。若由布局续跑，使用 routed-plan.json 作为最终方案。多板工程逐板传入对应的 ids、计划、绘制回执及输出目录，用额外参数 `--project-file` 指定同一个最终工程包。核对 manifest.json、transfer-check.json、assembly-check.json 和 build-check.json。即使返回 match，仍需按任务复核 Gerber 实际图形、板厂能力及性能。交付主动说明哪些是原生绘制、复读、估算和未实测项。

```powershell
$ids = if (Test-Path -LiteralPath "$out/context.json") { "$out/context.json" } else { "$out/ids.json" }
$final = if (Test-Path -LiteralPath "$out/routed-plan.json") { "$out/routed-plan.json" } else { "$out/plan.json" }
python -B scripts/check_build.py $out --ids $ids --layout $final --draw "$out/draw.json"
```

旧版 STM32 归档可在上述命令末尾加 `--routing-config assets/stm32-config.json` 统一按本例已核实的端孔和关键网条件复查。其它项目需使用其自身的约束。查[投影结果和限制](reference-check.md)，未配置的网络不能算通过。

### 导出中断后的只读复查

若本执行器已生成一批导出，先确认原调用已结束。用该目录下的最终计划离线复查。布局续跑用 `routed-plan.json`，其余用 `plan.json`。无需打开客户端。缺少导出回执时即使八个文件齐全也保留未确认状态。

```powershell
$final = Join-Path $out 'routed-plan.json'
if (-not (Test-Path -LiteralPath $final)) { $final = Join-Path $out 'plan.json' }
python -B scripts/run_design.py $final --out $out --recheck-export
```

- 这条命令只读当前批次，重核计划、原理图网表与 DRC、转板、工程和制造输出。有清单则交叉核对关键文件哈希。退出码 0 表示范围内匹配，1 包含待复核或检查失败，先看输出。它不会重发图元、重建铜或改报告。
- 实际 `--apply` 的 `manifest.json` 将 `export_complete`、`geometry`、`build_status`、`manual_checks`、`assembly` 分开保存。仅当四层顶层指定路径投影通过、逐层文件一致且没有其他问题时，允许带“待复核物理叠层与回流”完成导出。此时 `build_status=review`，离线复读仍返回 1。残余缺口、未识别的图层、装配不符、DRC 或飞线异常不能按此例处理。`production_release` 保持为 false。
- 若中断发生在放件、连线、转板或绘板，按[现场复读](cli-preflight.md)比较发送记录、文档 UUID 与实际图元，再针对缺项处理。没有完整布局暂停凭据时不自动重发写命令。

## 实测范围

专业版 4.1.128.eafc08c8 的 RC-01 是四器件、八个逻辑端点、三网的新建演示。双层分阶段调用，四层使用目标空板由运行器贯穿。本次历史双层样板只铺底层，现行示例计划已补顶层。两者均在保存并重开 PCB 后检查，详见[验收记录](acceptance-cases.md)。异步新建防重复与焦点拦截经过离线模拟，布局暂停续跑还使用四层实测导出做离线重放。案例不证明高速差分、复杂自动布局或多页量产板已验证。

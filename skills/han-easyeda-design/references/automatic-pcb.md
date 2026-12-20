# 从约束生成 PCB 布局和走线

## 选布局和走线

先看[引脚、模块及特殊区域](layout-details.md)，把机械约束、真实流向与不能跨越的边界落实到坐标。用[候选布局](placement-trials.md)比较主控朝向、接口和功能组，按[多轮试布](route-trials.md)先保连通、规则、供电与回流。普通信号默认按[同向成组与短斜角](route-alignment.md)选线。先排通道和端点，再看单层线条是否连贯、成束，拐角是否短而一致。布线中遇到拥塞、冗余换层或重复折返时，按[布局布线联合优化](joint-routing.md)尝试微调允许移动的器件，再局部重布。小板需重查板边和安装净空。需要录屏时在布线前进入[录屏视图](visible-routing.md)。落盘后按[地铜复核](copper-audit.md)检查。

普通信号在同一布局上用 `rank(..., visual_nets=lane)`，允许联动布局时用 `improve(..., board_key=visual_key(lane))`。这里的 lane 是允许一起走的实际网名列表。基础寻路器给出首版后，保留它和重新排线的候选一起参选。跳过以缩短为目的的强制收尾。总长、总转角、总过孔数均不决定美观优劣。明确的时延、匹配、压降、串扰及回流约束仍需独立核验。四层板按相同的视觉思路目检各层，按真实叠层核查参考面。

## 适用条件

先按器件资料和三轮审核确定网表、功能分区、层叠与关键路径。程序支持单页、顶面元件、唯一编号焊盘、直线与 45° 网格寻路、通孔及正片铜区。布线器使用顶底信号层，四层的内层供参考铜使用。特殊阻抗、等长、差分、隔离、埋盲孔、射频和混合焊盘等超出本工具范围，单独设计并验证。Python 3.10+，NumPy、Shapely 2.x。只读操作无需打开客户端。

**双层板必须在顶层、底层都铺铜**。这是用户工作约定。分别确定网络，普通单地 MCU 板一般用 GND。涉及隔离、天线、传感器、晶振等禁铜区时先按资料划出避让区，再安排两面可用铜区。需要带内孔的区域必须用能表达孔洞的定向操作，不能用覆盖禁铜区的大矩形代替。不同地网的连接方式按器件资料和回流需求单独确定。若要求互相冲突，明确说明并解决。四层依据实际层叠和参考面规划。

[嘉立创图层管理器](https://prodocs.lceda.cn/cn/pcb/tools-layer-manager/)区分正片信号层与负片内电层，后者在编辑器中用线条分割，制造 Gerber 按正片输出。[图层 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.epcb_layertype.html) 对应 `SIGNAL` 和 `PLANE`。[叠层比对](../scripts/check_stackup.py)可核对四层中任一内层的[图层编号](https://prodocs.lceda.cn/cn/api/reference/pro-api.epcb_layerid.html)、类型、顺序及物理字段，类型改变也会报差异。`plane_geometry_checked=false` 表示未查负片分区及连通性。有内电层时另核分区网络、重新构建后的避空与热连接，再查导出实铜和回流，不能直接套用正片铜区规划。

## 形成输入

有[查库回执](library-selection.md)时，首次 `run_design.py --auto-config` 可配合 `--library` 读取封装。配置中 `footprints`、`pad_layers` 一起省略时由库几何生成，一起提供时核对焊盘与层别并保留更大的外围避让。板面高度、结构、插拔和工艺间距仍需单独约束。实际路由继续使用放置后读回的焊盘。

1. 对照 [STM32 示例](../assets/stm32-intent.json)编制工程意图，明确物料、原理图坐标、引脚预期、板框、铜区和丝印。首次 placements、routes、vias 为空。独立同名网络的远端线段显式给 label=true，几何共点分支给 branch=true。引脚旋转按读取的实际坐标确认。导线穿越异网脚、禁接脚或形成异网 T 接时，写线之前就应停止。
2. 按[参数示例](../assets/stm32-config.json)建立配置。通过 lib_Device.search 以采购编号、料号、封装及必要时 UUID 唯一匹配。在授权会话读 lib_Footprint.getGeometry(d.footprintUuid,d.libraryUuid)。用 [auto_place.from_geometry](../scripts/auto_place.py) 将按采购编号索引的结果转换为 footprints 与 pad_layers。核实结构外形、引脚方向、焊盘开窗、插拔和装配空间。库的 fullBBox 只作初始包络。焊盘 bbox 已含局部旋转。
3. 布局参数 placement 中，fixed 固定结构接口，order 设置摆放顺序，limits 和 rotations 约束锚点及方向，zones 给优先区域，near 为两端点、权重和可选中心距离上限。gap、edge、keepouts 为器件间隔、距板边和禁放矩形。corridor_costs 可保留两端网络的直线路径。上述长度及 PCB 坐标均用 mil。电容是否就近须另核实际电源路径和地回路。
   对确需装配后可读的顶层丝印，可按[标识留位](silk-checks.md)把实测 `reserve_mil` 写进文字或位号条目。自动摆放与实焊盘复读共用这组禁放框。移动文字后重算，导出时再核实际开窗。
4. 布线参数 routing 由当前规则和项目约束给出。width、widths、clearance、edge、hole、diameter 分别给普通及分网线宽、铜距、板边余量、孔径和外径。priority 排关键网，seed_pairs 指定某网优先连接的端点对，top_only 限制换层，allow_bottom 控制底面信号。protect_return 在已规划底面地铜的前提下为指定顶层路径保留参考走廊。对 protect_return 中的网，through_pad_gap 额外指定信号线边到异网非地通孔焊盘包络的最小间隔，取值不小于普通铜距。按实际反焊盘范围选取，在 Gerber 上检查是否仍跨入邻脚避让区。本例采用 16 mil，不能直接移植。底层铜区要能覆盖需接地的端点和过孔。铺铜前的几何推算不含实际热焊盘和制造修正。
5. 先选定需要连续参考的关键网，写入 `routing.protect_return`，指定 `ground`。寻路和直连优化均检查参考面边界、异网焊盘、避让区和孤岛。`return_margin` 是在线宽之外追加的投影检查余量，单位 mil。规划阶段还要留出普通铜距。顶层受保护线要求相邻层为单一指定参考网，双层用底面，常规四层用第一个正片内层。自动寻路在选定层合并所有同网地铜，扣除该层竞争铜区及间距。不同层的同网铜不能直接跨接断口。混合参考网、跨层或不同层序的路径按[逐段投影](reference-check.md)单独核查。
6. `terminal_relief_mil` 控制导出后对端点通孔的处理，默认 0，保留所有缺口。需要单列接插件本身的避让时，根据焊盘和实际开口确定上限。STM32 示例中开口长边约 95.13 mil，焊盘长边约 66.93 mil，单边差约 14.10 mil，故本例上限取 15 mil。它与布线时到异网通孔的 16 mil 是两个参数。都不能作为板厂通用规则。
7. 当寻路失败时，先定位受阻焊盘或参考区。比较换角度、移动无源件、改变分区和调整网络顺序的效果。再试 grid、retry_grids、direct_first、fanout_reserve、via_cost 等。受保护网受阻时先在同组内调整顺序，地扇出失败时尝试改变引脚顺序或使用已给出的备用网格。其他网络的铺铜不计作已布通的信号路径。不能为布通而暗改铜距或放宽硬性电气约束。

### 布局方案怎么试

先把有依据的关键连接写成[器件用途与引脚对](functional-links.md)。用 `--goals` 将约束带入 `--auto-config`，比较摆放顺序或角度对各引脚间实际试布路径的影响。可用 `preview_links.py` 放大查看绕行。若方案移动了按键或接口，核对外壳约束后再写入。外壳已定的器件宜纳入 `fixed`。位置改变后保留的绝对丝印坐标需另行复核。

- 完整新板的每个编号焊盘都必须有明确用途。程序按封装清单反查必连与明确空脚，漏填时会列出位号和脚号。先按手册和接口定义查清，不能为让试布通过而批量补 NC。机械孔、同号多个实体焊盘和特殊封装按定向流程确认。
- `routing.widths` 必须逐字匹配网络名，含空格或拼错的键会报错。用结果中的 `by_net` 核实各网实际规划线宽、路径数、分层线长、过孔数和指定铺铜层。`pour_layers` 表示计划铜区，线长为线段几何长度之和，不能推断实铺状态、传播延迟或差分匹配。
- `placement.keepouts` 限制器件摆放。`routing.keepouts` 是各铜层都需避开的矩形，自动寻路会查焊盘包络、走线和过孔。此项不在编辑器创建禁布图元，也不会自动从实心铺铜边界挖孔。要限铜时按实际形状分区或用定向操作，并检查输出实铜。
- 默认 `snap=true`。某个器件在常规网格上找不到落点时，按旋转后的包络补试锚点窗口、邻件和禁放区的净空边界。`snap=false` 不做这轮补试。候选规模和回溯预算有限，搜索失败不能证明板框一定放不下。
- `near` 的硬距离在计划和实际布局上分开计算。用回读的焊盘中心和锚点复查实际距离，避免把实际锚点与库内名义偏移拼成一个并不存在的焊盘。读数容差不放宽距离上限。
- `routing.edge` 是规划铜到板边的退让量。先用内缩后的板框裁切所选参考层铜区，再判断保护路径、地连通和孤岛。仅靠点或线相接不能算有效铜连接。铜颈宽度、热焊盘和实际铺铜仍要在编辑器与 Gerber 中复核。
- 用 `fixed` 和 `limits` 表达确实不能偏移的结构要求。公制转 mil 时保留换算精度，布局搜索会保留精确吸附点，对没有采样网格点的窄窗口补试边界。间距、板边和 `near` 上限保持原值。若实际图元精度改变位置，在回读时复查。
- 给有调整余地的元件设 `zones`。`placement.zone_weight` 控制偏离优先区的代价，默认 20，设为 0 关闭区域偏好。先找受阻的出线方向，再比较几个可行的优先区和权重。每次重新 `--trial` 检查预测走线，分开记录放得下、试布成功、实板图元回读和 DRC 结果。
- [STM32 离线回归](../tests/test_stm32_replay.py)中，单独去掉 10 个可动元件的锚点限制，曾在 BOOT0 到 J1.1 处受阻。保留 3 个固定接口、4 个已有优先区、方向、邻近及布线约束，另给 C1、C3、C4 三个优先区，把区域权重设为 30，可用库焊盘预测试布。该参数仅用于此案例，仍需工程分区判断。可在技能根目录执行 `python -B -m unittest discover -s tests -p test_stm32_replay.py -k test_trial_without_limits` 复现，无需打开客户端。

板边接插件在选库时记录局部开口和外指方向，能确定边界的矩形顶面布局配置 `placement.edge_ports`。按[接口与实装检查](cli-preflight.md)核实开口、操作空间及极性。先看 3D 侧视或机械包络，布线前复查焊盘间距、出线通道和地返回路径。保留回读报告。没有方向配置不声称脚本已确认方向。

## 连续执行与分段执行

输入是已审核的电路意图和本板布局布线约束。由执行者编制并核对输入，不要求用户手填 JSON。两种执行方式共用同一套摆放、焊盘复核和布线算法，每个新工程只选一种。

### 已核对完整约束的空白单页板

在技能根目录运行。下面这条命令只在内存摆件和试布，不写文件或启动编辑器。示例使用 STM32 归档约束，实际项目换成自己的输入。

```powershell
$intent = 'assets/stm32-intent.json'
$config = 'assets/stm32-config.json'
python -B scripts/run_design.py $intent --auto-config $config
if ($LASTEXITCODE) { throw '先检查意图、封装和寻路约束' }
```

要实际绘制时，按[客户端流程](cli-design.md)确认目标、授权、三轮审核和实际客户端版本。已明确允许新建工程且无需中途核定摆件时，可连续执行。下面的命令会写入当前工作区。

```powershell
$job = 'han-board-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
$out = Join-Path $env:TEMP $job
python -B scripts/run_design.py $intent --auto-config $config --name $job --out $out --apply
```

1. 先用库焊盘预估路径。只有指标保存在 `prediction.json`，不会将预测走线送入编辑器。核对 `auto-config.json` 与 `plan.json`。
2. 绘制和审查原理图，核对实际引脚、网表和转板结果。落盘 `layout.json` 和 `layout-pause.json` 后，用回读焊盘重新寻路。核对 `auto-routing.json` 的端点、位置误差、实测布局上的路径统计和 `routed-plan.json`。
3. 寻路期间工程可能变化。下发铜线前复查会话、图页、引脚、导线、网表与焊盘，运行几何预检，再绘板和导出。最后看 `manifest.json` 中的检查状态和原始输出。
4. 预测试布失败时不会开工程。若已布局、实际寻路失败且尚未发送 resume 或 draw，在原布局上调整布线策略。以当前 `$out/plan.json` 和 `$out/layout.json` 作为下一节最后两条命令的输入，输出新计划并在同一个 `$out` 续跑。已有发送记录时先查现场，避免重复写入。不要重建同名工程。已有板、多页或尚待确认的结构约束按[定向流程](eda-execution.md)处理。

### 要在布局后检查或调整的板

[计划工具](../scripts/plan_board.py)只写新的本地计划文件。按[客户端流程](cli-design.md)确认目标及授权。在技能根目录执行，实际使用时换成本次设计和唯一目录。

```powershell
$intent = 'assets/stm32-intent.json'
$config = 'assets/stm32-config.json'
$job = 'han-test-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
$work = Join-Path $env:TEMP $job
New-Item -ItemType Directory -Path $work -ErrorAction Stop
python -B scripts/plan_board.py $intent $config --trial --out "$work/placed.json"
if ($LASTEXITCODE) { throw '检查布局约束' }
# 以下命令会写入获准的新工程
python -B scripts/run_design.py "$work/placed.json" --out "$work/eda" --name $job --apply --until layout
if ($LASTEXITCODE) { throw '检查回执和当前图页' }
python -B scripts/plan_board.py "$work/eda/plan.json" $config --layout "$work/eda/layout.json" --out "$work/routed.json"
if ($LASTEXITCODE) { throw '核查实际焊盘和寻路结果' }
# 复核摆件、关键路径、丝印和规则后再续跑
python -B scripts/run_design.py "$work/routed.json" --out "$work/eda" --apply --resume-layout
```

示例先用 `--trial` 进行库焊盘预布线，只输出放置方案。仅需试排时可省略此参数。实际寻路前用 verify_layout 核对位号、固定接口、启用铜层、角度、逐脚层号、网络和相邻约束。检查实测位置的焊盘包络对板边和禁放区的距离。客户端仅返回中心坐标时，尺寸来自经核对的封装库。坐标读数容差不能放宽实际间距。只把真实 layout.json 的结果交给 [自动布线](../scripts/auto_route.py) 后写板。

工具将关键网及参考要求写入 `pcb.reference_check`。暂停时保留已确认的检查范围。续跑先复核原理图位姿、引脚、网络和导线覆盖，再核 PCB 实际焊盘。需重排时到授权工程按差异操作，重新读回布局和网表，保留原回执。

## 收尾、丝印与 3D

- 丝印在摆件之后重新核。pcb.designators 按位号明确水平居中位置、字号和笔画，不改电气位号。pcb.labels 放功能名和引脚名。预检拦截文字中心重合，保存后检查旋转、镜像和对齐。字形边缘碰撞、遮挡、器件与板边避让仍需在实际丝印层和 3D 正视图复核。保留极性和一脚标记，斜视检查插拔。
- 通过 dmt_EditorControl.openPcb3DPreview(PCB标签) 打开并等待 waitForDocumentReady，另读组件模型及 pcb_3DPreview.getEngineInfo()。用 getCamera、setCamera 取景，渲染后读取 getCurrentRenderedAreaImage(预览标签)。校验当前标签和内容。预览可能保留上一帧，更新后重开专用预览并核对。模型绑定不能证明实体配合。
- 按[嘉立创铺铜说明](https://prodocs.lceda.cn/cn/pcb/place-copper-region/index.html)重建并复读工程。双层板两面都要有实际填充，另查断铜、细颈、热焊盘辐条和孤岛。区分历史空记录和活动铜区。任何活动区为空或非空填充找不到所属铜区均需查清。
- 查 `build-check.json` 的 `gerber.pour_check`，核对顶底层实填、线宽与路径、关键网投影。发现缺口先按毫米坐标定位到焊盘或过孔，调整相关走线后重新导出整套文件，再查受影响网络。对照[结果解释](reference-check.md)区分遗漏、待核和实测范围。最后比对 DRC、飞线、双网表、BOM 和坐标。

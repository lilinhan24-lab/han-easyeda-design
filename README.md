# han-easyeda-design

**让 Codex 在嘉立创 EDA 专业版里画原理图、布 PCB，再把设计结果逐项查一遍。**

这是我为双层板和四层板开发的个人 Skill。你给出板子的用途、接口和结构限制，Codex 通过专业版内置 CLI 操作编辑器。完成后，可以打开工程继续修改，也可以对照网表、Gerber 和 3D 视图检查设计。

[看两个项目](docs/cases.md)　·　[开始使用](#开始使用)　·　[查看 Skill](skills/han-easyeda-design/SKILL.md)　·　[检查记录](skills/han-easyeda-design/references/acceptance-cases.md)

![N647 × IMX335 视觉扩展板，蓝色四层板的嘉立创 EDA 3D 预览](docs/images/n647-3d.png)

*N647 × IMX335 视觉扩展板，65 × 50 mm，四层，设计评审版。下载后用浏览器打开 [index.html](index.html)，可以切换原理图、PCB 和 3D 视图。*

## DRC 已经是 0，为什么还改了 11 段线？

给 STM32F030 最小系统板布线时，编辑器连续三版都报 **0 违规、0 飞线**。把调试线按实际线宽投影到底层实铜上，才看到 SWCLK 下方有 1 处缺口，SWDIO 下方有 2 处。它们都靠近其他网络的通孔避让区。

| 双面铺铜后，仍有 3 处缺口 | 调整 11 段走线后，剩余 0 处 |
| --- | --- |
| ![红色标出靠近 J2.2、J2.1 和 J3.5 的缺口](docs/images/swd-before.svg) | ![Rev A 的四条受查路径已避开这三处缺口](docs/images/swd-after.svg) |

两图按相同比例绘制，蓝绿色为底层地铜，白线为 SWCLK，黄线为 SWDIO。红色标出缺口。改线后重新铺铜、导出，再查同样的 4 条路径，检查范围内的缺口降到了 **0 处**。信号质量还需要仿真或上板测量。

| 实际项目 | 让 Skill 做什么 | 可以核对什么 |
| --- | --- | --- |
| [STM32F030 最小系统板](docs/cases.md#stm32) | 从空白页绘制，固定三组排针，自动安排其余 10 个器件并布线 | [原理图](docs/images/stm32-sch.png) · [双层 PCB](docs/images/stm32-pcb.png) · [3D](docs/images/stm32-3d.png) |
| [N647 × IMX335 扩展板](docs/cases.md#n647) | 分页绘制，检查 316 个编号引脚，在 3D 视图中发现端子朝向问题 | [四页原理图](docs/cases.md#sheets) · [四层 PCB](docs/images/n647-pcb.png) · [修正后的端子](docs/images/n647-terminal.png) |

这两块板展示的是设计和文件复核。两版新设计均未完成样机验证。N647 的钢网开口和物理叠层仍待确认。

## 从需求到可编辑工程

- **从指标选电路。** 根据供电、信号范围、负载和预算[比较候选架构](skills/han-easyeda-design/references/architecture.md)，[核算器件参数](skills/han-easyeda-design/references/component-sizing.md)。[模拟前端示例](skills/han-easyeda-design/references/analog-design.md)展示了低通方案筛选、网表复核和 ngspice 验证。
- **画原理图。** 按器件用途和引脚位置[自动排版单页原理图](skills/han-easyeda-design/references/automatic-sheet.md)，检查跨网连接和标注遮挡，再做三轮审核。
- **边布线边调整布局。** 锁定结构和用户指定的器件，在允许范围内[微调位置和方向](skills/han-easyeda-design/references/joint-routing.md)。确认电气约束与回流后，按[同向成组和短斜角](skills/han-easyeda-design/references/route-alignment.md)整理线束。保存重开后再检查[实际铺铜](skills/han-easyeda-design/references/copper-audit.md)与连接。


| 阶段 | 要回答的问题 | 工作依据 |
| --- | --- | --- |
| 明确需求 | 哪些接口、尺寸、器件和预算不能改？哪些指标还缺依据？ | [器件作用](skills/han-easyeda-design/references/component-roles.md) |
| 原理图第一轮 | 供电、复位、启动、信号方向和跨页连接是否正确？ | [三轮审核](skills/han-easyeda-design/references/schematic-review.md) |
| 原理图第二轮 | 在预期电压、负载和温度下，器件还留有多少裕量？ | [设计依据](skills/han-easyeda-design/references/design-cases.md) |
| 原理图第三轮 | 料号买得到吗？封装能装吗？关键器件有位置摆吗？ | [封装与装配](skills/han-easyeda-design/references/assembly-checks.md) |
| 布局布线 | 先固定接口和禁布区，再按功能分区、关键回路和参考层安排器件与走线 | [自动布局布线](skills/han-easyeda-design/references/automatic-pcb.md) · [双层](skills/han-easyeda-design/references/pcb-2layer.md) · [四层](skills/han-easyeda-design/references/pcb-4layer.md) |
| 保存与复核 | 重开后连接、铜区和规则还在吗？3D 装配与制造输出一致吗？ | [关键网投影](skills/han-easyeda-design/references/reference-check.md) · [执行与交付](skills/han-easyeda-design/references/eda-execution.md) |

双层板默认顶底两面都铺铜，这是本项目的设计约定。四层板依据实际工艺和信号回流安排层叠。AGND、PGND 如何连接，要看芯片资料和实际电流路径。

## 开始使用

**只看案例**可以直接打开 [案例记录](docs/cases.md)，无需安装嘉立创 EDA。展示包包含图片、Skill 和测试代码。完整工程、个人器件库和离线回放所需的工程归档未随包提供。

**实际画板**使用 Windows、Codex、带内置 CLI 的嘉立创 EDA 专业版、Python 3.10 或更高版本、NumPy 和 Shapely 2.x。案例使用专业版 4.1.128。其他版本先按[官方 CLI 指南](https://prodocs.lceda.cn/cn/api/guide/cli.html)核对命令和 API。

1. 将 [skills/han-easyeda-design](skills/han-easyeda-design/) 整个文件夹复制到目标项目的 `.agents/skills/` 下。确认入口是 `.agents/skills/han-easyeda-design/SKILL.md`。已有同名版本时先核对差异。
2. 在 Codex 中打开目标项目，输入 `$`，选择 `han-easyeda-design`。若未出现，检查安装层级并重启 Codex。参见 [Codex Skills 文档](https://developers.openai.com/codex/skills/)。
3. 先试一次只读审图。附上原理图、网表和已知约束，在输入框中使用下面的请求。

```text
$han-easyeda-design 请只读审核附件中的原理图，按电气功能、性能与可靠性、
成本与可制造性分三轮检查。每个问题给出位号、依据、影响和建议。
标出转 PCB 前需要确认的事项，缺少的资料单独列出，不修改工程。
```

准备新建测试板时，可以这样说。**在线模式下新建工程会写入当前工作区。**

```text
$han-easyeda-design 使用嘉立创 EDA 专业版内置 CLI，在独立新工程里从零画一块
STM32F030F4P6 双层最小系统板。外接稳压 3.3 V，使用内部时钟，保留 SWD、
复位和引出排针。先完成三轮原理图审核，再转 PCB、布局布线、双面铺铜。
在编辑器里分阶段展示，保存重开后检查 DRC、飞线、SWD 参考铜和 3D 装配。
交付可编辑工程、导出图和未验证项。保留已有工程。
```

### 想先检查脚本能否运行？

在展示包根目录打开 PowerShell。以下命令使用独立虚拟环境，只校验随包提供的 RC 绘图计划，不启动 EDA，也不创建在线工程。

```powershell
Set-Location .\skills\han-easyeda-design
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install numpy "shapely>=2,<3"
.\.venv\Scripts\python.exe -B scripts\run_design.py assets\rc-demo.json
```

预期输出为 `Valid drawing plan. No CLI calls, no files written.`。实际绘图时需让 Codex 使用装有 NumPy 和 Shapely 的 Python 环境。

想试自动布局布线，可以在同一目录用随包的 STM32 约束跑一次离线试布。

```powershell
$trial = Join-Path $env:TEMP ("stm32-" + [guid]::NewGuid().ToString() + ".json")
.\.venv\Scripts\python.exe -B scripts\plan_board.py assets\stm32-intent.json assets\stm32-config.json --trial --out $trial
```

终端会显示预测路径和过孔数量，临时目录中保存布局计划。试布使用预测焊盘，布线结果只供评估。正式布线需要从编辑器读回真实焊盘。

### 复核本地安装

在 Skill 目录运行 `.\.venv\Scripts\python.exe -B tests\run_offline.py`。安装 Node.js 后可以同时运行 CLI 模拟测试。录屏变化检查需要 FFmpeg 或 `imageio-ffmpeg`，模拟电路仿真另需 ngspice 和对应器件模型。

本次打包在 Windows 上使用三份原始归档运行了 [严格回归](skills/han-easyeda-design/references/acceptance-cases.md)，604 项 Python 测试和 37 项 Node.js 模拟测试全部通过。仓库不包含 RP2040、STM32 和 N647 的原始工程归档，单独运行时会列出跳过的归档检查。离线回归只覆盖脚本逻辑和历史数据，本次没有重新操作客户端或测试实板。

### 当前能自动做到哪一步？

[通用执行器](skills/han-easyeda-design/references/cli-design.md)面向空白单页新板，支持顶面器件、直线段、通孔和正片实心铜区。多页原理图、已有工程、复杂封装等需要按对象调用 CLI，分步读取和核对。N647 使用了这条分阶段路径。当前没有把任意工程一键转成可投产 PCB 的验证记录。

由 **han** 开发的个人项目。嘉立创 EDA 专业版提供编辑器和 CLI，Codex 负责调用 Skill。可继续阅读[器件与工艺资料来源](skills/han-easyeda-design/references/sources.md)。

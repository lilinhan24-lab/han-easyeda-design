# 设计依据与复用来源

整理于 2026-12-10，2026-12-12 增补。使用时核对当前版本及具体器件/产品适用性。只读取任务需要的条目。分用途的依据见[器件作用与物理实现](component-roles.md)，实机检查范围见[验收记录](acceptance-cases.md)。

## 来源使用规则

原理图选型按场景查看原厂资料、设计案例和模型限制。包括[上下拉与 RC](size-passive.md)、[去耦网络与晶振](size-caps.md)、[运放和低侧驱动](size-active.md)、[接口与保护](size-interfaces.md)。按[电路初稿流程](circuit-design.md)核对选中器件与实际引脚。

- 查找设计参考时可使用 [官方与个人硬件案例研究](design-cases.md)，按目标问题选资料，不要求每次重读所有案例。下面的软件仓库仅支持操作/自动化架构，不能当作电气设计已获得验证的证据。

- 数值约束记录文档标题、版本/日期、章节、适用型号/封装和工况。计算区分推荐、绝对极限、估算及实测。
- 芯片应用笔记解释设计，不能取代对应数据手册/勘误；EVM 用作参考，不能直接证明修改后性能。
- 标注依据性质：器件明确要求、条件性工程建议、案例观察、自己的推导/假设、工作组织约定。厂商文章中的示例顺序和经验也可能有条件，不能仅凭“官方”二字升格为所有板子的强制规范。
- 发生冲突先比较型号、封装、版本、工作条件及资料负责的问题；不可机械地用通用应用笔记覆盖目标芯片要求，也不可用某个芯片的接法覆盖全部 AGND/PGND。尚不能解决的冲突记录影响并查原厂澄清或验证。
- IPC/IEC 官方公开索引、预览和范围说明可用于选择标准；没有授权全文和具体条款时，不声称逐条符合或编造表格数值。
- 公开可读不等于可整篇分发。本技能为自行整理的流程摘要与链接，未复制仓库代码或打包厂商手册；后续复制内容需核对相应许可、版权/NOTICE 和文件例外。

## GitHub 与工具架构

| ID | 来源 | 已核对内容与用途 |
|---|---|---|
| S1 | [easyeda-cli-skill](https://github.com/easyeda/easyeda-cli-skill) · [LICENSE](https://github.com/easyeda/easyeda-cli-skill/blob/main/LICENSE) | README/许可证，Apache-2.0；检测客户端、动态发现及文件操作。未将其安装或复制为本技能 |
| S2 | [官方 CLI 指南](https://github.com/easyeda/easyeda-client-cli/blob/main/cli-for-ai.md) | 本机帮助、内置文档、返回值和落盘核查；命令不写死 |
| S3 | [atopile](https://github.com/atopile/atopile) · [LICENSE](https://github.com/atopile/atopile/blob/main/LICENSE) | README/许可证，MIT；借鉴单位/公差/约束及模块化理念，主要面向 KiCad，未适配或运行 |
| S4 | [KiBot](https://github.com/INTI-CMNB/KiBot) · [LICENSE](https://github.com/INTI-CMNB/KiBot/blob/master/LICENSE) | README/许可证，AGPL-3.0；借鉴可重复制造交付，未复制代码或声称支持嘉立创 |

## 器件与信号路径

[电路架构与实测边界](architecture.md)记录了 STM32F030F4P6 封装与电平依据、器件接口建模及开源模块案例。[ST AN4325](https://www.st.com/resource/en/application_note/dm00089834-getting-started-with-stm32f030xx-and-stm32f070xx-series-hardware-development-stmicroelectronics.pdf)用于核对 F030/F070 系列供电、复位与时钟。其 64 脚示例需回到具体型号的封装引脚表核对。自动排版的官方连接语义、开源布局研究和适用限制见[单页排版依据](automatic-sheet.md)。

| ID | 来源 | 使用边界 |
|---|---|---|
| S5 | [TI SLVA689A 开漏总线](https://www.ti.com/lit/an/slva689/slva689.pdf) | 第 2 节，上拉上下限及总线电容 |
| S6 | [TI SLVA680A 接口 ESD](https://www.ti.com/lit/an/slva680a/slva680a.pdf) | 入口、钳位与泄放回路的寄生路径 |
| S7 | [TI SSZT533 驱动与返回路径](https://www.ti.com/document-viewer/lit/html/SSZT533/GUID-8E8A4702-76CD-495F-A121-6F12027C6292) | 驱动与返回成对考虑、面积与寄生电感 |
| S8 | [ADI AN-136 非隔离开关电源布局](https://www.analog.com/en/resources/app-notes/an-136.html) | 电源布局、采样及噪声；具体接地和尺寸仍按目标 IC |
| S9 | [ST AN4488](https://www.st.com/resource/en/application_note/dm00115714.pdf) | 已读适用范围及章节概览，STM32F4 的供电/启动/调试/布局，不能推广到全部 STM32 |
| S10 | [乐鑫原理图检查表](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32/schematic-checklist.html) · [布局指南](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32/pcb-layout-design.html) | 器件专属检查和双层/四层区别；RF、晶振、孔数和线宽数值不能泛化 |
| S11 | [TI SCAA082A 高速布局](https://www.ti.com/lit/an/scaa082a/scaa082a.pdf) | 参考面、回流、快速信号等；按具体接口建立规则 |

## 本次流程审查补充

以下阅读范围用于修正流程与适用条件，不表示已审阅文档所有条款：

| ID | 来源 | 阅读范围、用途与边界 |
|---|---|---|
| S16 | [ADI：Passing EMI Compliance Testing the First Time, Part 3](https://www.analog.com/en/resources/technical-articles/passing-emi-compliance-testing-the-first-time-part-3.html) | 原理图表达物理意图、接地架构与回流分析；区分低频压降和快速变化电流的影响。文章方法不能直接当作所有项目的统一接地方案 |
| S17 | [ADI：Passing EMI Compliance Testing the First Time, Part 4](https://www.analog.com/en/resources/technical-articles/passing-emi-compliance-testing-first-time-part-4.html) | 供电/回流提前规划、受约束模块优先和分块布局布线。采用其约束分析思路，不把作者的层数偏好或步骤顺序写成硬规则 |
| S18 | [TI SPRADO3B：AM625 系列原理图设计指南与检查表](https://www.ti.com/lit/ug/sprado3b/sprado3b.pdf) | Rev. B，2025-09；阅读概述及未使用外设、引脚复用和相关审核条目（3.4、5.4.3、7.8）。借鉴设计指导与检查项对应的方法；IOSET、引脚和电气值仅适用于文档列出的器件 |
| S19 | [ST AN2867：STM8/STM32 振荡器设计指南](https://www.st.com/resource/en/application_note/an2867-guidelines-for-oscillator-design-on-stm8afals-and-stm32-mcusmpus-stmicroelectronics.pdf) | Rev. 25，2026-10；阅读适用范围、3.4/第 4 章相关设计段落及结论。晶体与振荡器匹配涉及负载、寄生、增益裕量和驱动电平；公式、阈值和布局依目标器件，不能将晶振当普通数字时钟处理 |

同时复核 S8 的采样/布局段落和 S11 的 1.6、2.1、2.2 及去耦相关段落。回流、去耦、层叠等结论须结合实际几何与频率；本技能的阶段划分是归纳，不是这些来源规定的固定审核流程。

## 标准与制造

| ID | 来源 | 负责的问题 |
|---|---|---|
| S12 | [IPC 官方设计标准索引](https://www.electronics.org/ipc-design-standards) | IPC-2221/2222 通用/刚性板设计；2152 载流；2231 DFX，索引不是全文 |
| S13 | [IPC PCBA 标准指导](https://www.electronics.org/sites/default/files/documents/PCBA-Checklist_0.pdf) | 封装/焊盘、制造及装配标准映射；质量 Class 与可制造等级不同，不混用 |
| S14 | [IEC 60664-1 范围](https://webstore.iec.ch/en/publication/59671) · [含 2025 修订版本](https://webstore.iec.ch/en/publication/107319) | 绝缘配合。需核对产品标准、频率和环境等适用性；高频绝缘不能仅凭直流电压套用 |
| S15 | [JLC DFMA](https://jlcpcb.com/blog/design-for-manufacturing-and-assembly) | 制造/装配应在器件和封装阶段介入；下单参数按当前板厂能力 |

## 嘉立创官方教程

### 器件选型与库几何

- [专业版 CLI](https://prodocs.lceda.cn/cn/api/guide/cli.html)与[批量查库](https://prodocs.lceda.cn/en/api/reference/pro-api.lib_device.batchsearchdevices.html)用于确认会话、搜索分组、分页、缺组和全离线限制。批量接口为预览接口，先核对本机版本。
- [属性检索](https://prodocs.lceda.cn/cn/api/reference/pro-api.lib_device.searchbyproperties.html)及本机 `lceda-pro.exe doc api --class-name LIB_Device --method-name searchByProperties` 说明回退时可能跳过封装等属性过滤。编号看 `otherProperty['Supplier Part']`。按[本地筛选](library-selection.md)复核实际返回值。
- 用[符号几何](https://prodocs.lceda.cn/en/api/reference/pro-api.lib_symbol.getgeometry.html)和[封装几何](https://prodocs.lceda.cn/cn/api/reference/pro-api.lib_footprint.getgeometry.html)获得引脚、焊盘和外框，再与放置后的坐标比较。符号源文件笔画解析仅用于预览，随版本复测。
- [小批量报价示例](lot-cost.md)记录渠道、时点、计费口径和有效范围。实际库存、价格和装配分类按本次采购渠道复核。

### 编辑和制造操作

以下为本次查阅的操作依据，具体行为仍需核对当前客户端：

- [原理图设计规则](https://prodocs.lceda.cn/cn/schematic/design-pcb-design-rule/)、[封装管理器](https://prodocs.lceda.cn/cn/schematic/tools-footprint-manager/)、[更新 PCB](https://prodocs.lceda.cn/cn/schematic/design-update-convert-schematic-to-pcb/)：规则传递、映射和变更同步。
- [层管理器](https://prodocs.lceda.cn/cn/pcb/tools-layer-manager/)、[PCB 规则](https://prodocs.lceda.cn/cn/pcb/design-design-rule/)、[铺铜管理器](https://prodocs.lceda.cn/cn/pcb/tools-copper-manager/)：层叠记录、规则与铜重建。
- [PCB DRC](https://prodocs.lceda.cn/cn/pcb/design-check-drc/)、[Gerber 导出](https://prodocs.lceda.cn/cn/pcb/export-pcb-fabrication-file-gerber/)、[BOM 与价格](https://prodocs.lceda.cn/cn/schematic/bom-preview-and-price/)：检查覆盖、最终包及报价条件。

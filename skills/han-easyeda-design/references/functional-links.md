# 从器件用途到实际走线

先明确电路中的服务对象。例如 U1 的多个电源端即使接同名网络，去耦电容服务的引脚和回流位置也可能不同。把有依据的引脚对、位置要求和试布目标交给程序。没有明确限值时可只记录距离，保留工程判断。

## 试布与查看

在技能根目录执行。第一条只在内存试布，第二条向新文件输出本地交互图。两条命令都不启动编辑器。

```powershell
python -B scripts/run_design.py assets/stm32-intent.json --auto-config assets/stm32-config.json --goals assets/stm32-goals.json
python -B scripts/preview_links.py assets/stm32-intent.json assets/stm32-config.json --goals assets/stm32-goals.json --out paths.html
```

查看 [STM32 示例](../assets/stm32-goals.json)。引脚、供电和复位参照 [ST DS9773 Rev 5 图 9、13、22](https://www.st.com/resource/en/datasheet/stm32f030f4.pdf#page=67) 及 [AN4325 Rev 2 表 5、6](https://www.st.com/resource/en/application_note/an4325-getting-started-with-stm32f030xx-and-stm32f070xx-series-hardware-development-stmicroelectronics.pdf#page=22)。距离上限、候选范围和权重是本例的布局选择，不能当作原厂限值。

在实际任务中将同一结构写入意图顶层 `goals`，或用 `--goals` 引入文件，二选一。只需核查已有计划的引脚关系时，省略 `search`。适用于当前自动布局支持的双层、四层板外层显式走线。

| 字段 | 填写与检查 |
|---|---|
| `source`、`links` | 记录资料版本和项目选择依据。每行包含用途 `role`、网络 `net` 和不同器件的两个 `pins`。两端必须都在该网的 `required` 中。禁止同一对引脚重复计权。 |
| `near_weight`、`max_center_mil` | 前者调整摆放偏好，后者限制焊盘中心直线距离。若配置已有同一引脚对，权重须一致，距离取更严的上限。 |
| `layer`、`max_trace_mil` | 显式走线指定顶层 1 或底层 2，可另设中心线长度上限。超过上限会尝试剩余布线顺序和已配置备用网格。只要求直线距离时省略层号。 |
| `path_weight` | 搜索时至少有一项声明正权重并指定层。未指定权重的路径依然检查硬约束。 |
| `search.rotate` | 逐一固定所列可动器件的允许角度并重排。固定件禁止参与。 |
| `search.earlier` | 每对按 `[要提前的位号, 参照位号]` 填写。两者均须属于原 `placement.order`，并且确实能提前。 |

## 怎样读比较结果

1. 按基线与单项变动分别完整试布。相同布局只算一次。检查 `prediction_only.candidates` 里不可行的原因、每条路径和其他约束。可行候选按带权路径长度之和、过孔数、全板线长、段数依次择优。搜索只覆盖列出的变动，未穷举组合。某条线绝不能变长时单独给出有依据的硬上限。
2. 对照 `selected`、`moved_refs` 和 `by_net` 检查受影响的其他器件和网络。提前一个位号可能使后续多个器件移动。绝对丝印坐标不会跟随，查 `review_designators` 和 `review_labels`。涉及按键、接口或外壳时核定相对位置与装配空间。
3. [对比图](../scripts/preview_links.py)要求基线和选中方案都可试布。点击器件用途可切换同尺度视图。高亮线宽便于辨识，焊盘只画包络。图中不提供真实铜皮、阻焊、精确外形或 DRC 结论。若某一版试布失败，直接看该候选的报错。
4. 经授权执行[自动绘制](automatic-pcb.md)时沿用同一组输入。需调整丝印时用 `--until layout` 停在回读布局处，在续跑用的计划中修正标记。手动分阶段可先用 `plan_board.py intent.json config.json --goals goals.json --trial --out placed.json`。真实布线使用该次归档的 `plan.json` 和 `layout.json`，不能再换引脚约束或使用预测焊盘。
5. 对照 `prediction.json` 里的预测与 `auto-routing.json` 里的实读焊盘重布结果。写铜前 `copper-preflight.json` 复查同一批引脚，导出时用 `draw.json` 的已核对线段和焊盘重算到 `manifest.json` 的 `links`。保存工程与 Gerber 匹配、铺铜和回流另查。若没有 `goals`，这些阶段不生成引脚对报告。

## 计长边界

[计长脚本](../scripts/functional_links.py)按网络和层拆分交点、T 形分支与重叠线。以焊盘中心在走线上的就近投影为端点，投影必须落在摆放时记录的焊盘包络中央区域，沿两个方向的容许偏移均小于该方向尺寸的四分之一。这一筛查沿用寻路器的落点范围。用最短路径算法求同层连通中心线长度。直线跨过焊盘、在盘内多插折点或接入支线均按同一口径计长。

经铺铜、过孔、跨层或仅靠焊盘本体接通的路径可能无法这样计长。此时报告未找到可验证的单层路径，另按实际铜形检查，不能由此判定开路。地回路、并联电流分配、环路面积、阻抗、温升和 EMC 均需独立复核。

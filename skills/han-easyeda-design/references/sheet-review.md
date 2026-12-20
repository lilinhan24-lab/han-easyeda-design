# 单页原理图的图面复查

初稿先按功能块安排主信号流、供电与返回、控制和调试接口。对必须沿图追踪的反馈、滤波或驱动路径，优先让读者看清起点、分支和终点。跨区连接可用网名，分支锚点与关键测试节点要保留。若临近器件互相遮挡，先调整符号位置和方向，再局部重排折线。

## 只读几何检查

在技能根目录运行[图面检查脚本](../scripts/sheet_review.py)。第一个命令只检查已有明确坐标的线段。第二个命令中 `$run` 是同一次绘图留存的回执目录。两者均向终端输出 JSON，不启动编辑器或修改文件。

```powershell
python -B scripts/sheet_review.py assets/stm32-intent.json
python -B scripts/sheet_review.py "$run/plan.json" --inspect "$run/inspect.json"
# 同一版原生工程包与图页 UUID 已知时，可额外复查已保存的导线
python -B scripts/sheet_review.py "$run/plan.json" --inspect "$run/inspect.json" --archive "$run/board.epro2"
```

1. 确认计划和回执属于同一工程、图页与修订，先核对回执和摘要。若回执含 `refs`，程序会对比位号集合。位号相同仍不足以证明图页身份。
2. `summary.checked_segments` 是可分析的正交线段数。`unresolved_segments` 表示缺少端点坐标，`missing_pins` 给出未解析的引脚。程序不会用元件中心代替引脚，也不会跨过未解析节点拼接导线。`invalid_segments` 另列零长或斜向段。查看 `unchecked` 了解未覆盖项。
3. `findings` 中的 `wire`、`segment` 从 0 编号，定位到计划中的导线及相邻两个点。通过 `point` 或 `span` 找到问题区域，`other` 指向另一段。使用原理图画布坐标，Y 向上。与板图 mil 或归档源文件的坐标要分别处理。

## 逐类处理

| 报告类型 | 处理方法 |
|---|---|
| `foreign_crossing` | 异网导线在各自中段十字交叉。检查图面是否易于误读。无需为了清零强行绕线。 |
| `foreign_junction`、`foreign_overlap` | 异网端点落在另一段、两端点重合或共线重叠。优先核查并网风险。检查网名与实际导出网表，保留[写线前检查](../scripts/cli/schematic.js)。 |
| `foreign_pin`、`nc_pin` | 即使没有交叉线，导线也可能触碰其他网或明确禁接的引脚。按 `pin` 和 `point` 定位，核对编号、坐标和网络规则。未声明归属的引脚不能据此判断。 |
| `same_net_crossing` | 同网两个中段相交。如这里应是分支，核对引脚、端点、实际线组和结点显示。 |
| `backtrack`、`repeated_trace` | 相邻段沿原路折返，或同网其他线段有正长度的重复覆盖。确认有无分支或位于导线上的连接点，再消除多余路径。 |
| `collinear_vertex` | 同一条折线沿一个方向继续，已知端点、支线、引脚及被其他线命中的顶点均已剔除。核对用户标注和未读取的锚点后再决定是否简化。 |
| `outside_view` | 有端点超出计划导出区域。检查 `sch.png` 是否裁切，必要时调整 `view` 后重新导出。 |
| `through_body` | 线段进入其他符号的已确认本体框内部。放大核对真实外形。贴边和只接触角点不会触发。 |
| `diagonal`、`zero_length` | 检查实际引脚坐标、旋转和镜像，再修正正交段。 |

[嘉立创 SCH_PrimitiveWire 的连通规则](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivewire.html)区分端点落线和中段交叉。结点圆点由编辑器生成。创建方式和线段拆分会影响显示，不能单凭圆点或几何交叉判定连通。可按[导线与网络操作](https://prodocs.lceda.cn/cn/schematic/place-wire/index.html)在软件中高亮目标网络，再核对[原理图网表和覆盖范围](schematic-checks.md)。

## 证据范围

`--archive` 只处理单一 EPRU 的原生归档，按 `inspect.overlap.pageUuid` 定位 SCH_PAGE，读取带 NET 属性的线组，转换 Y 方向。按网络和水平或垂直坐标合并区间，复核几何覆盖。线组数可因拆并发生变化。覆盖一致不能发现重叠次数差异、文本遮挡或错误的电气意图，继续查独立规则和网表。

未进编辑器时，可用[查库回执与交互预览](library-selection.md)补齐引脚与符号本体。主执行器在检查原理图时另存 `sheet-review.json`，其中引脚来自画布，`body_box_source` 表示是否配有库几何预测的本体框。

原生 `inspect.json` 通常有 `pins` 与元件间重叠报告。仅有元件锚点或重叠计数时无法判断导线是否遮挡器件。若另有同一状态下已变换到画布坐标的符号本体矩形，可在独立只读分析副本中附加 `body_boxes`，按位号给 `[minX,minY,maxX,maxY]`。不要改写保存的原始回执，不要使用带引脚及文字的外框、PCB 封装框或人工猜测值。没有本体框的位号列在 `missing_body_boxes`。

脚本重建的是计划路径和读回引脚的组合。编辑器保存时可能合并共线段、改变分段方式。回到[原理图三轮审核](schematic-review.md)，独立检查线段回读、图页渲染、文字与网标遮挡、DRC 及端点归属。命令成功表示报告生成，不能据此放行电路。

STM32 示例含 58 条导线、75 段。单独读计划时仅 12 段已有完整坐标，配套的历史 `design/inspect.json` 可补齐其余 63 段。3V3、GND 主干上共 5 个共线分支顶点均保留。该回执没有独立的本体框。用[测试](../tests/test_sheet_review.py)可复核交叉、重叠、折返、缺引脚和本体框边界等情况。

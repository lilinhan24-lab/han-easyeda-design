# CLI 绘制前与保存后的核对

以下命令从 Skill 根目录执行，文件为对应阶段的真实导出。按工程涉及的对象选择。使用只读脚本时，退出码 0 只说明列出的范围相符，1 表示差异或待复核，2 表示输入无效或不受支持。保留失败时的原始证据。

## 画布、录屏与中断

- 先确认目标工程所在模式、工作区和用户可见窗口。用户在全在线模式打开了目标工程时，优先复用该会话中的授权副本。临时离线试算和本地文件不能代表全在线工程已更新。若只能在另一模式打开，说明工程位置和原因，保留未保存的工作，不擅自切换模式、上传或覆盖云端工程。交付时将正确副本的 PCB 放到前台并适配整板视图，复核文档 ID 和实际画面。无法观察前台时只说明已核对到的状态。

- 用户要求录屏时，先核对录制源指向哪个客户端窗口、CLI 会话对应的工程和当前图页。会话可操作、画布可见、录制源已捕获是三件事。若另开的专用窗口未被捕获，优先在目标空闲窗口用定向 CLI 打开已获授权的同一工程，不为录像重复建板。原窗口有未保存工作时保留它。不要绕过单页执行器的空白会话限制。
- 按功能小批量执行，展示真实放件、网络引出、布局调整、布线和复检。在写入前把相应图页和区域置于视野内，按本机签名调用 `zoomToRegion`、`zoomToAllPrimitives` 或网络高亮。每批完成后读回、保存并展示有变化的画面。说明关键选择，长计算前后各给一条必要信息。录制源只含 EDA 和聊天时，不把另开资料、BOM 或终端算成已录到。未经要求不改录制软件、不用演示画面代替绘制。
- 需要展示时，在正式长录前用一次可见的平移、放大、切到 3D 再返回，分别记时间。以整板、局部焊盘和整板恢复为对照，先确认固定裁剪框内看得见关键动作。用当前客户端支持的 `getCurrentRenderedAreaImage(tabId)` 或窗口截图比对画布。4.1.128 的一次测试里缩放值改变而 PCB 画面没变。先检查活动文档、选中的窗口和缩放参数单位，不能从 API 返回值判定画面已更新。
- 画布变、录像不变时查捕获源和裁剪区。画布也没变时核对目标会话和标签。若需重开，先确认允许重开、修改已保存且没有其他未完成编辑。只重开目标 PCB，核对工程与 PCB UUID，重新取 tabId，等画布可见后复测。没有保存依据时保留原窗口，不强退或覆盖。
- 有实际录像且需要检查时，用[回放筛查](../scripts/check_capture.py)指定绘图区内的相对坐标和预期动作时段。例如下列参数用于某次右侧 60% 的分屏，只截取右侧绘图内容。每次按真实画面选区域，避开聊天、工具栏和计时器。静止讲解不设为动作时段。

```powershell
python -B scripts/check_capture.py clip.mp4 --roi 0.45 0.22 0.95 0.78 --window 3 11 --window 12 14 --window 15 17
```

  使用本机 FFmpeg 或 imageio-ffmpeg，也可指定 `--ffmpeg`。左、上、右、下以左上角为原点，从 0 到 1。每个窗口 1 至 60 秒。每秒抽 4 帧，取 128×72 灰度图和首帧、前帧的变化，默认至少 1% 像素灰度差达 16 才提示有变化。`--threshold` 可调变化占比。退出码 1 表示某个时段样本不足或没检测到明显变化，2 为输入或解码问题。弹窗也会触发变化，小范围布线可能低于阈值，仍须回放核对板框、画面清晰度、预览内容和切回是否正确。

- 发送后超时不能判为未执行。先查是否有请求仍在执行，记下最后一批的会话、工程、图页和预期变化。保持单写入者。将 [project.js](../scripts/cli/project.js) 和 [schematic.js](../scripts/cli/schematic.js) 与以下调用放在同一次只读 `invoke --code-file -` 中，传入本批真实标识。不要把超时前的写入代码拼进去。

```js
return await sheetProgress(eda, ids)
```

- `ids` 包括 project、board、schematic、page、pcb。该函数只查当前页，不切页。它核对归属和同步，返回器件 ID、位号、姿态、真实引脚坐标及导线。若旧请求尚未结束或快照在变化，先等其收敛。比对回执与意图，特别注意已创建但未改为目标位号的对象，还要按库件身份和位置排重。只有确认未执行的对象才定向补做。保存重开后复查图页、网表和 DRC。不把失败批次当作 `--resume-layout`。

## 原理图和跨页

1. 读实际电气网格的步距和原点。单页计划可在顶层传 `"sch_grid":{"step":5,"origin":[0,0]}`，数字只是例子，单位为原理图编辑器坐标。多页分别按其设置核对。先验算器件锚点、导线端点及显式折点，再按放置后真实引脚位置核查。标注排版独立处理。禁止逐点取整造成断线、短接或新的 T 接。修正锚点后从真实引脚重新算线。
2. 扫描 [check_sch_grid.py](../scripts/check_sch_grid.py) 时，同一命令只传网格相同的图页。`--drc` 传同版本同范围的原理图 DRC 列表，可省略。它按图页 UUID 和图元 ID 对照 NETOBJECTONGRID，按所属 WIRE 合并 LINE。原生文件使用其存储坐标，非零原点注意坐标轴方向。默认检查组件锚点与导线端点。加 `--pin-readback sheets.json` 可用 `sheetProgress` 或 `inspectSheetSet` 的读回核引脚，详见[图页和引脚覆盖范围](schematic-checks.md)。未覆盖图元仍查原生 DRC。

```powershell
python -B scripts/check_sch_grid.py p1.esch p2.esch --step 5 --origin 0 0 --drc sch-drc.json
python -B scripts/check_sch_grid.py board.epro2 --step 5
```

3. 本机 4.1.128 的内置帮助说明 `sch_PrimitiveComponent.getAll('part',true)` 只覆盖已加载页。要逐页点验时，在同一次定向 CLI 调用中载入上述两个 JS 文件，传入工程及板树的完整 `ids.pages` 图页 UUID 数组，执行 `return await inspectSheetSet(eda, ids)`。它会依次打开每页、等待就绪、检查文档归属并读取当前页，停在最后一页。图页集合变化或跨页重复位号时停止，遇到多单元符号需单独映射。它不写文档，不替代原生 DRC、NC 标记和网表检查。
4. 一个工程里的多页分别记录板、原理图、图页 UUID 及各页位号与空脚。按图页核对实际器件清单、引脚、NC 标志、网络和可读性，再导出整板的双侧网表。独立标签必须连接到真实引脚，跨页端口应同时核对名称、作用域和最终端点。相同局部图元 ID 不代表同一对象。
5. [check_roles.py](../scripts/check_roles.py) 的清单模式可在角色表尚未备齐时核对源文件、双侧网表和页分布。板树可另传 `--boards boards.json`，未核板树时另查同批证据。成功也不等于引脚、装配和器件作用审核完成，继续执行[双网表比对](transfer-checks.md)、[器件作用检查](role-coverage.md)及独立网络预期核对。

```powershell
python -B scripts/check_roles.py --project board.epro2 --sch sch-netlist.json --pcb pcb-netlist.json --inventory-only
```

## 选库、试布局和焊接

- 关键连接器按实际配合件和厂家推荐图建立目标。同一个订货号和封装名也要核一脚、坐标、焊盘尺寸、定位孔、接触面和装配高度。遇到不同先说明证据，只在授权的项目私有封装上修正，重新核对库件和板上绑定。
- [check_land_pattern.py](../scripts/check_land_pattern.py) 适用于顶面、唯一编号、无孔、无偏移、无特殊层的普通矩形 SMD 焊盘。目标 JSON 写齐所有焊盘，以未旋转封装局部坐标和 mil 为单位。每脚结构示例为 `{"1":{"centerX":0,"centerY":10,"defaultPad":{"padType":"RECT","width":12,"height":50},"padAngle":0,"topSolderExpansion":2,"topPasteExpansion":-1}}`。角度默认 0 度。两个扩展量只比较明确给出的字段。默认值、显式零和负扩展不可混用。容差只覆盖已知文件舍入精度。

```powershell
python -B scripts/check_land_pattern.py candidate.efoo --expected lands.json --tol-mil 0.0001
python -B scripts/check_land_pattern.py board.epro2 --ref J1 --expected lands.json --tol-mil 0.0001
```

- 铜盘、阻焊、钢网三个结果分开报告。文件字段不能证明实际开口，另外按焊盘坐标核对导出的铜、GTS/GBS 与 GTP/GBP。存在辅助钢网时标明替代范围和原包差异，不把替代稿与原层叠用。
- **布线前先看方向**。端子看进线面和拧螺丝方向，排线座看触点面、排线出口及翻盖，线缆看插头外壳和弯曲空间。核对 1 脚和正负极丝印。在真实 3D 侧视或机械图核过后再锁位。无模型时用尺寸包络或配合件验证，缺失项留待核。
- [auto_place.py](../scripts/auto_place.py) 支持给 `placement.edge_ports` 按位号指定方向。示例 `{"J1":{"edge":"right","outward":[0,-1],"opening":[0,-140],"max_inset":45}}`。outward 是封装零旋转时的轴向外指单位向量，opening 是开口相对于锚点的局部坐标，max_inset 是允许开口内缩量，长度用 mil，正 Y 向上。按实际封装、边界和配合要求给值，未确认时不猜。限矩形板、顶面及 90° 倍数旋转。只检查指定开口的方向及内缩，不能验证可插拔。
- 生成计划时配置写入 `pcb.edge_ports`。手写计划可直接指定该字段。核对预排和实际回读，定向流程可用 `check_edge_ports(outline, placements, edge_ports)`。更改方向后，重读引脚、复查邻近走线、电源极性、丝印、铺铜、3D 与最终输出。

## 物理叠层和重建复核

- 核对板厂目标后，保留该 PCB 对应的原生目标 `.epcb`。在关键线设计前试存、重开一次，最终导出后再复核。不使用默认层名、可见铜层数或零 DRC 推断物理叠层。切勿从待测导出包反向生成目标。
- [check_stackup.py](../scripts/check_stackup.py) 对比同一 PCB 的启用铜层及介质记录。层数指定 2 或 4，推荐用 `--pcb-id` 绑定 PCB 文档 UUID。接收独立的重开快照和导出工程。不比较阻焊、钢网、丝印或实物阻抗。

```powershell
python -B scripts/check_stackup.py --target target.epcb --saved reopened.epcb --layers 4
python -B scripts/check_stackup.py --target target.epcb --saved board.epro2 --layers 4
```

- 分别核实启用铜层、物理材料及厚度、差分规则、线宽线距、实际参考铜和 Gerber。差异应说明影响，保留原包。离线修订副本须独立标识，未导入重开时只能说明离线结果。
- [check_build.py](../scripts/check_build.py) 按网络、层、线宽分组。出现分段或舍入差异时查看 `route_comparison.draw/saved.event_deltas` 的原始长度、重合长度和等价性证据。新增分点无法唯一还原、缺线、多线、宽度或层变化时保留差异。重新铺铜后必须取得同批实时回执并检查实际铜面，线段等价不消除填充计数待核。

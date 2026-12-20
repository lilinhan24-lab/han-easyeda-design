# 局部参考铜投影筛查

## 从嘉立创导出包直接复查

新板执行器在导出阶段调用 [check_build.py](../scripts/check_build.py)。历史包按[复读命令](cli-design.md)运行。查看 `build-check.json` 或命令的 JSON 输出。

1. `archive_checks` 列出用现有 SHA256.json 或 manifest.json 比对过的工程、Gerber 和 PCB DRC 文件。空表表示无清单。哈希用于发现混版，不证明来源真实。对多板指定的外部共享工程，另外核对共享包版本。
2. `gerber.pour_check.layers` 列出 GTL、GBL 和四层板 G1、G2 的实填轮廓数、内外环总数、面积、源边界顶点最大偏差和过孔中心落点数。全直线轮廓还双向检查边界，含圆弧时只核端点与环数，不能推断弧段完全一致，`track_match` 核对已保存工程与 Gerber 直线中心线和线宽。允许同一直线分段、合并、反向。过孔中心落在投影中仍需核实孔壁、环宽、热焊盘和实际电气连接。
3. `reference_policy` 给出筛查来源。新计划用 `pcb.reference_check`。旧计划可显式传 `--routing-config`，或识别目录中唯一同前缀的 `*-config.json` 和 `*-intent.json`。旧配置缺端孔范围时保留全部缺口并待核，禁止为了清零任意放宽。
4. 对全程在顶层且不经过信号过孔的指定路径，用紧邻单一参考网筛查。双层取 GBL，普通四层正片取 G1，确认计划、保存图层类型和导出文件一致。检查线宽和附加余量的投影，并要求同一块参考铜内有同网过孔或通孔中心。对照 `protected_paths` 中的路径下标（从 0 开始）、网络、原始缺口面积、单列端孔、残余面积和毫米范围定位。只有这条路径的端点落在同网镀通孔焊盘包络内，孔洞封闭且在配置范围内，且没有其它通孔中心或过孔中心落入该洞，才能将此处单列。脚本不推断该处电气性能。
5. 缺口记录提供毫米范围、最近的可识别镀通孔 `nearest_pth` 和过孔 `nearest_via`，用于定位，不据此认定原因。`geometry_status=match`、`reference_check=screened` 且覆盖本次全部选定路径时，可报告通过所选几何筛查。四层仍要核对实际介质、层序和电气回流，`manual_checks` 保留对应项，总体 `status=review`。`not_requested` 没有执行。遇到 `review`、`unverified`、`manual` 或 `different`，按具体问题核查文件和板层，必要时使用下方逐段检查。

[区域解析器](../scripts/gerber_regions.py)按 [Ucamco Gerber 规范 §4.10](https://www.ucamco.com/files/downloads/file_en/554/gerber-layer-format-specification-revision-2026-05_en.pdf#page=96)和本机导出样本处理正片毫米、绝对 X45Y45、Copper 分区内的闭合直线轮廓与原路返回的切入孔。Track 分区只支持圆形光圈直线。区域面积不合并描边、热焊盘辐条、焊盘和钻孔。不同原点、负片、圆弧区域、无法归属的铜区以及四层换参考需要独立查验。不得据此声称整套 CAM 等价或 EMI 达标。

### 导出逐段复查输入

若需要按实际线宽独立查看路径，在原 `check_build.py` 命令后附 `--reference-input` 和新文件名。示例沿用 [CLI 复读变量](cli-design.md)。

```powershell
python -B scripts/check_build.py $out --ids $ids --layout $final --draw "$out/draw.json" --reference-input "$out/projection.json"
python -B scripts/check_reference.py "$out/projection.json"
```

[转换脚本](../scripts/reference_input.py)使用同批正片实铜，保留内孔、网络、路径下标、实线宽、原检查条件与哈希。它要求可识别的图层标识、已核实的走线和显式保护网。输出路径不能已存在。先看原报告及本次文件是否成功写出，避免误读旧文件。四层人工复核或已有投影缺口可能让第一条命令返回 1，导出文件不改变原判定。

逐段复查使用实际线宽，不代入 `return_margin`，不豁免接插件端孔，不填入未经电气确认的锚点。因此结果可能不同。负片 `PLANE`、参考网混合、非标准层序或换层须另备证据。双层两面均需实填。四层未规划铺铜的正片层仍核对文件、走线或焊盘闪光，不能用空文件顶替。

## 其它层叠、分网和换参考

在技能根目录运行 `python -B scripts/check_reference.py input.json`，依赖 Shapely 2.x。脚本只读外部 JSON。先按[公共流程](pcb-workflow.md)重建铜，以同一修订、同一原点和方向导出各层实际金属区域。传入完整外环与内孔，多个不连通区域各列一项。禁止用未填充轮廓代替实际铜，脚本无法核实数据来源。

以下双层合成例子中，时钟投影穿过参考铜的内孔。把线段改到 `[[1,0.5],[9,0.5]]` 即可对照同一铜区内不跨孔的路径。

```json
{
  "unit":"mm", "filled":true, "layers":["L1","L2"],
  "copper":[{"layer":"L2","net":"GND","polygon":[[0,0],[10,0],[10,4],[0,4]],
             "holes":[[[4,1],[6,1],[6,3],[4,3]]]}],
  "anchors":[{"layer":"L2","net":"GND","point":[1,1]}],
  "paths":[{"id":"CLK","segments":[
    {"layer":"L1","ref_layer":"L2","ref_net":"GND","width":0.2,"points":[[1,2],[9,2]]}
  ]}]
}
```

## 输入和证据

- 双层或四层逐段指定走线层、预期参考层、参考网和线宽。按走线顺序给中心线折点，换层、换参考或变宽处分段，连续段首尾坐标须一致。每条连续路径单列，孔洞为空也要提供 `holes: []`。脚本不推断哪一层主导回流。
- 可选的 `anchors` 是已独立核过的参考连接点。例如从本版工程核对参考脚后，取该层相连焊盘或铜区内部的一点，记录位号、焊盘和坐标来源。避开钻孔、反焊盘、轮廓边界和异网重叠区。缺少可靠依据时省略，不能因为某块铜面积大就指定它为参考。锚点必须严格落在声明层、网的唯一铜区内。
- 同层同网先合并，再按半线宽生成圆头投影。只在投影与目标铜的交集内检查其他网络正面积重叠。未提供异网铜时，不能据此排除异网冲突。不同层的平面重叠不算冲突。

## 结果如何复核

| 输出 | 处理 |
|---|---|
| `missing_reference`、`projection_gap` | 缺对应层网，或线宽投影露出。按段序号、面积、包围框及中心线露出长度定位。即使中心线露出为零，边缘仍可能跨孔。 |
| `reference_overlap` | 本段投影内同层异网铜重叠。按 `overlaps` 中的网络、面积和包围框核查填充、孔洞、网名映射和实际连接。若同时跨缝，保留 `projection_gap` 及重叠明细。 |
| `review_island` | 投影虽全覆盖，但同层同网有多个分离铜区，本段没有对应的已知锚点。核查该区通向参考脚的铜桥、焊盘、过孔及其他层。跨层连接可能有效，不能直接判断路。 |
| `projection_covered` | 仅表示所给几何在本段未触发以上问题。全覆盖段另列 `component_count`、`same_layer_anchor` 和从 0 开始的 `anchor_indices`。 |
| `review_return` | 路径换层、换参考层或换参考网。即使两侧均全覆盖且各有锚点，也要单独核查转换位置与返回路径。 |

`same_layer_anchor` 为 `not_supplied` 表示该层网无锚点，`different_component` 表示锚点仅在其他铜区，`same_component` 表示至少一个锚点与投影在同一铜区。多锚点是备选证据，不能据此推断所有锚点互通。只有一片铜且无锚点时仍可得到几何覆盖结论，电气连接待核。

退出码 0 表示本次筛查没有提示，1 表示有待核项，2 表示输入错误，如重复 JSON 键或锚点落在孔内。圆弧离散化和端部近似可能影响贴边结果。共面返回、绕行、细颈、过孔、阻抗和 EMI 另审。用 `python -B tests/test_reference.py` 运行合成测试。

## 改线前后对比

移动走线、过孔或器件后，按相同规则重建两版实铜并复查全部关键网。用[只读对比](../scripts/compare_reference.py)比较同格式的两份报告。`--expect` 可重复，补查两版都没列出的预期网络或路径，不过滤其他项。

```powershell
python -B scripts/compare_reference.py cam-before.json cam-report.json --expect MISO --expect SCLK
python -B scripts/compare_reference.py before-segments.json after-segments.json
```

- 双层 CAM 报告须有相同的 PCB 标识、毫米单位和 `scope`，各层实铺网唯一。按 `projection[网名].paths[走线层]` 中的参考层和参考网配对，默认比较含地焊盘等的钻前 `gnd_predrill`，仅看铺铜区时两版同用 `--basis g36`。两种口径分开报告。
- 第二条读取 `check_reference.py` 输出，按路径 ID、段号、走线层、参考层和参考网配对。该格式缺板号和端点，先人工确认同板、路径 ID 含义和分段一致。段数变化、单边出现或证据不足列入 `not_compared`，缺失不补零。
- `delta` 为改后减改前。分别看全线宽缺口面积和中心线露出长度，正值表示增大，一增一减标 `mixed`。CAM 须同时看 `centre_gap_fraction`，走线缩短时绝对缺口减小仍可能整段无参考。退出码 1 表示仍有缺口、漏项或待核项，2 表示输入错误。退出码 0 仅涉及本次投影对比。用 `python -B tests/test_compare_reference.py` 复测。

# 第三轮的装配变体核对

用于核对已有的单板 BOM 和坐标表（CPL）。先依据批准的变体、原理图、原厂装配表及工艺分工建立独立预期，确认板号、版本和装配面。未拿到实际导出时，只做装配意图预审。不能从待查的两张表生成预期再互证。

## 预期格式

```json
{
  "scope": "样板 A，单板用量，CPL 只列本次贴装工序",
  "source": "装配方案 A1 第 2 页与贴片工序单第 3 项",
  "groups": [
    {"refs": ["R1", "R3"], "include": "both"},
    {"refs": ["J1"], "include": "bom"},
    {"refs": ["R2"], "include": "dnp"},
    {"refs": ["MH1"], "include": "mechanical"}
  ]
}
```

逐一列出位号，每个位号仅出现一次。`both` 进入两张表，`bom` 只采购，`cpl` 只进入这份坐标表，`dnp` 指本版不装且两表均应排除，`mechanical` 指两表均应排除的机械对象。需要采购的紧固件按实际工艺列入预期。带 DNP 行的全量物料库、拼板总用量和生产工单须先明确口径，不能直接按这个定义验收。

含 BOM 的组可填 `manufacturer`、`mpn`，分别与导出的 `Manufacturer`、`Manufacturer Part` 精确对照。不同厂牌或不同料号分组。未填的预期字段只查导出是否缺值，不能据此判定所选料号正确。空白列或缺列会列入待查，非空占位符、替代料及别名另核。

## 运行与判读

从技能根目录运行[只读脚本](../scripts/check_assembly.py)，Python 3.10+ 标准库即可。以下为[原厂案例计划](../tests/rp2040-assembly.json)的回归命令，`$batch` 指同批归档目录。

```powershell
python -B scripts/check_assembly.py --plan tests/rp2040-assembly.json --bom "$batch/final-bom.csv" --cpl "$batch/final-cpl.csv"
python -B scripts/check_assembly.py --plan tests/rp2040-assembly.json --bom "$batch/checked-bom.csv" --cpl "$batch/final-filtered-cpl.csv" --project "$batch/final-board.epro2"
python -B tests/test_assembly.py --recheck $batch
```

- 支持 UTF-8、带字节序标记的 UTF-16，逗号或制表符分隔。表头区分大小写。BOM 需 `Designator` 和 `Quantity`，合并行位号以逗号分隔，CSV 中按规则加引号。单板数量须为整数。CPL 需 `Designator`、`Mid X`、`Mid Y`，每行一个位号。范围缩写、带倍率的数量、异名表头等另作明确映射。
- 缺件、多件、重复、数量不符或已指定的厂牌料号冲突为 `fail`。缺厂牌料号、双表同列 `Value` 或 `Footprint` 的文本差异列入 `review`。缺列在 `missing_comparison_columns` 汇总，该字段未核。行号为记录结束的物理行，从 1 起。重复行先消除歧义再复查字段。
- 两表如含 `DNP` 或 `Mounted`，识别 `1/0`、`Y/N`、`Yes/No`、`True/False` 及本列名，不区分大小写。`DNP=Yes` 与 `Mounted=No` 均指不装。标志矛盾或应贴装却标为不装，判为失败。只采购的器件标为不装、标志为空或语义不明，列入待核。缺列时所用依据仅为预期与表内位号，`mount_columns` 列明实际识别的表头。工程内部变体开关另核。
- 退出码 0 表示当前范围内 `pass`，1 为 `fail` 或仅有待核项的 `pending`，2 为输入错误。报告附输入文件 SHA-256，使用前另确认同批、版本和装配方案。工具不改原件。制造放行另按[制造交付](eda-execution.md)复核。

## 贴装面、角度与坐标

提供同批 `--project board.epro2` 后，脚本在 PCB 中按位号定位器件，要求唯一位号和 Unique ID。多板工程再传 `--pcb-id` 指定目标 PCB 文档 UUID。未传工程时仅核清单、标志与字段格式，`placement.requested` 为 `false`。

- 核对嘉立创原生单板 CPL 的 `Layer`（T/Top、B/Bottom）、`Rotation`（度）、`Ref X`、`Ref Y`。缺列待核。按同一原点和轴向比较器件锚点与工程坐标，接受 mm、mil 后缀。无后缀时按已知导出设置补 `--unit mm` 或 `--unit mil`。默认每轴 `--tol-mm 0.0005` 用于三位小数毫米的舍入，其他精度按导出依据调整。
- 面别错、锚点超差、顶面旋转不符或数值无效时追查导出。顶面角度按 360° 周期比较，绝对值超过 360° 另列待核。底面镜像和旋转约定未用实板导出校准，底面件保留 `bottom_transform_unverified`。转原点、拼板、改零位后的工厂文件先明确变换，不能直接套本坐标系。
- `Mid X/Y` 只检查是否为有限坐标，贴装中心可偏离 `Ref X/Y`。提供工程且单位明确时，`placement.mid_ref_offsets` 单列两种坐标相差超过舍入阈值的轴以供复核，偏移本身不判错。对连接器、异形件、偏心件和有极性的器件，逐件对照原厂方向与吸取要求、装配图、工厂预览，另核一脚、面别、镜像、零位和吸取点。

## 封装绑定与结果边界

[封装检查](../scripts/check_land_pattern.py)可直接使用 `board.epro2 --ref J1`，多板加 `--pcb-id`。只读所选 PCB 及绑定的 FOOTPRINT，允许原理图有同位号多单元。目标规格、容差和适用焊盘类型见[封装预检](cli-preflight.md)。省略 `padAngle` 的焊盘按局部 0° 比较并列入 `angle_defaulted_zero`。显式空值或异常值仍待核。局部焊盘方向、板上器件旋转、工厂贴装零位分别验证。此项不核原理图与 PCB 同步。

原厂 R3/S1 的样例以 29 个装件坐标为审查对象，包含手工件。原始 CPL 多出 R2 和四个机械孔，原始 BOM 有 13 行缺厂牌与料号。另存的审查副本在上述范围内匹配。J1 的吸取点、J1 与 U3 的 SMD 标志和工程内 R2 变体状态仍需独立确认。

# RP2040 Minimal R3/S1 转换回归

另有 4.1.128 重测结果。见[验收记录](../references/acceptance-cases.md)。该版样本文件末尾有空 CONFIG/META，脚本仅允许跳过这一类非几何元数据。规则校验读取 PCB/RULE、选择器与同版导出的配置。仍拒绝带删除增量的设计图元。

适用范围为 Raspberry Pi Minimal-KiCAD R3/S1 双层板及它的嘉立创 4.1.x 转换副本。脚本只读原生工程、指定的完整 `.epro2` 与配套证据，向标准输出写 UTF-8 文本或 JSON。它不会调用编辑器、操作工程或生成制造文件。

## 运行

需要 Python 3.10 或更高版本以及 Shapely 2.x。本机实测环境为 Python 3.12.4、Shapely 2.1.2。从技能根目录运行以下 PowerShell 命令。归档未随技能分发。将示例中的相对路径换成持有的外部归档根目录，或直接使用已有的 `HAN_EASYEDA_FIXTURE` 环境变量。

```powershell
$case = if ($env:HAN_EASYEDA_FIXTURE) { $env:HAN_EASYEDA_FIXTURE } else { '../rp2040-official-20261210' }
python -B tests/audit_rp2040_pcb.py --fixture "$case"
$LASTEXITCODE
python -B tests/test_rp2040_pcb.py --fixture "$case" -v
```

两条 PCB 命令均优先采用 `--fixture`，省略时读取 `HAN_EASYEDA_FIXTURE`。两者都未提供时，检查器返回 2，归档测试标为跳过。显式提供错误目录会导致测试报错。原厂 KiCad 源文件不包含历史嘉立创工程及配套证据。

以下示例使用同一外部归档中的 4.1.128 复核批次。检查另一份同源工程时，用本轮保存、重开、重铺后同次导出的文件替换相应路径。

```powershell
$batch = Join-Path $case 'recheck-20261212'
python -B tests/audit_rp2040_pcb.py --fixture "$case" `
  --project "$batch/final-board.epro2" --rules "$batch/final-rules.json" `
  --sch-netlist "$batch/final-sch-netlist.json" --pcb-netlist "$batch/final-pcb-netlist.json" --json
```

- `--fixture` 指向包含 `original/RPI-RP2040-MINIMAL_R3-S1_public` 的目录。三个原生文件名分别以 `.kicad_pcb`、`.kicad_pro` 和 `.kicad_sch` 结尾。
- 省略 `--project` 时读取 `evidence/rp2040-repaired-final.epro2`。只有该包和外部证据与归档 SHA-256 相符时，才自动关联其 `repair-final-*.json`。指定 `--project` 后只使用明确提供的外部证据。新包与历史导出物混用时，若证据与归档逐字节相同则暂记未证实。独立导出的同值数据也可能触发此保守判断，需另外核验来源。
- `--rules` 对应规则配置 JSON，含 `config`。两份网表均采用嘉立创网表 JSON，含 `components`。脚本核对两网表的工程 ID、R2 身份和值，以及包内与导出规则的八个参数。单凭这些字段不能证明所有文件同次导出，需保留实际导出记录。每次输出均列出输入路径和 SHA-256。
- 返回码 `0` 表示所列检查全部通过，`1` 表示有已检出差异，`2` 表示只有未证实项或输入无效。有差异时仍需查看所有 `unknown` 项。判断依据为逐项结果，总数不代表 DRC 条数或独立缺陷数量。

## 归档样本上的复验

2026-12-12 对 2026-12-10 历史包复验，返回码为 `1`。共 18 项通过、25 项有差异、1 项未证实。另运行五项脚本自测，全部通过。自测使用内存中的模拟图元检查判定逻辑，未修改工程文件，未调用软件重铺。

| 归档对象 | 检查结果 |
|---|---|
| MH1–MH4 | 四个 Φ2.75 mm 非金属化钻孔未找到。八处 Φ6 mm 双面禁铺铜约束缺失，每面每孔实存铺铜覆盖约 28.27416 mm²。 |
| 封装 | 215 个电气焊盘按位号、编号、层和坐标匹配。源文件有 17 个直连、3 个禁连。J1.6、J1.7、J1.9、J1.10 及 U3.57 的五个贴片焊盘被额外设为直连。 |
| 规则与几何 | 走线间距规则 0.1016 mm、最小线宽 0.127 mm、默认线宽 0.254 mm 与原生各 0.15 mm 有差异。当前最小异网线间距约 0.150001 mm，最小实际线宽约 0.150000 mm。28 个过孔及 58 组中心线在本例序列化容差内匹配。 |
| 铺铜 | 顶层 +3V3 两个主要内孔避空，U3.42 中心有对应铺铜。两根 USB 走线从连接器到串联电阻的投影均落在底层 GND 内。 |
| USB 与 R2 | 导出 PCB 网表中的网络类和差分对为空。R2 原生为 DNP，导出仍收录 BOM 且缺少明确 DNP 表达，装配状态未证实。 |

## 证据边界

- 从工程包内 `PAD` 读取非金属化圆孔，核对 `REGION` 的禁止铺铜属性。只核双层禁铺铜，尚未核元件、走线、过孔等全部禁布属性。若原生或目标改用其它表达，需检查脚本能否识别并核对实际钻孔表。
- 直接解析归档 `POURED` 中的填充多边形和线宽。中心坐标和线宽允许 0.00001 mm 的序列化误差。圆弧步长至多 0.01 rad，避空边缘向内缩 0.003 mm 后以 0.001 mm² 为面积判定限。仅比较局部投影、所列内孔及同网轮廓，未验证所有铜形、回流路径、连接阻抗或重铺一致性。
- 该版规则 API 使用 mm 与直径，工程包所选字段使用 mil 与半径。核对表中 Track/Track、Track/Via、最小及默认线宽、过孔最小及默认内外径。USB 差分规则可识别直接绑定到差分对的选择器，核对极性及顶层默认线宽和间距。若使用其他选择器、类继承或多个规则叠加，需另核有效约束。R2 的 BOM 收录标记无法单独证明装配变体，仍要核对实际装配输出。
- 正式验收还需要编辑器重开、重铺、检查 DRC 和飞线，复读制造层、钻孔与装配输出，并按用途完成实测。

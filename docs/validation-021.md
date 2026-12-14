# v0.21 · 验证口径、复现与未覆盖项

## 数据来源与资格

[全库审计](../output/v0.21.0/coverage.json) 统计 1068 个不同 MPN、16 个厂商、5271 项带单位属性、1944 个新增设备或电气投影、42 条可查曲线。生产索引不含系列压力集或合成条目。检索到料号不等同于在产、价格有效或具有完整工程模型。

| 来源 | 去重条数 | 证据强度 |
|---|---:|---|
| 历史器件、知识、电气、功率、机械、选件、系统、复用、供应 | 89 | 原文件路径和历史摘要保留，部分只有工程资料或旧快照 |
| 新增电阻 | 963 | [Vishay 20035](https://www.vishay.com/docs/20035/dcrcwe3.pdf) 第 1、2、3、11 页及 [优选数表](https://www.vishay.com/docs/28372/e-series.pdf) 的 FKEA 编码与 [历史供应数据库](https://cdfer.github.io/jlcpcb-parts-database/) 精确订货号取交集。976 个匹配中有 13 个历史重复 |
| 新资料留出组 | 9 | 4 款 TI、2 款 Vishay、3 款 Samsung，7 份原厂文件，含系列手册与厂商参数清单。具体来源与页码见 [配方](../knowledge/data21/intake.json) |
| ECO 与工业 | 7 | 两款 C7 候选与五项工业资料。见 [结构化记录](../knowledge/data21/parts_eco.json) 和 [工程审查](boards-021.md) |

共新增 979 个料号。以上数量按订货号去重，电阻占绝大部分。同表扩展没有逐颗独立手册。不能据此声称有 1068 份完整数据手册或相同深度的设计验证。未保存可独立确认的全库完整手册总数。厂商链接可能更新，用文件摘要确认修订。原始资料、OCR 图像与供应数据库不随发行包提供，结构化事实附出处和适用条件。

| 用途 | qualified | conditional | unknown | blocked | unsupported |
|---|---:|---:|---:|---:|---:|
| 检索 | 1068 | 0 | 0 | 0 | 0 |
| 参数比较 | 1057 | 0 | 11 | 0 | 0 |
| 初选 | 0 | 1057 | 11 | 0 | 0 |
| 逻辑符号 | 1064 | 0 | 4 | 0 | 0 |
| 电气子模型 | 971 | 47 | 0 | 0 | 50 |
| 拓扑或外围契约 | 0 | 980 | 0 | 88 | 0 |
| 焊盘几何 | 985 | 60 | 23 | 0 | 0 |
| 布局 | 0 | 985 | 0 | 83 | 0 |
| 装配包络 | 0 | 981 | 87 | 0 | 0 |
| 功率 | 0 | 972 | 96 | 0 | 0 |
| 热封装 | 0 | 0 | 1067 | 0 | 1 |
| 制造候选 | 0 | 981 | 0 | 87 | 0 |
| 实测 | 0 | 0 | 1068 | 0 | 0 |

13884 个资格单元中有 2367 个 unknown，约 17.05%。电气限定资格覆盖 90.92%，几何 92.23%，有条件的功率模型 91.01%。无已获得目标板结温资格的条目。无源件的辅助契约可支持综合过程，不能据此把 980 个条目当成独立电源控制器。

## 独立预期和负例

[468 个输入预期](../examples/component21/oracles.json) 与 [逐项结果](../output/v0.21.0/cases.json) 分开保存，468 项通过。预期文件摘要固定为 `a00d9fa360445c89396f128f0d82dbb54d256e589475a4c9955ad52bde17854c`。计数包含 120 项单位、24 项容差、32 项区间、25 项非法输入、7 项条件、45 项身份与证据相关、50 项字段、37 项端点、54 项几何注错、25 项范围、25 项故障及 24 项集成试验。部分用例重复应用同一规则，不能视为 468 种独立厂商文档。

- 冻结前的开发资料包括 LMR51420、TLV755P、74437349100 与历史工程。留出资料以新器件系列和文档为单位分组，IHLP 两个变体、Samsung 同一表内三个后缀不跨开发集和留出集。部分通用封装和厂商版式仍共享。冻结后针对新资料配置了人工校准的声明式提取规则、独立预期和连接约束。结果衡量指定资料、给定候选与受支持拓扑的复现，不代表无人监督的开放文档识别率。
- 原厂文档直接匹配完整订货号 4/9，5/9 从厂商系列或基本型号结合供应快照确认。最终 9/9 对上目标。字段与独立抄录预期一致 50/50，含 3 项介质字符串，数值与 SI 换算 47/47，数值条件和原文位置关联 47/47。后者只检查声明条件与证据的关联，未用盲审判定全部自然语言条件。
- 完整物理映射 9/9，共 37/37 个端点。四款 IC 有 27 个具名物理端点，另 10 个为无极性两端件。独立坐标对照 9/9，其中 6 个按原厂图复核，3 个 MLCC 用明确标注的工程候选焊盘。四种正交角度、阻焊、钢网、Pin1 和错误镜像注入均通过。7 个板源中有独立坐标预期的 65 个实例、194 个端点在实际放置角度复核通过，见 [位置记录](../output/v0.21.0/registration.json)。没有据此批准底面装配或全部三维引线形状。
- 54 个几何注错与 25 个证据、参数、热误用和引脚故障，错误接受 0/79。另有过期更新、损坏库、错误 schema、缺失工况、典型冒充保证值、坐标错误和外推测试。此比例仅适用于这些预设负例。
- [963 个 DC 对照](../output/v0.21.0/resistor_checks.json) 用 0.5 V 及十进制订货编码独立计算，Rust MNA 最大相对偏差 2.22×10⁻¹⁶。另有 [8 个 AC 对照](../output/v0.21.0/ac_submodels.json)，依据一阶 RC、串联 DCR 与 L、单位增益单极点假设。只证明对应方程及投影实现，不含实际生产偏差。
- 曲线来自 [TLV755P](https://www.ti.com/lit/ds/symlink/tlv755p.pdf) 38 条和两个 IHLP 各 2 条，合计 11756 个原始采样点。向量线段或三次曲线细分后按图框线性或对数标定，保留工况、原坐标、线宽与轴误差、重复横坐标数，重新提取核对归档。半笔画加 0.02 pt 映射的误差仅表征读图尺度。重复提取与叠加审查均不提供器件偏差或独立实测定标。未取得可靠的 MLCC 偏压、MOSFET、二极管及瞬态热阻曲线覆盖。
- Rust debug 和 release 均为 198 项通过。v0.16 定向 154、v0.17 定向 198、v0.18 定向 238、v0.20 定向 336 全部通过。物理端点由旧投影 858/969 恢复到 969/969。v0.19 仍为 248/260，保留 touchstone-113 至 124 对非互易两端口 S21/S12 的旧预期差异。没有修改旧预期。详细边界见 [汇总](../output/v0.21.0/verification.json)。
- 新料 9/9 无 Rust 改动进入候选，3/3 原始留出板完成求解和独立 CAM 回读，原供电板只有 1/2 达到标称效率目标。5 V LDO 失败，另一个输入对照单独计。32 通道热网格仍有独立复核超限。[工程 A 至 E](boards-021.md) 列明每个情景和未放行原因。

## 重跑

在独立源码副本运行，避免用新的时间戳或测量代替已签入的归档。Windows PowerShell 7，Python 3.11+，可选工具使用 PyMuPDF、psutil、Shapely 及项目既有 CAM 验证依赖。仅使用编译后的程序时无需这些环境。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo test --release --locked --all-targets
cargo build --release --locked
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:PYTHONPATH = "$PWD/experiments;$PWD/knowledge"
python knowledge/component21.py validate
python knowledge/component21.py build --index build/k21/repeat.sqlite
python experiments/qualification_021.py
python experiments/cases_021.py
python experiments/boards_021.py
python experiments/limits_021.py
python experiments/eco_021.py
python experiments/mesh_021.py
python experiments/focus_021.py
python experiments/confirm_021.py
python experiments/sensitivity_021.py
python experiments/report_021.py
python experiments/pack_021.py
python experiments/package_windows.py
```

- 只针对新导入时运行 [intake_021.py](../experiments/intake_021.py)、[orders_021.py](../experiments/orders_021.py) 和 [plots21.py](../knowledge/plots21.py)，原件路径和哈希由脚本与配方确定。原件不在发行包中。`review_021.py` 单独执行几何和方程验证。`oracles_021.py` 用于维护预期，回归时不要重新生成预期。
- `release_021.py` 为发布者核对当前二进制、独立库重建、冻结清单、历史运行收据与各项结果的工具。它读取 build/k21 下的运行日志和隔离的 v0.16 至 v0.20 结果。便携包无需生成这些日志。重新运行含时间戳的工程或性能试验后，旧 inventory 不再匹配。打包复验应使用未改写的发布证据与同摘要的程序，避免混用新测量和旧报告。
- 参阅 [性能方法](performance-021.md) 和 [资料接口](protocol-021.md)。成本、环境、波形与器件热参数不能由缺失字段补齐。无人监督的任意资料理解、复杂扫描件、完整外壳配合、任意拓扑综合、供应链实时可用性及实物资格均未建立。

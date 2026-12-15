# v0.31 集成与证据边界

基线为 v0.30.0 的 714611f。Windows x64 发行程序 SHA-256 为 `8f98ee955c2da1f39055332f4e1ed7410d6838678a2e197d501e8a6ec49e14ab`。四层工程仅为公开评估。实测、生产与认证全部未执行，五个独立保留工程未揭盲。

## 输入与接口

`hdi` 查询复用同一组 JSON 操作。运行 `aieda hdi examples/acceptance/mcu.json --out board`，随后执行 `aieda verify board`。输出目录必须不存在。使用 `detail=true` 查看标准化意图、器件依据、引脚方案、源文件和失败记录。

- `mcu_brief` 解析[公开中文需求及显式工作假设](../examples/acceptance/mcu.json)。词汇覆盖 MCU 位数、Flash 和 SRAM 的 KiB 下限、外置晶体、SWD、复位、启动选择、状态灯、UART 数量、单条 I²C 总线、负载电容、上升时间、输入输出电压容差与外供电流。逗号、顿号、分号、换行等分句。未支持的硬要求拒绝，缺字段逐项报告，重复且冲突的数值拒绝。不接受任意自然语言。物理尺寸、板层、线距、过孔、环境和 MCU 电流等由结构化字段声明。
- 目录 `library/mux_caps` 按标识排序筛查芯片。当前仅有 STM32F103C8T6 的完整能力记录，外置晶体路径仅覆盖 8 MHz。资源超限保留冲突字段与额度。库内无候选不代表物理无解。直接使用 `mcu_design` 可传入显式 MPN 和标准化量。详见[接口与假设](mcu-031.md)。
- `qualify_parts` 的 `coverage=true` 加载绑定原始器件书摘要的补充焊盘资料。保留原器件与更换四项料号的独立分支，几何分别通过 170 和 174 项，分母均为 177。保留原件时身份依据 173 项。替代分支 177 项有身份依据，替代可行性仍待核对。两分支均有 177 项完整应力未知。双板分别经独立回读，必连端子 629、NC 17、板间连接 20。详见[资料依据](evidence-031.md)。
- `passive_design` 或 `passive_brief` 的 `feedback` 可读取铜阻、负载及回流证据。6 组已布线电路共 63 个解与独立导纳矩阵对照，最大增益绝对差 7.23×10⁻¹¹，输入阻抗最大相对差 6.08×10⁻¹⁰ 以内。2 个增益及 2 个输入阻抗反例在复算时淘汰，另有 3 项缺失或越界。适用范围见[铜阻模型](copper-031.md)。

## 公开工程 2

以原文、尺寸、公共约束和明确的工作假设交付[板源](../output/v0.31.0/mcu/source.board)、[原理图](../output/v0.31.0/mcu/schematic.svg)、[布局图](../output/v0.31.0/mcu/board.svg)、[BOM](../output/v0.31.0/mcu/bom.csv)及[制造候选](../output/v0.31.0/mcu/manifest.json)。外设功能与端子组由引擎选择，未提供单个器件坐标或预制走线。

- 独立 Python 文法与 Rust 对照，检查字段和工程单位。毫米小数按十进制比较，SI 前缀换算容许两单位末位浮点差。两条入口的板源摘要相同。独立器件几何、BOM、贴片表与板源重构 119 个端子，逐脚与 ERC 对照。Gerbonara 1.6.3 和 Shapely 2.1.2 使用实际铜几何重建接触图，核对 18 网、27 NC、60 孔、38 个过孔、1023 个铜对象、钢网、阻焊和丝印。删除钻孔、将线宽或间距要求各加 1 µm 均被拒绝。新增外部规则入口使用公开合同 150/150 µm。v0.5 的五份旧板按原有规则另行复验。
- 基线 C5 放置失败，I²C 旧上拉在声明电容下为 477.877 ns。新方案 2.2 kΩ，电阻公差上界对应 225.924 ns。6 个几何输入均完成布线，按代价排序复核，未给未复算的候选判电热通过。37 孔方案温升 30.201 K 被拒，选择 38 孔、265.641 mm 方案。假设核心 10 mA 时两个配对角点的最高温升 22.658 K、最大压降 1.128 mV 以内。改为 50 mA 后六个均超限，无制造输出。
- 电气审查仍为 UNKNOWN。制造为 review_required，DFM 2 项未知，DFA 7 项未知和 1 项警告。3 条电源测试网均可达，功能测试覆盖未知。原理图、PCB 与制造候选的软件成功不等于冻结合同的整体验收。

## 回归与成本

[集成证据](../output/v0.31.0/integration.json)和[回归摘要](../output/v0.31.0/validation.json)保留各自适用范围。压力板两档均为 35/35、6220/6220，逐网走线摘要不变。分别为 39,773,102 和 39,516,822 µm，6236 和 6248 孔。总展开 1,851,716 和 2,665,069，峰值采样工作集约 27.89 和 27.84 MiB。各进程墙钟时间求和 1.906 和 2.298 s，采样 CPU 共 1.50 和 1.83 s。额外 8 项全通。指定端点组 10/11、344/345，IO55 失败保留。布局反馈组 8/10 改善。旧版 1585 项断言复核，四份各 513 故障结果不变，1080 条工况仅 266 联合满足。

64 与 256 网单次增量修改 6.216 和 34.294 ms，冷算 7.084 和 232.732 ms。主工程结构化详细请求 7.770 秒、43386 B 响应，中文简报默认 1783 B。并行编译环境下的运行观测不能当成独占机器性能结论。原生程序运行未请求 AI 服务。外层 Agent 调用总数、Token 与 MCU 单进程峰值未测。

## 复验

使用与 [0.30](validation-030.md) 相同的工具环境，另装 Gerbonara、SciPy。保持原 `AIEDA_028` 和 `AIEDA_029` 分别指向旧版程序，`AIEDA_LIBRARY` 指向库。需要新的工作输出目录，旧结果应单独保存。Windows PowerShell 7 下在项目根执行。

```powershell
New-Item -ItemType Directory -Force build/s31 | Out-Null
cargo fmt --all -- --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked *>build/s31/test.log
cargo build --locked --release --target-dir build/s29/prod
$env:AIEDA_EXE = (Resolve-Path build/s29/prod/release/aieda.exe).Path
cargo test --locked --release --target-dir build/s29/prod *>build/s31/release.log
python experiments/verify_031.py all
```

开发集成时可以按 `suite()` 的相同入口分组并行，并以 `python experiments/verify_031.py gate` 对齐 SHA-256、结果和缺口。Debug 与 Release 各通过 252 项，另用本版 Release 测试程序单独运行拆线门限对照 1 项通过。准备步骤见前版复验说明。

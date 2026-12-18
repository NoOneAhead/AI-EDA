# 结构化模块组合实验

后续的[两层通用模块实验](composition-modules.md)覆盖无源网络、运放、外部串口接口和可回放的声明修改。

本页记录 0.71.0 之后的开发实验。[冻结十题的成绩](validation-071.md)仍为正式 L3 6/10、待复验 0，L1 和 L2 各 9/10，未分级 0。仅两块公开板有完整修改回滚证据。L4 和原合同均为 0/10。USB、BGA、综合板的制造缺证以及 DDR 未连通记录不变。没有开启盲题，实验板不进入分母。

## 基线断点

在 `8712746` 上，同一份双路文字请求经 `review_package` 可以出包，经 `hardware_project` 得到 `E_UNSUPPORTED autonomous physical qualification`。仅把通道数改成四路，编译阶段就返回 `E_HDI mixed analogue/MCU pair required`。[原始输入和错误](../output/composition/development.json)保留在实验索引中。

[旧文字编译器](../src/hdi/brief/mixed.rs)要求两个按顺序出现的子句，并限定两个通道。原工程入口未接入 `mixed_capture` 的工艺复核和分支编辑。两个子系统各自的验证不能证明同板后的片选、电源、加工和探测条件成立。此次在[原入口](../src/hdi/bundle.rs)接入层级模块，同时在[编辑路径](../src/hdi/bundle/branch.rs)约束父子修订。

## 从功能声明到交付包

以[双路请求](../examples/composition/request.json)为起点。AI 通过原有 `hardware_project` 的 `brief.instances` 提交版本化模块，选择连接方式、通道容量和输入条件。每个实例声明 `id`、`module`、`requires`、`bind`，可附 `params`。数量用模块规定的单位，也可传 `{"value":20000,"unit":"Hz"}`。文本和实例互斥。只查解析、参数和模块锁时，取出 `brief` 对象，将 `stage` 改为 `compile`，单独调用 `hardware_brief`。完整请求保持外层 `hardware_project` 和内层 `stage: review`。

| 操作 | 声明变化 | 由内核重新计算的内容 |
|---|---|---|
| [双路](../output/composition/dual/input.json) | 一个 [spi_host](../library/modules/spi_host/1.0.0.json) 加一个 [sar_pair](../library/modules/sar_pair/1.0.0.json)，共享 VIN、GND、SCLK、SDATA | 片选 GPIO、ADC 与分频器、输入 RC、共享参考源、布局和布线 |
| [四路](../output/composition/quad/input.json) | 再实例化一组，用 IN3、IN4、CS3、CS4，主控片选向量扩为四个 | 额外的双运放、ADC、去耦、上拉与输入座，共享总线负载及两端电压下逐通道工况 |
| [接口扩展](../output/composition/header/input.json) | 接入已有 [header](../library/modules/header/1.0.0.json)，P、Q 分别连时钟和数据，另两脚接地 | 按器件卡映射四个实际引脚、装配位置与连接。不支持据此推断外部负载 |
| [重接与换值](../output/composition/rebind/input.json) | 翻转 ADC 端片选顺序，源阻抗从 100 Ω 改为 12 kΩ | 片选和通道映射反转，输入电阻由 56 kΩ 变为 47 kΩ |
| [额外测点](../output/composition/probe/input.json) | 加一个 [probe](../library/modules/probe/1.0.0.json)，P 接 SCLK | 维持原理图及全部电源测试要求，增加实铜接触点和对应阻焊开窗 |

所有组合均采用 88 × 52 mm、四层、两路 UART、20 kS/s 每通道、12 位、同一参考源和两组极限供电条件。约束保持 150 µm 线宽与间距、250 µm 最小成品孔、30 K 温升及 3% 压降，声明的单次设计预算为 1800 秒、8192 MiB、8 逻辑 CPU、人工编辑 0。脚本核对单次墙钟和采样峰值，记录 CPU 样本，未做操作系统级资源隔离。独立编辑测试在初版交付之后执行。

### 能复用到哪里

- [实例解析](../src/hdi/brief/modules.rs)复用系统层级编译器，解析本地版本、端口、数值范围和单位，保留层级锁和通道归属。由 `mcu_design` 和 `analog_capture` 的组件生成逻辑输出真实元件。连接器和测点复用本地目录中的普通模块。没有新增中文匹配规则、按题号选择的板型、固定元件坐标或预制走线。
- 有源器件仍依赖已实现的电路构造和电气模型。本轮仅支持一个 SPI 主控和一或两组同参数的双通道采集模块，共用规定的电源域、分时片选与接收总线。每组两路来自双运放结构。内部参考源和分配的网名须保持唯一。尚未证明任意模块组合、异构采样条件、CAN 接入或跨层数自动迁移。
- 先按材料库中相邻层介质厚度和索引选叠层，结合封装修订、成品孔和制造余量筛选几何。用库内 TLV9002 的 D0008A-01 替代不符的旧外形，通孔工具、成品孔和焊盘为 390、350、740 µm。保留 15 µm 边损、每轴 50 µm 孔偏和 75 µm 工具增量。探针重新选点时检查同一偏差。以上仅为声明的工艺假设。
- [组合布局](../src/hdi/carrier/compose.rs)按端口关系保留去耦与晶振约束。已有搜索失败后换布局步长、布线网格或出线方向。剩余一至两条普通信号开路时，可按引脚出口到邻线的实际间距局部拆线，冻结其余铜。临时条件不写回设计，最终使用原始规则重新检查。
- [复核绑定](../src/hdi/carrier/mixed/binding.rs)按声明重建器件、引脚、工况、叠层和未布置的板，再核验实际姿态、测点和铜。旧文本样例仍沿用原来的双通道语法。四路使用结构声明，文本“同板采集”没有新增四路关键词。

## 冻结复验

Windows x64 开发程序 SHA-256 为 `6e6a8cf51a5b43bdc857b9694b72a67eb02876d8ea4230db0aae4dad1d5aecc0`。[冻结记录](../output/composition/freeze.json)包含 337 份库 JSON 的合并摘要。首算、详细冷算和修改重放使用同一程序，运行结束后再次核对摘要。各请求和各自的 [实测汇总](../output/composition/summary.json)可独立检查。

| 声明 | 修订前 12 位 | 元件 / 网 / 端子 | SPI / 工况 | 冷算一致文件 | 测点 | M09 / M10 / M11 |
|---|---|---|---|---|---|---|
| 双路 | [`2d6df2374bdb`](../output/composition/dual/package/receipt.json) | 46 / 29 / 171 | SPI1 / 4 | 24 | 4 | [UNKNOWN / PASS / PASS](../output/composition/dual/independent.json) |
| 四路 | [`b2ba41da3877`](../output/composition/quad/package/receipt.json) | 60 / 37 / 213 | SPI2 / 8 | 25 | 4 | [UNKNOWN / PASS / PASS](../output/composition/quad/independent.json) |
| 排针 | [`33ee3ca9877e`](../output/composition/header/package/receipt.json) | 47 / 29 / 175 | SPI1 / 4 | 24 | 4 | [UNKNOWN / PASS / PASS](../output/composition/header/independent.json) |
| 重接换值 | [`d53373668f7c`](../output/composition/rebind/package/receipt.json) | 46 / 29 / 171 | SPI1 / 4 | 24 | 4 | [UNKNOWN / PASS / PASS](../output/composition/rebind/independent.json) |
| SCLK 测点 | [`e0f2c21eb3f7`](../output/composition/probe/package/receipt.json) | 46 / 29 / 171 | SPI1 / 4 | 24 | 5 | [UNKNOWN / PASS / PASS](../output/composition/probe/independent.json) |

四路开发交付包包含 [PCB 与网表](../output/composition/quad/package/design.json)、[可编辑原理图](../output/composition/quad/package/schematic.json)、[第一页](../output/composition/quad/package/page-001.svg)、[装配图](../output/composition/quad/package/assembly.svg)、[BOM](../output/composition/quad/package/cam/BOM.csv)、[坐标](../output/composition/quad/package/cam/placement.csv)和 [CAM 清单](../output/composition/quad/package/cam/manifest.json)。[简报](../output/composition/quad/answer.json)在交付时把独立复核标为 `UNKNOWN`，列明工程风险、前一次开路和当时的本机复核命令。表中复核结果来自事后独立读取这些文件。

主控为 STM32F103C8T6，每个通道使用一枚 ADS7866IDBVR。四路比双路多 14 件、8 网和 42 个端子。两者均为 2.5 MHz SPI。四路的 SPI1 候选只接通 34/37 网，未通 CS2、CS3、I2C1_SDA。换到 SPI2 后对 SCLK、SDATA 从窄焊盘侧重布，两网一起连通。参考源条件负载从 2.086 mA 增至 3.258 mA，旁路电容范围从 1.17–1.43 µF 变为 1.44–1.76 µF。这些是模型计算值。

五组均通过实际铜、钻孔、装配和测试接入复核，原理图与 CAM 端子映射吻合。每套有 14 个 CAM 文件，包含清单。五组首算与详细冷算共核对 121 个条目和 5 份收据，字节全部相同。收紧脚本的逐字节判据后，已用同一批首算和冷算文件重验。单独在临时副本的审查记录、板源、收据和 BOM 末尾追加一个空格，四种情形均被拒绝。按 [分级验收](acceptance-stages-060.md)保留制造 UNKNOWN。

### 修改、回放与拒绝

| 原板 | 移动 | 变化网络 | 保留网络 | 保留线段 | 子修订 | 子板 M09 / M10 / M11 |
|---|---|---|---|---|---|---|
| 双路 | [C1 向右 100 µm](../output/composition/dual/edit/replay.json) | GND、VIN | 27/29 | 317/319 | [`ce5c878c5fc8`](../output/composition/dual/edit/cold/receipt.json) | [UNKNOWN / PASS / PASS](../output/composition/dual/edited-independent.json) |
| 四路 | [C10 向右 100 µm](../output/composition/quad/edit/replay.json) | GND、NRST | 35/37 | 557/562 | [`3618f0849e21`](../output/composition/quad/edit/cold/receipt.json) | [UNKNOWN / PASS / PASS](../output/composition/quad/edited-independent.json) |

通过实际 MCP 管道依次预览、提交、读取、冷进程 CLI 重放和撤销。独立核对父子摘要、可变网络集合、CAM、图纸、阈值及测试接入。四路先尝试移动 C1，四个方向都被拒绝，随后从候选中选出 C10。撤销后读取的板源和收据均恢复原值。

双路通过 20 个结构声明与数据篡改反例。另有 [22 个旧入口反例和 13 个几何反例](../output/composition/controls.json)。[探索记录](../output/composition/development.json)保留开路、封装冲突、VIN 探针偏移风险、额外信号测点被旧复核器拒绝和兼容性回归。复核器从原声明增加测点要求，未削减电源测试集合。缺少额外探点或删去其义务均会失败。

### 成本

每行首算和冷算各一次 `hdi - --out`。B 表示实际 UTF-8 字节，Token 按 o200k_base 编码。首算默认简报，冷算加 `detail:true`。输出目录名也会影响回复长度。独立回读是另行计时的 Python 工作，未调用设计程序。编辑核验与后续首算有重叠，耗时按墙钟列出，不相加。

| 声明 | 首算输入 B / Token | 首算输出 B / Token | 首算秒 | 详细输入 B / Token | 详细输出 B / Token | 详细秒 | 回读秒 | 布线轮 / 局部尝试 |
|---|---|---|---|---|---|---|---|---|
| 双路 | 1027 / 350 | 1081 / 369 | 63.58 | 1041 / 354 | 17431 / 6597 | 97.84 | 3.99 | 14 / 96 |
| 四路 | 1241 / 435 | 1184 / 398 | 232.08 | 1255 / 439 | 145105 / 55379 | 181.23 | 5.02 | 99 / 53 |
| 排针 | 1122 / 386 | 1083 / 359 | 44.76 | 1136 / 390 | 19304 / 7289 | 63.25 | 3.95 | 3 / 29 |
| 重接换值 | 1046 / 358 | 1083 / 367 | 72.35 | 1060 / 362 | 17498 / 6616 | 56.05 | 3.94 | 16 / 96 |
| SCLK 测点 | 1097 / 375 | 1082 / 365 | 61.80 | 1111 / 379 | 18501 / 6934 | 43.91 | 2.91 | 14 / 96 |

五次首算合计回复 5,513 B、1,858 Token，五次详细冷算合计 217,839 B、82,815 Token。相同设计声明下，默认回复减少 97.8% 的输出 Token。所有首算和详细冷算采样峰值中最大为 95.2 MiB。独立 [双路 MCP 调用](../output/composition/mcp.json)一次，输入 1139 / 383，输出 1667 / 596，用时 74.59 秒。收据和 BOM 按需读取另计。

v0.71.0 用同一请求和调用方式逐项对照，五次均在入口拒绝。其成本记录在各项 `before`，不能用作成功设计的提速基线。下表包含完整编辑验收所需的大量读取、失败请求和撤销验证，另列一次 CLI 重放。局部布线用时仅含几何修改，完整提交还要重建电源和制造审查。

| 声明 | MCP 次数 | MCP 发送 B / Token | MCP 返回 B / Token | MCP 秒 | 本地几何毫秒 | 重放输入 B / Token | 重放输出 B / Token | 重放秒 |
|---|---|---|---|---|---|---|---|---|
| 双路 | 25 | 7709 / 2750 | 920523 / 381133 | 222.03 | 7.66 | 1280 / 460 | 653 / 254 | 94.03 |
| 四路 | 29 | 9291 / 3354 | 1633981 / 658933 | 322.12 | 6.54 | 1495 / 548 | 653 / 256 | 186.04 |

### 兼容与维护范围

基线 `8712746` 的文字组合原先在 `hardware_project` 返回 `E_UNSUPPORTED autonomous physical qualification`。开发版能交付该双路请求，也能直接复核旧设计。[旧 review_package 对照](../output/composition/legacy.json)恢复原修订 `7ba2a69d8d90`，22 个条目和收据与旧版逐字节一致。曾有两个构建分别漏记或多记传统 SPI 接口的比较资料，现仅在存在组装 BOM 的旧流程保留对应来源。

格式和 Clippy 检查通过。Rust 623 项通过，1 项旧布线消融测试按原设置忽略，缺少该项所需的冻结板源。[7 个公开归档包](../output/composition/historical-checks.json)重新运行制造复核，按 JSON 格式比较完整报告一致。该检查没有重跑冻结十题的全部设计与验收。

按相对基线的 Git 行数统计，通用入口、载板布线、编辑和制造复核 Rust 文件增加 447 行、删除 45 行。新模块映射文件增加 308 行，含内嵌测试。采集与同板电路专用文件增加 328 行、删除 133 行，另有 30 行旧接口回归测试。验证脚本增加 569 行、删除 16 行。器件模块声明与示例增加 297 行。统计按文件归类，包含格式变化，用于定位维护成本。

## 如何复现

在 Windows 仓库根目录操作，使用锁定的离线 Rust 依赖和已有 Python 验证环境。独立读图需要 Shapely、NumPy 和 Gerbonara，采样需要 psutil。若本地无已验证的 o200k_base 缓存，脚本保留字节、时间并留空 Token。旧版程序仅用于比较，缺少时可去掉 `--before`。每个生成命令使用新的输出目录。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:CARGO_PROFILE_RELEASE_LTO = 'false'
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS = '64'
$env:CARGO_PROFILE_RELEASE_INCREMENTAL = 'true'
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL = '2'
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
cargo build --release --offline --locked --target-dir target/composition
$exe = 'target/composition/release/aieda.exe'
Get-FileHash -Algorithm SHA256 -LiteralPath $exe
New-Item -ItemType Directory -Path build -Force | Out-Null
& $exe hdi examples/composition/request.json --out build/dual-review
python -B experiments/composition.py --audit build/dual-review
python -B experiments/composition.py --exe $exe --before build/composition/base.exe --out build/recheck-composition
python -B experiments/composition.py --audit-edit build/recheck-composition/quad
```

同一轮中程序和 JSON 库必须保持不变。不同编译目录、工具链可能改变 PE 文件摘要。源码复现应比较板源修订、收据、逐文件摘要、失败项和工况。开发版构建使用独立目标目录。未运行正式 Windows 发布门槛，未修改主分支、版本号、标签和 Release。

已有归档可直接复核，无需编译程序。复核要求启用 Python 断言。

```powershell
python -B experiments/composition.py --audit output/composition/quad/package
python -B experiments/composition.py --audit-edit output/composition/dual
python -B experiments/test_general_fab_061.py output/v0.71.0/project71/peers/3/compact/package output/v0.71.0/project71/peers/6/compact/package output/composition/dual/package output/composition/quad/package --out build/composition-controls.json
```

## 未闭合项

1. 制造 M09 仍有同网窄缝、四路、排针和重接换值板上的封闭空腔以及内层残铜比例分母的证据缺口。优先让实际 CAM 回读的窄缝和空腔位置参与候选淘汰，再用有来源的板厂规则判定残铜口径。保留目前的 UNKNOWN。
2. 原理图端子、BOM 与板源已交叉核对。完整结构 ERC、全部应用额定和独立电热解未覆盖，图纸保留 `sheet_held`。时序使用资料测试条件，驱动边沿覆盖、启动、布线负载、基准偏置、采样回冲、热接触与实物测量均未签核。
3. 仅有开发验证。没有宣称新板达到独立 L3、L4 或认证，不构成投产放行。下一种有源接口须先具备器件资料、供电域、引脚冲突和布线约束，再沿同一入口复验。

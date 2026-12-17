# 工艺约束与 CAN 组合复验

这是 [结构化组合实验](composition.md) 之后的开发记录。基线为 `18bc9e0`，不改变 [公开验收](validation-071.md) 的十题分母、预算和证据。正式 L3 仍为 6/10，待复验 0，只有两块公开板具备完整的编辑回滚证据。L4 仍为 0/10。USB、BGA、综合板的制造缺证和 DDR 未连通记录都保留。盲题未启封。没有运行实物或认证试验。

## 改动和适用范围

沿用 `hardware_project`、层级 IR、本地模块库、组合布局、供电求解、CAM、编辑分支和回读工具。原来的五份输入均不变。第六份请求在双路板上启用 [can_phy](../library/modules/can_phy/1.0.0.json) 和已有 [header](../library/modules/header/1.0.0.json)。没有新建板型入口，没有增加文字匹配规则。AI 选择总线、连接、外部终端策略和目标速率，程序根据供电和复用资源选择器件、引脚与物理实现。

### 工艺搜索

- [布线后筛选](../src/hdi/carrier/compose/process.rs)在探点插入之前执行。复用[同网间隙检测](../src/hdi/carrier/slot_guard.rs)和[空腔搜索](../src/hdi/carrier/pocket/diagonal.rs)，用位置引导短距离改线及受限电源加宽。相邻线段的多个检测点可能来自同一空腔，报告中的真实数量采用独立 CAM 多边形并集的结果。
- 每个局部候选都要减少原有问题，不能引入新位置。保留晶振、去耦、层叠、连通、供电路径与 DRC 约束。搜索上限为 384 次。复用[既有补铜算法](../src/hdi/carrier/copper_bridge.rs)连接已有地孔，线宽上限 1.6 mm。拒绝修改既有走线的补铜方案，复核后再插入测试点并重算全部工况。
- 适用于本轮四层、外层无铺铜平面、常规通孔的装配。未支持锁定、成对或耦合约束的走线。新增的 CAN H/L 按两条普通网络布线并约束连接器距离，尚未验证差分阻抗、回流连续性或长度偏斜。
- [独立判据](../experiments/carrier_window_061.py)保持原样。M09 核对同网窄缝、空腔、孔、阻焊、边距及铜量等。M10 和 M11 核对装配及测试接入。铜量差同时保留整板百分点、相对较密面、较疏面和两面均值等口径，未对板厂未给出的分母作推断。

### CAN 连接与来源

主控扩展 `VCC`、`CAN_TX` 和 `CAN_RX` 三个显式绑定。收发器用 `TXD`、`RXD` 接主控，`H`、`L` 接排针的 `P`、`Q`，另两脚共地。供电 3.3 V，主控外部负载仍要求 80 mA，温升限制仍为 30 K。控制器、两路 ADC、HSE、SWD、两路 UART、I²C 和 SPI 保留在同一块 88 × 52 mm 板上。CAN 使用总线外部终端，无隔离和瞬态保护器件。本次仅覆盖一个收发器。

- [ST RM0008](https://www.st.com/resource/en/reference_manual/rm0008-stm32f103xx-advanced-armbased-32bit-mcus-stmicroelectronics.pdf) 表 34、AFIO_MAPR 和图 234 用于引脚复用和标称位时序。接受 PA12/PA11 或 PB9/PB8，先排除同时占用的引脚。按 APB1 实际模型频率枚举整数分频和时间段，本轮采样窗口 75%–87.5%，优先接近 80%。这些是搜索偏好。
- [TI TCAN33x 数据表](https://www.ti.com/lit/ds/symlink/tcan332.pdf)和[本地器件卡](../library/can485/parts.json)用于引脚、额定、电平和负载检查。TCAN332DR 使用已登记的 D0008A-01 封装，5、8 脚保留 NC。复用 100 nF 旁路、4.7 kΩ TXD 上拉。电源测试采用 50 Ω 负载、开路电容下静态显性电流上限 60 mA 的敏感性条件。该条件不代表真实通信占空比。
- [独立复核](../experiments/composition.py)从原始声明、器件资料和实际焊盘出发，分别核对引脚、时钟、收发器供电与上拉、LDO 输入电流及热分配。电源与温升数值仍来自 Rust 求解器，Python 检查映射和计算一致性。

## 程序冻结与漏检复现

使用相同的 338 份本地 JSON 资料，按路径和内容摘要计算的库摘要为 `0cb2d35499398521c317a3ee86ab5daba3f727e7edfea805118aecca0c00aa92`。以下为 Windows 开发程序的 SHA-256。

| 程序 | 摘要 | 验证范围 |
|---|---|---|
| [原程序对照](../output/composition-process/control.json) | `6e6a8cf51a5b43bdc857b9694b72a67eb02876d8ea4230db0aae4dad1d5aecc0` | 旧五项修订及收据与[原归档](../output/composition/summary.json)一致。双路 CAN 返回 `E_SYSTEM port arity` |
| [第一次工艺实验](../output/composition-process/development/seed/summary.json) | `cce4a213bf04079ce68fb57d2c5beff2ea4bef3befaa5aa210116a89a73c64d0` | 双路、四路、重接、测点和双路 CAN 的 M09 通过。排针板有漏检。另存[四路加 CAN 的重试记录](../output/composition-process/development/seed/assigned/summary.json) |
| [修正后冻结](../output/composition-process/freeze.json) | `4242cd770bd399712166640ea0e35a42f7a4431c7a49de7153931ccb063d6686` | [本轮汇总](../output/composition-process/summary.json)含原五项、双路 CAN、四路加 CAN 首次失败和片选重排，逐项核对程序与库指纹 |

第一轮排针板的 VIN 走线加宽到 700 µm 后挡住了搜索起点，程序把候选估计为零缺陷。[旧修订 05886aa1673f 的独立回读](../output/composition-process/development/seed/header/independent.json)仍发现顶层约 5,762 µm² 空腔，M09 为 `UNKNOWN`。旧包按原字节保留。

修正后，加宽只会增加铜，原有空腔若消失，新加宽的线段须完整覆盖原连通区域的每个网格及边界。若不能证明，则尝试其他宽度或移动。排针板局部候选从 18 增到 26 次。最终选择移动相邻斜线，原 25 段 VIN 变为 27 段。[新修订 6e27773b44cd 的独立回读](../output/composition-process/header/independent.json)未检出空腔。两轮都使用未改动的独立判据。新筛选仍依赖有限的起点和网格，不能保证所有形状都可识别。

### 各修订的实测结果

以下为开发实验的输出与独立读图。温升来自模型。外层差按两面铜量差除以较密面计算。每行链接打开对应的独立记录。

| 声明 | 修订前 12 位 | 件/网/端子/页 | 工况 / 最高温升 K | 尝试/采纳 | 窄缝/空腔 | 外层差 | M09/M10/M11 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [双路](../output/composition-process/dual/independent.json) | `8c696186efd2` | 46/29/171/3 | 4 / 14.56 | 8/1 | 0/0 | 0.199% | PASS/PASS/PASS |
| [四路](../output/composition-process/quad/independent.json) | `c824ff19fc44` | 60/37/213/4 | 8 / 16.13 | 24/3 | 0/0 | 0.119% | PASS/PASS/PASS |
| [排针](../output/composition-process/header/independent.json) | `6e27773b44cd` | 47/29/175/3 | 4 / 14.50 | 26/2 | 0/0 | 0.090% | PASS/PASS/PASS |
| [换值重接](../output/composition-process/rebind/independent.json) | `c24dda8ee3a1` | 46/29/171/3 | 4 / 14.60 | 41/2 | 0/0 | 0.198% | PASS/PASS/PASS |
| [测点](../output/composition-process/probe/independent.json) | `35676e7bc271` | 46/29/171/3 | 4 / 14.56 | 8/1 | 0/0 | 0.247% | PASS/PASS/PASS |
| [双路 CAN](../output/composition-process/can/independent.json) | `b3b59f8cffed` | 50/33/187/4 | 4 / 25.33 | 0/0 | 0/0 | 0.145% | PASS/PASS/PASS |
| [四路 CAN 重排](../output/composition-process/assigned/independent.json) | `dddeb45bef76` | 64/41/229/4 | 8 / 25.53 | 100/6 | 0/0 | 0.088% | PASS/PASS/PASS |

旧五项不改声明，同网窄缝 9 → 0，空腔 6 → 0，M09 由 5 个 UNKNOWN 变为 5 个 PASS。按较密面计算，旧外层铜量差为 60.360%–70.097%。本轮保留尺寸、层数和材料约束。七份成功的包均通过连通、几何与 CAM 独立回读。并未补齐完整 ERC 或独立热验证。

铜量接近只适用于名义铜图。在外层边缘相反偏移 15 µm 的内部敏感性试算中，以较疏面为分母，双路差 16.58%，四路 16.74%。排针孔位每轴独立偏移 50 µm、成品孔缩至 944 µm 时存在刚性装配反例。以上压力条件不是供应商保证。本轮 M09、M10 通过不能覆盖这两类极限情况。

[双路 CAN 简报](../output/composition-process/can/answer.json)的 `artifacts` 指向可用文件，`independent_review` 在导出时保持 UNKNOWN，`risk` 和 `evidence_gaps` 说明未签核事项，`next` 提供复核动作。CLI 简报中的路径指向本机原生成目录，移到归档后可用下文命令复核。初始简报不回填另一个程序的结果。

双路加 CAN 相比双路新增 TCAN332DR、旁路电容、上拉电阻和 TSW 排针，新增 CTX、CRX、CAN_H、CAN_L 四网，VCC 和 GND 增加端点。两个 CAN 方案都选用 PA12/PA11。APB1 20 MHz，预分频 2，BS1 为 15，BS2 为 4，SJW 为 1，标称 500 kbit/s、采样点 80%。双路 CAN 的条件电平最小余量 0.35145 V，新增电流按 60 + 0.734 mA 计。CAN_H、CAN_L 平面走线长度分别约 9.124、5.202 mm，不包括连接器和电缆。

四路加 CAN 交付包包含 [PCB 与网表](../output/composition-process/assigned/package/design.json)、[可编辑原理图](../output/composition-process/assigned/package/schematic.json)、[图页](../output/composition-process/assigned/package/page-001.svg)、[装配图](../output/composition-process/assigned/package/assembly.svg)、[BOM](../output/composition-process/assigned/package/cam/BOM.csv)、[坐标](../output/composition-process/assigned/package/cam/placement.csv)、[CAM 清单](../output/composition-process/assigned/package/cam/manifest.json)及[收据](../output/composition-process/assigned/package/receipt.json)。

### 从开路到重新分配端口

[四路加 CAN 的第一次请求](../output/composition-process/combined/input.json)沿用原片选顺序。SPI1 接通 38/41 网，CS1、IN2、SDATA 开路。SPI2 接通 40/41 网，剩 SDATA。[简报](../output/composition-process/combined/answer.json)记录阻断及下一步，[详细回读](../output/composition-process/combined/attempts.json)保留两次尝试。没有制造包，电热未知。

复验脚本取失败布局上主控、上拉和 ADC 的焊盘位置。三个端点形成的三角形中，两条最短边给出该片选网的最小生成树长。按四网总长排序 [24 种置换](../output/composition-process/assigned/selection.json)，仅试排名第一的替代分配。预估长度从 90.182 mm 降到 89.230 mm。距离只用于排序，不能保证布通。脚本限定每网三端，最多六个片选。

[第二次请求](../output/composition-process/assigned/input.json)只把主控的 `bind.CS` 从 `[CS1, CS2, CS3, CS4]` 改成 `[CS3, CS2, CS1, CS4]`。两组 ADC 的端口、采样顺序、供电、板框、叠层和工艺均保持不变。请求中没有坐标、缓存或走线。程序重新选到 SPI1，PA4 连 CS3，PB1 连 CS1。四路 ADC 和 CAN 同时在板，41 网连通。换了片选后布局和外设复用都可以改变，不能把改善单独归因于估算线长。

### 电热反例

[早期程序](../output/composition-process/development/first-can.json)将新增热源集中到电源脚。外部负载 80 mA 和另试的 20 mA 都被拦截，早期简报把铜图完成误报为阻断原因。现有程序在简报中保留 `power_or_thermal` 和最高温升，详细模式保留每个工况。

本轮主计算沿用已有的引脚均分模型，将芯片和上拉电阻各自的功耗均摊到各自的已连接焊盘，NC 不参与。另做集中热源敏感性试验。分别把收发器和上拉的热源移到各自的供电端，保持电流、总功耗、铜图、环境和求解器不变。这个假设改变会影响结论，尚无封装热接触或结温证据可用于选择模型。

[20 K 限制反例](../output/composition-process/limit20/input.json)只收紧双路 CAN 主计算允许温升。两个 45 °C 工况超限。[简报](../output/composition-process/limit20/daily.json)和[详细复核](../output/composition-process/limit20/detail.json)均无可用产物，原始供电要求仍为 80 mA。20 K 的温升上限与早期 20 mA 外部负载是两项不同试验。

按供电脚集中热源复算，双路 CAN 4 项中 4 项超限，42.18–43.05 K，四路 CAN 8 项中 8 项超限，42.16–43.04 K。原始明细在汇总各项的 `stress.cases`。这个反例足以阻止按现有热模型放行。

### 冷算和编辑

七份成功声明各用独立进程执行一次详细冷算。171 个收据条目和 7 份收据均逐字节一致。新程序还通过 `fabrication_review` 重读了[旧程序生成的五份板源](../output/composition-process/compatibility.json)，板源摘要均匹配。旧包独立工艺结论仍按旧修订保留。

| 父包 | 元件 | 子修订前 12 位 | 改动网络 | 保留网 | 保留旧线段 | M09/M10/M11 |
| --- | --- | --- | --- | --- | --- | --- |
| [双路](../output/composition-process/dual/edited-independent.json) | C1 | `4c3167b9f7f6` | GND, VIN | 27/29 | 330/332 | PASS/PASS/PASS |
| [四路](../output/composition-process/quad/edited-independent.json) | C10 | `988b6ff683a8` | GND, NRST | 35/37 | 578/583 | PASS/PASS/PASS |
| [双路 CAN](../output/composition-process/can/edited-independent.json) | C1 | `890a83684547` | GND, VIN | 31/33 | 391/393 | PASS/PASS/PASS |
| [四路 CAN 重排](../output/composition-process/assigned/edited-independent.json) | line_R | `c4578dfbc01c` | CTX, VCC | 39/41 | 610/613 | PASS/PASS/PASS |

四次都沿 X 正向移动 100 µm。先预览、再提交，在新的 CLI 进程重放变更，回到 MCP 会话撤销，核对父修订、原文件和过期引用。移动范围和探测条件不变。局部耗时仅为几何编辑，完整回放另含连通、供电与制造检查。

[四路 CAN 定向编辑](../output/composition-process/assigned/transaction.json)通过 TXD 网络选择实际两脚器件，改动上拉电阻。该补充试验使用相同冻结程序另行启动，脚本已接入同一复验流程。首次核对误用了[上一轮的父包](../output/composition-process/development/seed/assigned/package/receipt.json)，程序拒绝了不匹配的修订。两轮 board 标识相同，VREF 一段线宽从 450 变为 500 µm，地线和测点也有变化。仅凭 board 无法认定为同一铜图。使用这轮重新生成的父包，确认编辑前整个设计逐项相等、父修订完全一致后，再核验相同的原始编辑记录。单列 MCP 和冷算时长，未测的总用时留空。

### 拒绝和复验边界

- 原有 20 个负例覆盖单位、版本、电源域、注入坐标、工艺及伪造设计等。CAN 新增 9 个声明错误和 6 个板源篡改，涵盖总线短接、反极性、缺少连接器、连接错误、时钟不可整分、超限速率、去掉负载、篡改器件封装、引脚、终端和 NC。35 个请求均被拒绝，详见汇总中的 `rejected`。
- [制造负例复验](../output/composition-process/controls.json)覆盖两块公开对照板、漏检的排针板和七份新父包。各父包的独立记录还核对 6 个连通负例、24 个 CAM/装配负例。测点板另有删除测点约束、缺少信号测试接入两个负例，共 26 个 CAM/装配负例。排针旧修订仍为 M09 UNKNOWN。
- `test_general_fab_061.py` 直接读双路编辑包返回 `E_PACKAGE`。[类型及旧修订拒绝记录](../output/composition-process/counterexamples.json)保留了两个断点。通用读包函数只接受 `ReviewPackage/1`。四个 `ReviewBranch/1` 按 `--audit-edit` 先验父子链、回放、板源和制造摘要，再用原有独立判据检查物理文件，各含同样的 6 和 24 个负例。没有修改判据来接收错误类型的包。

## 调用成本

在本机对调用请求和返回内容按 `o200k_base` 计数，不代表模型实际收费或上下文用量。每格为 B / Token，带用时的格子另列秒数。每行有一次默认 CLI 调用、一次详细 CLI 调用。成功时详细调用同时承担冷算，失败时用于诊断。独立回读不占 CLI 次数。原程序对照使用同一输入与调用方式。工作负载有重叠，用时为各进程墙钟，不作提速推论。

| 请求 | 简报输入 | 旧版输出 · 秒 | 本轮输出 · 秒 | 详细输入 | 详细输出 · 秒 | 回读秒 |
| --- | --- | --- | --- | --- | --- | --- |
| [双路](../output/composition-process/dual/input.json) | 1,027 / 350 | 1,081 / 370 · 70.44 | 1,141 / 382 · 51.64 | 1,041 / 354 | 17,543 / 6,606 · 58.15 | 2.93 |
| [四路](../output/composition-process/quad/input.json) | 1,241 / 435 | 1,184 / 399 · 220.65 | 1,244 / 417 · 153.61 | 1,255 / 439 | 145,218 / 55,488 · 153.87 | 4.83 |
| [排针](../output/composition-process/header/input.json) | 1,122 / 386 | 1,083 / 360 · 72.36 | 1,143 / 378 · 42.79 | 1,136 / 390 | 19,416 / 7,334 · 37.73 | 2.65 |
| [换值重接](../output/composition-process/rebind/input.json) | 1,046 / 358 | 1,084 / 368 · 122.22 | 1,143 / 380 · 53.69 | 1,060 / 362 | 17,610 / 6,644 · 46.89 | 2.61 |
| [测点](../output/composition-process/probe/input.json) | 1,097 / 375 | 1,083 / 366 · 128.16 | 1,142 / 373 · 46.28 | 1,111 / 379 | 18,615 / 6,964 · 43.69 | 2.27 |
| [双路 CAN](../output/composition-process/can/input.json) | 1,328 / 468 | 148 / 33 · 0.03 | 1,263 / 413 · 63.88 | 1,342 / 472 | 23,250 / 8,648 · 62.37 | 3.77 |
| [四路 CAN 首次](../output/composition-process/combined/input.json) | 1,542 / 553 | — | 421 / 109 · 58.40 | 1,556 / 557 | 800,848 / 313,509 · 54.22 | — |
| [四路 CAN 重排](../output/composition-process/assigned/input.json) | 1,542 / 553 | — | 1,269 / 411 · 119.96 | 1,556 / 557 | 26,160 / 9,759 · 107.61 | 4.34 |

- 原五份成功请求的默认回复合计从 5,515 / 1,863 增至 5,813 / 1,930，包含新增工艺估计。七份成功声明的默认回复合计 8,345 / 2,754，详细回复 267,812 / 101,443。首算与详细调用中采样最高 RSS 为 98.3 MiB。沿用每请求 1,800 秒、8,192 MiB、8 个逻辑处理器和零人工改板的声明。脚本核对时间和采样内存，未强制绑定 CPU，采样可能漏过瞬时峰值。
- 四路 CAN 从首次尝试、读取详情到获得成功简报共 3 次 CLI 调用，输入 4,640 / 1,663，输出 802,538 / 314,029，累计 232.59 秒。这里不含成功后的详细冷算。其中失败详情一项有 313,509 Token，复验脚本在本地解析。排片选只需端口和焊盘信息，后续宜支持按需读取，避免向 AI 传输全部布线历史。
- [MCP 实测](../output/composition-process/mcp.json)每次打开一个全新进程。双路输入 1,139 / 383，返回 1,732 / 596，52.74 秒。双路 CAN输入 1,440 / 501，返回 1,871 / 624，71.25 秒。每次再按需调用 5 次读取，核对收据分段、收据全文与 BOM，拒绝过期修订和越界文件名。两份收据和 BOM 的摘要与 CLI 一致。此前双路单次回复 1,667 B、596 Token。
- 同一 `rail_audit` 求解器的热源敏感性试验共 12 次，输入 1,177,062 / 468,276，输出 52,220 / 20,500，用时 138.77 秒。20 K 反例另有 [2 次调用](../output/composition-process/limit20/summary.json)。表中未计单元测试、反例、编译和历史调试成本。

下表使用同一 B / Token 计量。MCP 含设计、读取、错误请求、预览、提交和撤销。每行的 CLI 重放各 1 次。完整验收开销不并入日常简报。

| 记录 | 次数 | MCP 发送 | MCP 返回 | MCP 秒 | 局部毫秒 | 重放输入 | 重放输出 | 重放秒 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [双路](../output/composition-process/dual/edit/summary.json) | 25 | 7,709 / 2,784 | 923,588 / 382,633 | 132.79 | 8.74 | 1,280 / 466 | 653 / 267 | 85.11 |
| [四路](../output/composition-process/quad/edit/summary.json) | 29 | 9,291 / 3,321 | 1,638,619 / 661,658 | 298.57 | 6.90 | 1,495 / 545 | 653 / 266 | 185.72 |
| [双路 CAN](../output/composition-process/can/edit/summary.json) | 25 | 8,311 / 2,932 | 1,033,162 / 427,007 | 133.71 | 8.69 | 1,581 / 576 | 653 / 263 | 84.62 |
| [四路 CAN 重排](../output/composition-process/assigned/edit/summary.json) | 25 | 8,755 / 3,167 | 1,337,879 / 564,470 | 277.41 | 9.88 | 1,799 / 668 | 653 / 276 | 217.18 |

### 回归和维护量

- `cargo test --locked --offline --jobs 2 -- --test-threads=3` 共 709 项通过，0 失败。已有 `legacy_gate_ablation` 需要额外准备旧布线数据，按原配置忽略 1 项。`cargo fmt --all --check`、Clippy 全目标警告视错和组合脚本 Ruff 格式及静态检查均通过。原分支验证脚本通过 Ruff F 类检查。
- 以 `18bc9e0` 为基准，通用 Rust 内核及简报 +295/−10 行，层级模块映射 +67/−3 行，混合采集和 CAN 适配 +295/−1 行，独立单元测试文件 +48/−0 行。内嵌测试计入所在模块。模块数据 +56 行，两份既有复验脚本 +371/−21 行。文档、生成物另计。没有按板名添加专用控制分支。适配代码仍占较大比重，可继续抽取共享的有源端口及电源需求模型。

## 复现与证据边界

在 Windows 仓库根目录执行。使用现有锁定 Rust 依赖及 Python 验证环境。Shapely、NumPy、Gerbonara 用于读回，psutil 用于采样，已有的 tiktoken `o200k_base` 缓存用于计数。关闭 Python 断言会被拒绝。选用新的生成目录。未打包程序和本机工具。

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
cargo build --locked --offline --release --target-dir target/composition --jobs 4
$exe = 'target/composition/release/aieda.exe'
Get-FileHash -Algorithm SHA256 -LiteralPath $exe
python -B experiments/composition.py --exe $exe --with-can --out build/recheck-process
python -B experiments/composition.py --audit build/recheck-process/assigned/package
python -B experiments/composition.py --audit-edit build/recheck-process/can
```

`--with-can` 用同一程序复验两路和四路，四路首次开路时保留失败详情，再从失败布局生成一次片选候选。脚本写下每份声明、摘要和收据。若将来首次布通，直接检查 `combined`。默认模式仍复跑原五项。可选 `--before` 指向旧实验程序。PE 摘要会受编译器和路径影响，重编时同时比较设计修订、产物、收据和工况。归档省略重复冷算的同字节副本，保留编辑后生成的完整子修订。

只读复核已有包，包含检出漏检的旧修订。

```powershell
python -B experiments/composition.py --audit output/composition-process/development/seed/header/package
python -B experiments/composition.py --audit output/composition-process/header/package
python -B experiments/composition.py --audit output/composition-process/assigned/package
python -B experiments/composition.py --audit-edit output/composition-process/can
```

单独重试热限反例可执行 `& $exe hdi output/composition-process/limit20/input.json --out build/recheck-limit`，预期阻断。验证未签核的项目需继续保留，不能把圆整后的铜量差、布通或工况求解当成实测。

### 范围与后续工作

- 有源组合仍限已登记的主控、共用参数的双路 ADC 模块一至两组和一个 CAN 收发器。模块声明可以连接已支持的功能。器件适配、电气模型和引脚能力仍需工程实现。本轮不证明任意模块自由组合。
- `sheet_held` 保留。独立回读覆盖网表、图页、BOM、铜图、钻孔、开窗、装配、测点和已声明约束。完整结构 ERC、启动、ADC 建立时间、参考源偏置和采样回冲未知。
- 优先验证热接触边界及实际工作占空，给 CAN 接口补充有来源的回流、端接、线缆与 EMC 约束。还需调查孔位独立漂移下的排针最坏装配和双面反向蚀刻敏感性。未做硬件测量、认证、正式 Windows 便携包验收或版本发布。

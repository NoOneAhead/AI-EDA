# 两层模块的实际交付与可撤销修改

最新的[两层组合复验](#两层组合复验)覆盖 20 份两层声明、两份四层对照、两次结构修改和五个拒绝反例。

开发分支从 `de99db0` 继续。这里的验收对象是模块绑定、几何、制造文件和修订历史。四种电路都需要应用验证。公开十题仍按 [0.71 记录](validation-071.md) 保持 L3 6/10、完整修改回滚 2 块。L4、实物、认证分别保留原结论。USB、BGA、综合板制造缺证和 DDR 未连通未改判，盲题未开启。

后续的[控制器换口及外形数据试验](composition-controller.md)已扩展同一个 `--modules` 命令。下文的数量、拒绝和费用对应 `a07777c` 的程序和库。

## 如何重放

在仓库根目录的 Windows PowerShell 运行。沿用既有 Python 独立验证依赖。实验要求新输出目录。旧版可执行文件可用时给实验命令追加 `--before build/rail-solver/batch.exe`，省略时不补旧程序的开销。

```powershell
$env:CARGO_PROFILE_RELEASE_LTO='false'
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS='64'
$env:CARGO_PROFILE_RELEASE_INCREMENTAL='true'
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL='2'
cargo build --locked --offline --release --jobs 4 --target-dir target/composition
python -B experiments/composition.py --modules --exe target/composition/release/aieda.exe --out build/modules-repeat
python -B experiments/composition.py --audit output/composition-modules/bus/package
python -B experiments/composition.py --audit-edit output/composition-modules/swap
```

[实测索引](../output/composition-modules/summary.json)记载调用前后的 SHA-256。程序为 `faa801626695beecd1342334e03be54f8ba493c18f8842d5a4cdd18303db68ce`，339 份库 JSON 的路径和文件摘要合计为 `c3edc95d9ae90bd2e438261bc9ba8149901463e06cc0553ce34f4528e4c2b3de`。两次运行九份直接交付的收据逐字节一致。此构建用于开发测量，正式 Windows 便携包另走发布流程。

## 交付范围

[原始断点](../output/composition-modules/history.json)包括两层请求被四层门槛拦截，四层 RC 无物理绑定，电阻字符串参数被拒。最初布通后地网仍无探点。排针按板形分配到相对板边之后，独立 CAM 发现 AOUT 存在 15 µm 的同网铜缝。接入既有表层修复后实测消失。保留四层试验的内层余铜失败和铜平衡未知。

程序沿用 `hardware_project → brief.instances`、层级网表、器件封装、叠层和钻孔策略、自动摆放、布线、表层修复、测试点与交付包。所有外形和引脚来自本地记录，实例不接受坐标或铜线。独立脚本从固定版本模块和原始器件重新推导端子、局部网、NC、电源和去耦，查验图纸、贴装清单、Gerber、钻孔和测试点。无布线过孔时逐孔证明全部为器件引脚，过孔盖油净距记为空。存在过孔却删除测量值会被拒绝。

|声明和原始包|件数 / 引脚 / 网络|孔数|探点|制造负例拒绝数|
|---|---:|---:|---|---:|
|[双路 RC](../examples/composition/passive.json) · [交付](../output/composition-modules/passive/package/receipt.json)|6 / 16 / 5|8|GND|22|
|[排针与终端电阻](../examples/composition/termination.json) · [交付](../output/composition-modules/termination/package/receipt.json)|2 / 6 / 3|4|GND|22|
|[双运放缓冲](../examples/composition/buffer.json) · [交付](../output/composition-modules/buffer/package/receipt.json)|4 / 18 / 5|8|GND、V5|23|
|[外部 UART 驱动 RS-485](../examples/composition/bus.json) · [交付](../output/composition-modules/bus/package/receipt.json)|8 / 30 / 7|26|DIR、GND、V5|26|

每个目录有简报、可编辑的 `input.json`、原理图 JSON 和 SVG、PCB、BOM、CAM、`audit.json` 和完整复核证据。程序简报的独立状态起始为 UNKNOWN，独立复核按同一修订单列。9 次生成包含撤销后重复的基线，合计 8 个不同的直接交付修订。9 次生成及 6 次编辑的连通性、几何、CAM、M09、M10、M11 均为 PASS。未验证负载、信号质量、温升、环路稳定性、器件全工况额定值、厂商特定工艺或实物。两份旧混合板的 M09 仍为 UNKNOWN，新程序冷算双路 MCU＋ADC 的同项为 PASS，见[回归记录](../output/composition-modules/regression.json)。

旧 `buffer@1.0.0` 把 7 脚输出直接接地。按 [TI TLV900x Rev R 第 8 页](https://www.ti.com/lit/ds/symlink/tlv9002.pdf) 与本地管脚表，保留旧版并增加 [1.0.1](../library/modules/buffer/1.0.1.json)。两路同相输入共享 IN，第二路 6、7 脚局部反馈，外部只用第一路输出。第二路的输入负载需计入应用设计。实测运放和收发器的顶层去耦路径上界为 2.0 和 2.4 mm，各自库约束上限为 4.5 mm。

## 修改与开销

现有 `review_move` 接受互斥的 `step.changes` 或 `step.shifts`。前者支持 set、bind、add、remove，使用原工程预算从声明重新生成。后者执行限定范围的局部布线。预览携带差异、风险和带修订校验的下一步。已经做过物理移动时须先撤销移动，避免重新生成覆盖人工修改。每次可撤销最近一次提交，任意历史通过原始请求和有序步骤冷放。

|修改与会话|变化|MCP 输入 / 输出字节|输入 / 输出 Token|累计毫秒|冷放毫秒|
|---|---|---:|---:|---:|---:|
|[换电阻](../output/composition-modules/value/edit/session.json)|fa_R1 从 10 kΩ 改成 1 kΩ，走线不变|2565 / 7753|907 / 2717|126|96|
|[交换输出](../output/composition-modules/swap/edit/session.json)|AOUT、BOUT 换端子，布线过孔从 0 到 2|2627 / 8078|933 / 2864|134|107|
|[加一级](../output/composition-modules/add/edit/session.json)|插入两件和 MID 网络|2757 / 8217|993 / 2964|153|109|
|[删一级](../output/composition-modules/remove/edit/session.json)|还原原声明和物理修订|2674 / 8105|972 / 2932|165|108|
|[换收发器](../output/composition-modules/driver/edit/session.json)|THVD1410DR 改成 THVD1450DR，铜线不变|2649 / 7754|973 / 2814|996|665|
|[局部移动](../output/composition-modules/moved/edit/session.json)|fa_R1 平移 100 µm，探点和无关走线不变|2521 / 9252|895 / 3247|85|72|

每行 6 次实际 MCP 调用，覆盖打开、预览、提交、读差异、撤销和关闭。会话、冷放的修订及收据绑定文件一致。五次声明修改还与直接改写输入后重建的全部 20 个文件逐项一致。局部移动按移动量和受影响网络独立比对。独立复核另耗 0.10 至 0.25 秒。21 个反例包括未列出的器件、双驱动、接地输出、缺去耦、错误供电角色、篡改焊盘、无来源外形、伪造资格、非法事务和过期提交。分压器所需 C2012X7R1C105K125AA 缺少该精确型号外形，拒绝自动代换。

同一双路 RC 请求经 CLI 调用一次，输入 1024 字节、348 Token。旧版 8.86 ms 返回错误，输出 160 字节、36 Token。新版 50.76 ms 返回简报，输出 892 字节、315 Token。另加 detail 的单次调用 50.63 ms，输入 1038 字节、352 Token，输出 18877 字节、6877 Token。均为本机单次样本，Token 采用 o200k_base。

本轮 Rust 共 14 个文件增加 841 行、删除 66 行，包含通用内核、结构化入口和测试。按板名新增的专用分支为 0。验证与实验 6 个文件增加 792 行、删除 22 行。器件连接修订和示例单列。Windows 运行 fmt、Clippy 全目标零警告、锁定离线全套测试，723 通过、0 失败、1 忽略。

[后续断点](../output/composition-modules/boundaries.json)保留控制器加探点、控制器加 RS-485、控制器加 ADC、CAN 和 RS-485 的实际输入及拒绝原因。外部 UART 接口通过不能证明 MCU 已绑定 TX、RX、DIR，也不能证明 3.3 V 供电和复用冲突已验证。

## 两层组合复验

20 份开发声明中 19 份写出工程并通过六项独立复核。唯一受阻的是 MCU 加双通道 ADC，两层版的 NRST 开路。四层双路和四路均复现原交付。程序 SHA-256 为 `84f8fa55d02804aba5e1d087fd991c7e784fd1d5130b4c3ff451a6d50513837c`，347 份库 JSON 的合计摘要为 `aa1d3c4e7736fe801066d9eb51c27ca07c4daa60187d1855e38001f456a767ca`。旧程序摘要为 `1e33d8b7e62192076e3ce4d55c5ff3e2ccd5c655ce3f12d79c7a89e7996018eb`。

[声明和程序摘要](../output/composition-modules/two-face/freeze.json)固定 20 份两层声明。它们覆盖现有电路和接线变化，板型有重复。开发实验沿用 `hardware_project.brief.instances`，不增加公开题数量。[逐项结果和调用成本](../output/composition-modules/two-face/summary.json)把四层对照、旧程序、修改和拒绝请求分开记录。

### 复现

使用上文的 PowerShell 编译参数和独立回读依赖。历史回读无需重新布线，重算使用新输出目录。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/two-face
python -B experiments/composition.py --modules --two-layer --exe target/composition/release/aieda.exe --out build/two-face-repeat
python -B experiments/composition.py --audit-edit output/composition-modules/two-face/bus_filter
```

有 `9a4c0f87` 对应的旧程序时，在重算命令追加 `--before` 和旧程序路径即可复现原始阻断。两个程序读同一份本地库。新增的三份定义与旧修订并存，实验声明逐一锁定版本。简报在写包时仍标注独立复核 UNKNOWN。独立脚本对每份已交付工程重读收据、可编辑原理图、引脚归属、BOM、贴装、铜层和钻孔，并另报几何、CAM 和 M09 至 M11。分支修改还核对重新生成的包、修改摘要和撤销后的父修订。

### 首先检查工艺和引脚

* [RS485 方向控制加 RC](../output/composition-modules/two-face/bus_filter/input.json) 先检查新增探点、引线与同网铜线之间的窄缝。搜索保留首个符合接触条件的解，用剩余预算比较候选。只有显式钻孔压力下才启用这项偏好。它不能替代最终制板文件的独立复核。
* [缓冲器输出接 RC](../output/composition-modules/two-face/buffer_load/input.json) 将原有接缝修复扩展到单组去耦，修复后重查顶层旁路约束。原回读留有两处窄缝和一个封闭铜腔。
* 反相、同相和低通模块的 `1.0.0` 都把第二路输出接地，仍然拒绝。根据 [TLV9002IDR 的引脚记录](../library/TLV9002IDR.json) 新增 `1.0.1`，以外部 BIAS 驱动 5 脚，6、7 脚闭合反馈。三份新声明在旧程序上均因顶层旁路不成立而失败。现在对第一轮走线查旁路，必要时使用同一余量重新布线。共模范围、负载、稳定性和滤波器响应需要另行验证。
* [双通道采集](../output/composition-modules/two-face/dual/input.json) 只把标准声明的层数从 4 改成 2。独立 ADC 保留电源口和 SPI 插座，嵌入模块复用主机的电源和 SPI。板材取自[双面板规则](../library/laminate/two_layer.json)，铜厚各 35 µm，介质 1530 µm，钻刀、成孔和焊盘分别为 390、350 和 740 µm。没有内层平面，供电也必须通过实际铜线连通。多端电源网允许接入已有导线端点，保留显式电气节点。不同层的同坐标不能代替过孔。三层声明、两层声明夹带四层铜厚均被拒绝。


### 结果和局限

| 对象 | 交付和回读 | 尚待验证 |
|---|---|---|
| 两层，5 份基本声明与 14 份派生声明 | 19 份工程均已生成网表、可编辑原理图、BOM、PCB、贴装表和 CAM。逐项复核 L2、几何、CAM、M09、M10、M11 均 PASS | 仍标记 `application_unverified`。未验证增益、带宽、RS485 方向切换时序、负载和温升 |
| 两层，MCU 加双通道 ADC | 46 件，28/29 网连通，复位网开路。没有制造输出，独立复核 UNKNOWN | 先处理布线。电源与温升状态为 `input_open` |
| 四层，[双路](../output/composition-modules/two-face/four/audit.json) 与 [四路](../output/composition-modules/two-face/quad_check/audit.json) | 46 件 29 网变为 60 件 37 网，两份六项复核均 PASS。收据及各 24、25 个条目与 [原双路](../output/composition-process/dual/package/receipt.json) 和 [原四路](../output/composition-process/quad/package/receipt.json) 逐字节相同 | 复核已有工况的一致性，未独立求解热场 |

四路由 `second_bank` 添加一组 `sar_pair`，在主控侧扩充片选，接入 CS3、CS4 和 IN3、IN4。尺寸和四层板材保持不变。两层的 19 份交付包括无源链、分压与滤波、缓冲与运放、RS485 和单独控制器。声明有重复使用的基础电路，未估算未知板型的通过率。

[旧 RS485](../output/composition-modules/two-face/before/independent.json) 与 [旧缓冲器](../output/composition-modules/two-face/before_load/independent.json) 的 M09 都是 UNKNOWN。新 RS485 保持板源中布局、原理图、过孔不变，V5 底面测试点位移为 (+50, −50) µm，两处 122.21 µm 窄缝消失。DIR 的一处折线调整后省去 775 µm 补铜，线段从 24 变为 23。[缓冲器](../output/composition-modules/two-face/buffer_load/package/source.json) 两处地线折角调整消除了 40、127 µm 的窄缝和一个封闭铜腔。三种运放的 1.0.0 定义和两种非法层叠共五个反例全部拒绝。

两次结构修改都沿用 `bind` 和 `add`。分别打开父修订、预览、提交、读取差异、撤销、关闭。每次增加一个电阻和一个电容，改变 3 条网络的端点，重新编译，20 个文件中 18 个有变化。每次冷算的 20 个文件均与直接生成的子设计一致，分支修订与预览、提交一致，撤销恢复原修订。

| 会话 | 改变的网络 | 父修订与撤销 | 预览、提交与冷算 |
|---|---|---|---|
| [缓冲器输入加 RC](../output/composition-modules/two-face/buffer_filter/edit/session.json) | FILTERED、GND、IN | `629dc2be0627` | `badfbb195bc7` |
| [RS485 方向端加 RC](../output/composition-modules/two-face/bus_filter/edit/session.json) | CONTROL、DIR、GND | `a2fcfb99d52b` | `db96b5c9634d` |

### 采集板的第一个断点

原程序报 `E_HDI four-layer assembly envelope`。[中间版本记录](../output/composition-modules/two-face/history/history.json)保留了去掉层数限制后，嵌入 ADC 被当作独立板并带入多余连接器的 `E_MIXED ADC members`，以及仅连接电源网焊盘时 GND、SDATA 同时开路的 27/29 结果。另一次减少串口的尝试仍有两网未通。

[本次最优候选](../output/composition-modules/two-face/dual/blocked.json)起初还有 NRST 和 SDATA 开路。局部重排 SCLK 和两条开路网后，SDATA 连通。NRST 的 C10.1 到 R3.2 在该网的 32,000 次搜索内未连通。这个结果不能证明物理上无解。在同一 MCP 会话内，按返回的 `next` 发起 `project_read`，把 `diagnostic.nets` 设成回复中的 `open`。[只读复核](../output/composition-modules/two-face/dual/ports.json)找到了与原理图相符的 5 个焊盘，候选板摘要一致，状态继续为 blocked。

### 成本

一次实测，Token 按 `o200k_base` 统计。简报合计包含失败调用。编译、详细重算、额外 MCP 会话、四层对照、旧版和冷算分别列出。独立复核计入对应交付或冷算行的最后一列。旧版和本版使用相同输入和 CLI 参数形式，输出目录名长度会影响回复字节。四层四路对照与矩阵并行执行。各行是调用时间，未据此推断整体加速。

| 操作 | 调用 | 字节 入 / 出 | Token 入 / 出 | 调用秒 | 独立复核秒 |
|---|---:|---:|---:|---:|---:|
| RS485 加 RC 旧 | 1 | 1,224 / 1,049 | 419 / 354 | 0.265 | 0.304 |
| RS485 加 RC 新 | 1 | 1,224 / 1,053 | 419 / 354 | 0.307 | 0.428 |
| 缓冲器输出加 RC 旧 | 1 | 1,027 / 1,054 | 350 / 357 | 0.120 | 0.156 |
| 缓冲器输出加 RC 新 | 1 | 1,027 / 1,053 | 350 / 348 | 0.085 | 0.174 |
| 两层 20 份简报合计 | 20 | 21,723 / 20,424 | 7,409 / 6,753 | 25.905 | 6.755 |
| 其中两层双路简报 | 1 | 1,027 / 436 | 350 / 112 | 22.508 | — |
| 两层双路完整详情 | 1 | 1,041 / 527,894 | 354 / 206,700 | 22.028 | — |
| 两层双路单独编译 | 1 | 459 / 8,850 | 167 / 3,044 | 0.008 | — |
| 四层双路对照 | 1 | 1,027 / 1,151 | 350 / 383 | 31.300 | 2.501 |
| 四层四路对照 | 1 | 1,241 / 1,233 | 435 / 414 | 80.002 | 4.091 |
| 缓冲器 修改会话 | 6 | 2,686 / 8,276 | 952 / 2,918 | 0.151498 | — |
| 缓冲器 冷算 | 1 | 1,316 / 884 | 464 / 347 | 0.115 | 0.165 |
| RS485 修改会话 | 6 | 2,879 / 8,285 | 1,046 / 2,963 | 0.926035 | — |
| RS485 冷算 | 1 | 1,508 / 884 | 541 / 356 | 0.641 | 0.336 |
| 两层双路 MCP hardware_project | 1 | 1,139 / 716 | 383 / 204 | 24.757566 | — |
| 两层双路 MCP project_read | 1 | 266 / 743 | 91 / 274 | 0.000286 | — |

### 复位网与地线的阻挡对照

[回归测试](../src/hdi/carrier/fanout/stalled.rs)从已归档的开路候选重建 46 件的布局和 29 网的铜图。只在测试进程内逐一移除其他网络的走线、过孔，始终保留器件焊盘。原声明、原始候选和生产求解器均未改动。

```powershell
cargo test --locked --offline --bin aieda stalled_signal -- --nocapture
```

对每个焊盘找最近的同网焊盘，每次查询最多用 8,000 次搜索。保留全部铜线时，U2.7 和 R3.2 分别搜索 32、386 次后就没有路径可继续，J2.5 则达到 8,000 次上限。C10.1 与 S1.1 两个方向都能连通。逐一移除 28 张网的布线，只有移除 GND 后，五次独立查询才全部找到路径。

接着去掉重复边，把四条支路逐条写入同一铜图，各支路共同使用原来的 32,000 次额度，共用 7,986 次。此时整板仍有 GND 开路。恢复原有 GND 时，148 段地线中有 18 段与这棵树冲突，6 个地过孔中有 2 个冲突。整板校验首先报顶面地线间距不合格。这个对照定位了当前布线的阻挡，不能证明只有这一种解，也不能证明所有走法都与地线冲突。没有制造包。测试自身在 debug 模式运行 0.68 秒，不计入日常调用。

现有[局部换网](../src/hdi/carrier/compose/repair.rs)只动普通信号，地线有单独线宽，始终被固定。下一轮先给受阻引脚预留出口，再只重连冲突的电源分支，保留原线宽、地线端点和过孔要求，并对整个铜图重新做间距、连通、电压降和制造复核。任何一项未通过都保留原候选。

### 后续顺序

1. 优先检查多端网每个焊盘的合法出口、过孔落点和邻近阻挡。只对受阻区域尝试局部调整，沿用原预算。用同一份 88 × 52 mm 声明要求 29/29 连通，再验收原理图、CAM 和独立复核。
2. 在另一份端口或通道数变化的声明上复测，检查修改、冷算和撤销。同时重放两层接口与四层采集对照。保留失败记录，避免给单个元件、网络或样题设坐标与走线。
3. 布线和回读通过后再评估电热工况和有板材来源的铜厚选项。USB、BGA、综合板仍缺制造证据，DDR 仍未连通。冻结十题 L3 为 6/10，完整修改回滚 2 块，保留原始 UNKNOWN、FAIL、UNSUPPORTED 和封存盲题。本轮不计入公开成绩，未做 L4、实物或认证验收。

开发程序 `3a106000` 相对 `9a4c0f87`，按文件归类并计入单元测试，通用探点、布线与模块物理求解改动 +228/−24 行，模拟、混合采集与声明绑定改动 +79/−18 行。未增加按题名分支。新增三个兼容模块修订。复用既有验证入口和独立判据，Python 编排改动 +341/−10 行。该程序对应的 Rust 全量回归通过 776 项，原有 1 项忽略。后补的阻挡对照增加 104 行测试代码和测试模块声明。包含该项的全量回归通过 777 项，0 项失败，原有 1 项忽略。

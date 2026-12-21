# 两层模块的实际交付与可撤销修改

复验模块内的子实例、级联滤波和 RS-485 端接，见[嵌套模块工程](nested-projects.md)。

[按料号和引脚直接连接器件](catalog-projects.md) 与版本化模块共用同一份声明、修改和验证流程。

[两层模块修改的确认耗时与热点来源](#两层模块修改的确认耗时与热点来源) 四组修改都通过独立回读、冷算和撤销。双路改四路的确认从 84.76 秒降至 0.36 秒。四路 80 mA 与双路加 CAN 仍超温。

[两层四通道的空腔修复与独立温场复算](#两层四通道的空腔修复与独立温场复算) 5 V、10 mA 和 20 mA 四通道开发板均已生成工程并通过六项独立复核，80 mA 仍超温。双路改四路完成冷算和撤销。

[两层分轨和四通道采集的多网重布](#两层分轨和四通道采集的多网重布) 已将两种 5 V、80 mA 设计分别接通至 30/30、37/37 网，均仍超温。分轨 10 mA 工程通过六项独立复核，修改后 23 个文件冷算一致，撤销恢复父修订。

[两层采集板的联合重布与电热复验](#两层采集板的联合重布与电热复验)已接通原始双通道板。5 V、80 mA 仍超温，三个不同供电或负载的对照有独立回读。后续[复用父修订布局](#在模块修改中复用父修订布局)缩短了负载修改的预览和提交时间。

前一轮[两层组合复验](#两层组合复验)覆盖 20 份两层声明、两份四层对照、两次结构修改和五个拒绝反例。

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

现有 `review_move` 接受互斥的 `step.changes` 或 `step.shifts`。前者支持 set、bind、add、remove，使用原工程预算从声明重新生成。后者执行限定范围的局部布线。预览携带差异、风险和带修订校验的下一步。已经做过物理移动时须先撤销移动，避免重新生成覆盖人工修改。每次可撤销最近一次提交，任意历史通过原始请求和有序步骤冷放。对存续器件要求保留原位置时，可以在 `changes` 同级加 `keep_placement: true`。参见[保留位置时的修改、冷算和失败](atlas-retention.md)。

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

## 两层采集板的联合重布与电热复验

**原始 5 V、80 mA 的双通道板已从 28/29 变为 29/29 网连通，温升仍超限，没有制造包。** 先前 19 份可交付声明逐字节复现原收据，原组仍为 19/20。另有三个改变供电或负载的开发对照交付成功。三者均有独立回读和工程文件，不替换原声明。

- [程序和声明摘要](../output/composition-modules/joint/freeze.json)记录原 20 份输入与四份供电对照。[拓扑对照](../output/composition-modules/joint/topologies.json)另锁定两份后续输入。[结果与费用](../output/composition-modules/joint/summary.json)分栏记录三组实验、四层对照、修改和拒绝。开发程序 SHA-256 为 `3e6c63de41215e65268bf1750fe8a5bbf9ee7b17cabf8a17b5db4a836c777494`。与前轮相同的 347 份库 JSON 合计摘要为 `aa1d3c4e7736fe801066d9eb51c27ca07c4daa60187d1855e38001f456a767ca`。没有改库或增加另一套设计入口。
- [原始输入](../output/composition-modules/joint/dual/input.json)沿用 `hardware_project → brief.instances`。主机与双路采集共享 VIN、GND、SCLK 和 SDATA，两条独立片选。电路包括 STM32F103C8T6 和两颗 ADS7866IDBVR，46 件、29 网。板框 88 × 52 mm，两面各 35 µm 铜，电源输入 5 V ±5%，外部负载 80 mA，环境温度上限 45 °C，温升上限 30 K。
- [阻断详情](../output/composition-modules/joint/dual/blocked.json)保存原网表、铜图、重布、探点、电热工况和未采用的加宽方案。原声明仅有分析证据，独立制造复核 UNKNOWN。简报区分产物、独立复核、风险和下一步。阻断时可以按 `next.retry_patch` 查看电源诊断。成功时按 `next` 运行独立回读，生成器自身仍报 `independent_review: UNKNOWN`、`application_unverified`。
- [14 次预研](../output/composition-modules/joint/history/trials.json)单列旧程序的探索结果。保留[刚接通的双路板](../output/composition-modules/joint/history/joint-run/detail.json)和[10 mA 的 M09 未知项](../output/composition-modules/joint/history/io10/audit.json)。其它预研保留输入、简报和已执行的检查摘要。旧简报中的路径只对应当时运行目录。

### 从局部重布到可交付对照

上一轮信号单独重布找不到出口，去掉地网后恢复原铜又会冲突。本轮在既有拆线修复后，允许一条多端信号网和回流网一起求解。仅适用于无内层平面、无耦合和差分约束的两层板。要求只剩一条 3 至 12 端的普通开路网，受保护网络不参与。由线宽与两侧间隙得到搜索步长，用焊盘、过孔和同层线端构图。只移除阻挡及无端点的地线碎段，按连通分量回接。整板、电气端点、旁路和时钟约束都复核通过才替换原铜。

1. 本板步长 450 µm。NRST 和地网搜索各展开 5,948 和 8,062 次，分别低于每网 32,000 的预算。移除 15 段地线并回接 8 个分量。联合重布这一步保留其余 27 网和原有 6 个地过孔。后续接缝、工艺和探点处理会另行改动铜图。锁定地网、没有尝试额度、搜索预算不足或旁路复核失败时，测试确认输入完整保留。
2. 同网工艺检查在插入探点之前识别下层地线窄缝和上层复位线铜腔。57 次候选检查后两处清除。预估外层铜平衡仍未满足全部 15% 条件。未在两层板上调用依赖内层平面的桥接策略。最终铜图另做独立检查。
3. 温升过高时，从热点器件的功耗引脚找出供电网，在两面有限范围内尝试加宽，最多检查 192 段。每次检查净距与同网铜缝。重新插入探点并计算四个工况，超限则拒绝替换。所有交付的两层混合板另算两档细网格。没有提高温升限值或凭模型添加新叠层。

| 两层双通道声明 | 500 µm 网格最高温升，K | 250 / 400 µm 网格，K | 产物与复核 |
|---|---:|---:|---|
| [5 V ±5%，80 mA](../output/composition-modules/joint/dual/build.json) | 75.37，加宽试算 47.26 | 加宽试算 57.10 / 47.44 | 超限，无包，UNKNOWN |
| [5 V ±5%，10 mA](../output/composition-modules/joint/load10/audit.json) | 23.88，未加宽 | 24.15 / 21.60 | 已交付，六项 PASS |
| [5 V ±5%，20 mA](../output/composition-modules/joint/load20/audit.json) | 31.23 → 20.47 | 24.29 / 20.52 | 已交付，六项 PASS |
| [4.10 V ±2%，80 mA](../output/composition-modules/joint/rail410/audit.json) | 37.90 → 24.49 | 29.21 / 24.53 | 已交付，六项 PASS |
| [4.25 V ±5%，80 mA](../output/composition-modules/joint/rail425/blocked.json) | 47.74，加宽试算 30.47 | 未算 | 超限，无包，UNKNOWN |

电源对照在主机和采集模块同时改输入参数。4.10 V 对照同时收紧输入容差，最紧的已算余量仅 0.79 K。六项指 L2、几何、CAM、M09、M10 和 M11。独立脚本核对原始声明、引脚、负载、可编辑图纸、BOM、贴装、Gerber、钻孔和工艺。温度由 Rust 模型计算，尚未独立求解热场，也未做实物测温。三份工程均没有网格收敛或生产资格结论。

### 厚铜能否跨过 30 K

[原铜图和加宽后的探点重建和计算](../output/composition-modules/joint/dual/foil.json)与[两个细网格](../output/composition-modules/joint/dual/mesh.json)均使用原 5 V、80 mA 的最高温升工况，输入取 5.25 V。下表为模型温升，单位 K。加宽方案仅为拒绝候选的重建，原铜图不变。

| 铜图和网格 | 每面 35 µm | 每面 70 µm | 每面 105 µm |
|---|---:|---:|---:|
| 原铜图，500 µm | 75.37 | 57.50 | 49.60 |
| 加宽 180 段，500 µm | 47.26 | 34.44 | 28.97 |
| 加宽 180 段，400 µm | 47.44 | 35.02 | 31.36 |
| 加宽 180 段，250 µm | 57.10 | 44.07 | 38.37 |

铜厚增加有助降温，105 µm 的粗网格结果不能支持放行。两个更细网格均超过 30 K，网格差异仍大。[两层板材记录](../library/laminate/two_layer.json)只覆盖 35 µm。沿用 `rail_audit` 的 `slices` 模型，传 `foil_sensitivity_um: [70,105]` 可在已验证的双面板上另算。保持铜轮廓、孔壁镀厚、钻孔、总厚 1.6 mm 和负载不变，调整芯材厚度。单独计算的标称结果与开启对照时的标称字段完全相同。假设叠层不给制造资格，也不写入工程。

### 用相同程序改变拓扑与参数

- 分轨对照沿用主机 `1.1.0` 的独立输出选项。[两层分轨](../output/composition-modules/joint/split80/blocked.json)变为 50 件、26/30 网连通，BOOT0、BOOT1、CS1 和 STATUS_N 开路。另一份[两层四路](../output/composition-modules/joint/quad_two/blocked.json)增加第二个双路实例并扩展片选及输入，60 件、33/37 网连通，BOOT0、CS4、GND 和 SDATA 开路。两份都保持 5 V、80 mA、原板框和工艺，供电状态为 `input_open`，均无制造包。相同[四层双路](../output/composition-modules/joint/four/audit.json)和[四层四路](../output/composition-modules/joint/quad_check/audit.json)分别交付 46 件 29 网和 60 件 37 网，六项 PASS，逐字节复现前轮收据。
- [负载修改会话](../output/composition-modules/joint/load20/edit/session.json)只改 `cpu.external_ma`，从 10 调到 20。BOM、位置和网表保持不变，仅 VIN、VCC、GND 的铜图改变，包含两面 Gerber 在内共 8 个文件变化。冷算的 22 个收据索引文件与直接生成的文件逐项一致，分支修订 `cf77825b` 撤销后恢复 `96ebf8d3`。可直接查看[可编辑原理图](../output/composition-modules/joint/load20/package/schematic.json)、[PCB 与连接](../output/composition-modules/joint/load20/package/design.json)、[BOM](../output/composition-modules/joint/load20/package/cam/BOM.csv)和[CAM 清单](../output/composition-modules/joint/load20/package/cam/manifest.json)。
- [缓冲器](../output/composition-modules/joint/buffer_filter/edit/session.json)和[RS485](../output/composition-modules/joint/bus_filter/edit/session.json)各改一次端口并新增 RC，实际增加电阻、电容并改变三条网。两份冷算各 20 个文件均一致且可撤销。三次修改各走六次既有 MCP 调用，独立复核均为六项 PASS。
- 十个拒绝请求覆盖三个接地输出的旧模块版本、三层板、铜层数不符、降序、重复、超范围、空铜厚对照和直接伪造 105 µm 叠层。另有两份电热超限、两份布线失败单独保留。

### 成本与复验

按原始输入和调用方式比较。两轮二十份输入摘要完全相同，简报中的输出目录不同。日常简报总用时增加 10.04 秒，其中双路原声明增加 8.75 秒，已走到探点和电热复核。详情、独立复核、额外对照、MCP 会话与冷算另列。Token 使用 `o200k_base`。两组对照部分并行，表中是逐次调用墙钟时间之和，不能相加作为整轮耗时。横线表示未计入或无数据。

| 调用 | 次数 | 字节入 / 出 | Token 入 / 出 | 调用秒 | 独立秒 |
|---|---:|---:|---:|---:|---:|
| 上轮同组 20 份简报 | 20 | 21,723 / 20,424 | 7,409 / 6,753 | 25.905 | 6.755 |
| 上轮其中双路原声明 | 1 | 1,027 / 436 | 350 / 112 | 22.508 | — |
| 上轮双路详情另计 | 1 | 1,041 / 527,894 | 354 / 206,700 | 22.028 | — |
| 本轮同组 20 份简报 | 20 | 21,723 / 20,532 | 7,409 / 6,788 | 35.949 | 6.127 |
| 本轮其中双路原声明 | 1 | 1,027 / 599 | 350 / 166 | 31.255 | — |
| 本轮双路详情另计 | 1 | 1,041 / 380,093 | 354 / 149,350 | 25.990 | — |
| 双路单独编译 | 1 | 459 / 8,851 | 167 / 3,045 | 0.008 | — |
| 四层双路对照 | 1 | 1,027 / 1,148 | 350 / 382 | 28.905 | 2.586 |
| 四层四路对照 | 1 | 1,241 / 1,256 | 435 / 418 | 84.088 | 4.145 |
| 5 V 10 mA | 1 | 1,027 / 1,312 | 350 / 426 | 14.827 | 2.305 |
| 5 V 20 mA | 1 | 1,027 / 1,486 | 350 / 491 | 33.224 | 2.174 |
| 4.10 V 80 mA | 1 | 1,103 / 1,484 | 382 / 488 | 40.300 | 3.599 |
| 4.25 V 80 mA | 1 | 1,105 / 601 | 382 / 166 | 32.930 | — |
| 4.25 V 80 mA 详情另计 | 1 | 1,119 / 380,249 | 386 / 149,409 | 26.340 | — |
| 两层分轨 | 1 | 1,057 / 568 | 357 / 160 | 10.488 | — |
| 两层分轨 详情另计 | 1 | 1,071 / 412,850 | 361 / 161,390 | 10.618 | — |
| 两层四路 | 1 | 1,241 / 457 | 435 / 121 | 36.650 | — |
| 两层四路 详情另计 | 1 | 1,255 / 795,904 | 439 / 314,681 | 35.422 | — |
| 探点重建与厚铜对照 | 7 | 587,958 / 109,000 | 237,449 / 43,172 | 18.615 | — |
| 声明与叠层拒绝 | 10 | 429,783 / 1,631 | 173,515 / 367 | 0.178 | — |
| 缓冲器 修改会话 | 6 | 2,686 / 8,278 | 952 / 2,918 | 0.169833 | — |
| 缓冲器 冷算 | 1 | 1,316 / 884 | 464 / 347 | 0.146 | 0.226 |
| RS485 修改会话 | 6 | 2,879 / 8,285 | 1,046 / 2,963 | 0.942213 | — |
| RS485 冷算 | 1 | 1,508 / 884 | 541 / 356 | 0.758 | 0.544 |
| 负载 修改会话 | 6 | 2,544 / 7,928 | 909 / 2,812 | 73.783757 | — |
| 负载 冷算 | 1 | 1,293 / 882 | 460 / 351 | 45.498 | 2.404 |

沿用本页开头的 Windows 开发构建设置，按[复现](#复现)设置 Python 依赖路径和单线程变量。重算要求新目录。既有回读命令可直接读取历史工程，校验收据、铜图、修改与拒绝记录，重新求解电热需运行完整实验。

```powershell
cargo test --locked --offline --bin aieda hdi::carrier::fanout
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/joint
python -B experiments/composition.py --audit-edit output/composition-modules/joint/load20
python -B experiments/composition.py --modules --two-layer --exe target/composition/release/aieda.exe --out build/joint-repeat
```

相对 `a1e58935`，按文件归类并计入测试，通用搜索、联合重布和电源分析 +437/−22 行，混合采集工艺与简报适配 +31/−7 行，Python 验证编排 +286/−51 行。复用已有层级声明、工艺策略、独立判据和修改会话。按题名、特定网络名或固定布线坐标新增的生产分支为零。Rust 全量回归 779 通过、0 失败，原有一项需要单独准备冻结数据的试验继续忽略。

### 后续工作及验收条件

1. 先解决多网竞争。以分轨和四路的真实失败为输入，从端口出口和阻挡关系生成局部候选，保留无关铜和原预算。进入制造复核的条件为完全连通且满足旁路、时钟、工艺和探点约束。
2. 保持原 5 V、80 mA 和 30 K，比较电源拓扑和散热铜的有效性。优先核对网格差异与热源分配。厚铜在取得可追溯的板材及蚀刻规则前只做模型对照。只有同一修订的全工况、几何与独立制造回读都完成，才改变交付结论。
3. 加速修改时先量化重复开销。[后续实测](#在模块修改中复用父修订布局)已完成第一组对照。负载预览与提交分别为 31.75 和 29.73 秒。只复用可按父修订、库摘要、操作和工况重新校验的中间结果。用冷算逐文件一致、篡改拒绝和撤销验证，继续报告实际时间与 Token。

本组为开发实验，公开十题仍为 L3 6/10，完整修改回滚 2 块。USB、BGA、综合板的制造缺证和 DDR 未连通保留，盲题封存。没有新增 L4、实物、认证或正式发布结论。

## 在模块修改中复用父修订布局

同一份 10 → 20 mA 修改，旧程序预览和提交分别重新摆放与布线。新程序六次实际 MCP 调用共 **65.15 秒**，比原来的 73.78 秒减少 8.63 秒（11.7%）。其中预览与提交合计由 61.48 秒降至 44.35 秒。打开工程则从 12.30 秒增至 20.80 秒。两次都从头打开，新版运行时另有编译检查和回归在运行。这里报告本机各一次会话的墙钟时间，未隔离负载波动。比较保留了调用次数和输入，响应新增 `layout_reused` 字段。

[原会话](../output/composition-modules/joint/load20/edit/session.json)和[复用会话](../output/composition-modules/joint/load20/reuse/session.json)都使用同一父修订、改动和库。第二份[程序摘要和实测结果](../output/composition-modules/joint/load20/reuse/result.json)单列。其 SHA-256 为 `4a8225515fbbb6da5709c32e639edf0fd4fe5bf16e3da0c809fa92c1eb9ee0df`。保留了第一份程序生成的 28 份声明记录。第二次只定向测量修改、冷算和超温拒绝，并用更新后的脚本复核旧记录。

1. 打开工程并完成组包后，原样保留当前混合采集板的一份初始布局，增加了这部分会话内存。它只属于该修订，预览不留候选板。若上轮做过热修复、尝试过其它候选或解不完整，不保留这份布局。
2. 再次编译模块时，先按新声明重建电路、引脚和工况。只有当前父修订、物理布局请求、HDI 器件库摘要、所有去耦与模拟路径约束都匹配，预览和携带期望修订的提交才可能复用。保留完整几何和链路检查，重新求解探点、供电、加宽、细网格和制造输出。布局输入、库摘要或路径约束不匹配时回到完整求解。
3. 直接提交且没有期望修订、冷算回放、独立生成都不依赖这项复用。新旧预览、提交和冷算修订一致，撤销后恢复原父修订。冷算的 22 个文件和收据逐字节复现。独立回读六项 PASS。另测[把 10 mA 改回 80 mA](../output/composition-modules/joint/load20/reuse/rejected.json)，与原始超温输入完全一致，预览被拒绝。拒绝前后父修订的收据、设计、制造清单与文件摘要不变。

| 调用 | 次数 | 字节入 / 出 | Token 入 / 出 | 调用秒 | 独立秒 |
|---|---:|---:|---:|---:|---:|
| 旧程序六次调用合计 | 6 | 2,544 / 7,928 | 909 / 2,812 | 73.783757 | — |
| 旧程序其中打开 | 1 | 1,170 / 1,027 | 391 / 386 | 12.303651 | — |
| 旧程序其中预览 | 1 | 299 / 2,380 | 105 / 809 | 31.747913 | — |
| 旧程序其中提交 | 1 | 362 / 1,292 | 140 / 493 | 29.729158 | — |
| 旧程序独立冷算 | 1 | 1,293 / 882 | 460 / 351 | 45.498 | 2.404 |
| 新程序六次调用合计 | 6 | 2,544 / 7,975 | 909 / 2,824 | 65.150126 | — |
| 新程序其中打开 | 1 | 1,170 / 1,027 | 391 / 386 | 20.796179 | — |
| 新程序其中预览 | 1 | 299 / 2,403 | 105 / 815 | 24.273209 | — |
| 新程序其中提交 | 1 | 362 / 1,315 | 140 / 499 | 20.077024 | — |
| 新程序独立冷算 | 1 | 1,293 / 882 | 460 / 351 | 40.204 | 2.289 |
| 80 mA 拒绝及复查 | 4 | 1,890 / 3,480 | 650 / 1,304 | 35.644536 | — |

复验命令仍为本页的 `--modules --two-layer --audit output/composition-modules/joint`。用新程序重新测量时，下面的命令从第一阶段的提交提取原始修改记录，再对副本运行同样的请求。脚本会检查新旧程序读到的库摘要、实际输入和结果。已归档的复用目录不能重复写入。

```powershell
$dest = 'build/layout-repeat'
if (Test-Path -LiteralPath $dest) { throw 'Choose a fresh folder' }
New-Item -ItemType Directory -Path $dest | Out-Null
git archive --output=build/layout-repeat/input.tar 3057a231 output/composition-modules/joint
tar -xf build/layout-repeat/input.tar -C $dest
@"
from pathlib import Path
import composition as api
import module_trials as trials
root = Path('build/layout-repeat/output/composition-modules/joint')
trials.compare_parent_layout(root, api, Path('target/composition/release/aieda.exe').resolve())
"@ | python -B -
```

相对 `3057a231`，通用工程与修改会话按文件共 +60/−14 行，混合采集适配与单元测试 +128/−2 行，实验证据和对比编排 +87/−6 行。没有新增题名分支或器件修订。Rust 全量回归 781 通过、0 失败，原有 1 项忽略。本次加速不改变 5 V、80 mA 原板的阻断结论，也不提高公开验收等级。

## 两层分轨和四通道采集的多网重布

同一份开发程序接通了前次有四个开路网络的两块两层板。**5 V、80 mA 两块均超温，均未写出工程。** 另一个独立供电的 10 mA 设计写出了四页可编辑原理图、PCB、BOM、装配图和 12 个 CAM 文件。独立复核 M09、M10、M11、L2、几何、CAM 六项 PASS。这里只签收开发样例的数字产物。

- [程序与输入摘要](../output/composition-modules/multiple/freeze.json)和[拓扑输入摘要](../output/composition-modules/multiple/topologies.json)绑定 SHA-256 `4d588be7960c8661c94197e66d484dd8dd517a517de7cde6ad520b27113c3a11`。347 个库文件的合并摘要为 `aa1d3c4e7736fe801066d9eb51c27ca07c4daa60187d1855e38001f456a767ca`。复用 `hardware_project`、`spi_host`、`sar_pair`、原板框 88 × 52 mm、35/35 µm 铜、线宽和间距下限各 0.15 mm。每份请求预算 1800 秒、8192 MiB、8 个逻辑 CPU，人工编辑 0 次。
- [同输入旧程序实跑](../output/composition-modules/multiple/before.json)使用 `9bcee3f2` 的程序 `4a8225515fbbb6da5709c32e639edf0fd4fe5bf16e3da0c809fa92c1eb9ee0df`。两次的设计对象分别与更早的 [joint 失败归档](../output/composition-modules/joint/topologies.json)一致。新旧在重布前的搜索历史、原理图、器件位置、叠层和时钟布线相同。完成工艺调整后，两板在插入探点前各有 18 个网络保持原布线。
- [开发探索记录](../output/composition-modules/multiple/study.json)的 case 0、1 分别对应分轨和四路。局部原型按 60、135、192 次分组，得到全连通的候选次数依次为 0/0、4/2、1/2。原型仅使用公开开发失败，调参和验证存在样本重合，未测这 387 次的调用与 Token 成本。冻结后的工程实验单独记录成本。未接触盲题。

### 在原布局上重连

原先的联合重布只接管一条信号和受影响的回流路径。两块失败板各有多条信号断开，单次处理一条信号时，其余信号也会阻挡出口。现在普通搜索未成功时，对符合范围的两层板取 2 至 6 个开路网，复用原来的连通分组和多起点搜索。固定焊盘、时钟、顶层旁路和模拟路径。暂时允许候选挤占可移动线段或过孔，过孔冲突代价为线段的三倍。只移除冲突铜及失去端子的孤段，再把受影响的网络加入队列。保护已接通的分支。完整复查几何和约束通过后，才转入同一工艺、探点和电热流程。

两套策略共用原有候选名额，第一轮保留非地电源树，第二轮从原始失败板重新开始，允许移动远离旁路的供电支路。每轮至多 32 次出队，整板 350,000 次展开，每网 32,000 次，每次连接最多 8,000 次。失败的消耗也计入搜索记录。暂不处理差分、平面、已有探点或用户锁定布线。测试覆盖耗尽预算后的原板恢复。

| 新旧同声明 | 器件 / 端子 | 原连通 → 现连通 | 两轮各自的展开次数 | 过孔 / 探点 |
|---|---:|---:|---:|---:|
| [独立稳压输出](../output/composition-modules/multiple/split80/blocked.json) | 50 / 182 | 26/30 → 30/30 | 69,465，首轮成功 | 89 / 5 |
| [两组双路 ADC](../output/composition-modules/multiple/quad_two/blocked.json) | 60 / 213 | 33/37 → 37/37 | 142,284 失败，58,218 成功 | 106 / 4 |

分轨旧开路为 BOOT0、BOOT1、CS1、STATUS_N，四路为 BOOT0、CS4、GND、SDATA。[独立连通复算](../output/composition-modules/multiple/continuity.json)从器件姿态、端子、同层线段、金属化通孔和探点重新建图。两种拓扑各三个负载点，插入探点前后共 12 次，开路集合均为空。对 12 份副本各删一个过孔，复算都检出对应的断网。此检查只验证显式导通路径。没有 CAM 的设计仍保留制造回读 UNKNOWN。

### 工程、修改和剩余风险

[完整分组](../output/composition-modules/multiple/summary.json)包括原组 19/20、双路供电对照 3/4、四层对照 2/2、分轨与四路 1/6，合计 25/32 写出项目且六项 PASS。前次可写出的 24 个工程收据逐字节一致。额外一份[声明换序](../output/composition-modules/multiple/order.json)用于修改对照，不增加板型数量。

| 5 V ±5%，上限 30 K | 10 mA | 20 mA | 80 mA |
|---|---|---|---|
| 分轨双路，4 个工况 | 22.76 K，六项 PASS | 37.20 K，加宽试算 31.47 K | 123.91 K，加宽试算 101.92 K |
| 四通道，8 个工况 | 32.38 K | 44.36 K | 116.27 K |

表中温升取 500 µm 网格的最高值。分轨 10 mA 的 250 / 400 µm 复算为 17.62 / 16.59 K，仍有网格差异。四路的工艺预筛在 GND、NRST、VCC 留下疑点，加宽候选在 GND 检查处被拒。原双路 80 mA 仍为 75.37 K，加宽试算 47.26 K。[105 µm 厚铜模型](../output/composition-modules/multiple/dual/mesh.json)下的加宽候选在 250 / 400 µm 仍为 38.37 / 31.36 K。模型没有实测校准，厚铜没有可用的两层工艺凭据。

1. [分轨声明](../output/composition-modules/multiple/split10/input.json)生成[可编辑原理图](../output/composition-modules/multiple/split10/package/schematic.json)、[板源](../output/composition-modules/multiple/split10/package/design.json)、[BOM](../output/composition-modules/multiple/split10/package/cam/BOM.csv)、[制造清单](../output/composition-modules/multiple/split10/package/cam/manifest.json)。简报给出产物、`independent_review: UNKNOWN`、`application_unverified` 和可执行的回读命令。[独立结论](../output/composition-modules/multiple/split10/audit.json)绑定实际修订。独立回读能检查功率数据一致性，未独立求解温场。主机电平、基准与噪声、供电启动、装配和实物仍需验证。
2. [修改会话](../output/composition-modules/multiple/separate10/edit/session.json)从双路 10 mA 父修订 `96ebf8d3` 出发，原子地移除旧主机并添加同 ID 的 `spi_host` 1.1.0，指定 `external_rail=independent`。增加 U3、C13、C14、R7，46 件 29 网变成 50 件 30 网。VEXT 经 U3 单独供电，与 VCC 隔离。变更涉及七个网，重新生成布局布线。主机此时排在 ADC 之后，和主机在前的直接声明相比，原理图、PCB、走线、探点、工况及 12 份 CAM 一致。两份声明保留各自的来源修订。预览、提交和冷算同为 `99941a59`，23 个物理文件与同序直接生成结果逐字节相同，撤销恢复原父修订。
3. [分轨增载](../output/composition-modules/multiple/split10/rejected.json)和[扩展至四通道](../output/composition-modules/multiple/quad10/rejected.json)两次预览分别拒绝。后者只修改 CS 绑定并添加第二个 `sar_pair`，使用 CS3、CS4 和 IN3、IN4。拒绝前后父收据、设计、制造清单及文件摘要保持一致。该程序的修改会话仅报 `review not ready`，电热阻断原因取自相同目标声明的项目简报。另保留 10 份非法声明或叠层反例和 7 份超温工程。缓冲器、RS485 分别增加 RC，双路 10 → 20 mA，均完成预览、提交、独立回读、冷算和撤销。

### 多网重布的实测成本

原组对比使用 joint 存档，分轨与四路旧程序成本取自本次同机重跑。按 `o200k_base`，简报与按需详情分列。耗时为各次调用墙钟之和，多个项目有并行，环境负载未隔离。原始 80 mA 两块现在都会进入探点和电热计算，调用成本上升。独立秒只计已写出工程的外部复核。

| 调用 | 次数 | 字节入 / 出 | Token 入 / 出 | 调用秒 | 独立秒 |
|---|---:|---:|---:|---:|---:|
| 前次 20 份原组简报 | 20 | 21,723 / 20,532 | 7,409 / 6,788 | 35.949 | 6.127 |
| 本次 20 份原组简报 | 20 | 21,723 / 20,586 | 7,409 / 6,788 | 28.142 | 5.508 |
| 旧 分轨 80 mA 简报 | 1 | 1,057 / 568 | 357 / 160 | 13.589 | — |
| 旧 分轨 80 mA 详情 | 1 | 1,071 / 412,850 | 361 / 161,390 | 13.878 | — |
| 新 分轨 80 mA 简报 | 1 | 1,057 / 707 | 357 / 205 | 38.425 | — |
| 新 分轨 80 mA 详情 | 1 | 1,071 / 444,716 | 361 / 173,261 | 36.558 | — |
| 旧 四路 80 mA 简报 | 1 | 1,241 / 457 | 435 / 121 | 43.230 | — |
| 旧 四路 80 mA 详情 | 1 | 1,255 / 795,904 | 439 / 314,681 | 47.041 | — |
| 新 四路 80 mA 简报 | 1 | 1,241 / 589 | 435 / 164 | 121.489 | — |
| 新 四路 80 mA 详情 | 1 | 1,255 / 595,589 | 439 / 235,457 | 106.090 | — |
| 新 分轨 10 mA 简报 | 1 | 1,057 / 1,584 | 357 / 509 | 23.052 | 3.477 |
| 新 分轨 20 mA 简报 | 1 | 1,057 / 705 | 357 / 205 | 37.619 | — |
| 新 分轨 20 mA 详情 | 1 | 1,071 / 444,720 | 361 / 173,262 | 34.814 | — |
| 新 四路 10 mA 简报 | 1 | 1,241 / 587 | 435 / 164 | 100.031 | — |
| 新 四路 10 mA 详情 | 1 | 1,255 / 595,575 | 439 / 235,475 | 107.923 | — |
| 新 四路 20 mA 简报 | 1 | 1,241 / 588 | 435 / 164 | 99.856 | — |
| 新 四路 20 mA 详情 | 1 | 1,255 / 595,652 | 439 / 235,474 | 118.801 | — |
| 双路供电对照简报 | 4 | 4,262 / 4,892 | 1,464 / 1,571 | 129.691 | 8.711 |
| 四层双路及四路简报 | 2 | 2,268 / 2,410 | 785 / 800 | 115.184 | 7.137 |
| 原组与双路对照详情 | 2 | 2,160 / 760,342 | 740 / 298,759 | 54.277 | — |
| 双路编译 | 1 | 459 / 8,851 | 167 / 3,045 | 0.008 | — |
| 双路探点与厚铜对照 | 7 | 587,958 / 109,000 | 237,449 / 43,172 | 21.164 | — |
| 拒绝声明与无效叠层 | 10 | 429,783 / 1,631 | 173,515 / 367 | 0.172 | — |
| 分轨交换顺序简报 | 1 | 1,057 / 1,587 | 357 / 511 | 17.224 | 2.595 |
| 分轨增载 拒绝复查 | 4 | 1,920 / 3,480 | 645 / 1,302 | 57.188307 | — |
| 双路改四路 拒绝复查 | 4 | 2,128 / 3,480 | 745 / 1,304 | 133.071881 | — |
| 缓冲器增设 RC 会话 | 6 | 2,686 / 8,278 | 952 / 2,918 | 0.205546 | — |
| 缓冲器增设 RC 冷算 | 1 | 1,316 / 884 | 464 / 347 | 0.139 | 0.222 |
| RS485 增设 RC 会话 | 6 | 2,879 / 8,285 | 1,046 / 2,963 | 0.992862 | — |
| RS485 增设 RC 冷算 | 1 | 1,508 / 884 | 541 / 356 | 0.728 | 0.522 |
| 双路增载 会话 | 6 | 2,544 / 7,975 | 909 / 2,824 | 60.795812 | — |
| 双路增载 冷算 | 1 | 1,293 / 882 | 460 / 351 | 45.122 | 2.758 |
| 双路改分轨 会话 | 6 | 2,936 / 8,911 | 1,041 / 3,097 | 52.540512 | — |
| 双路改分轨 冷算 | 1 | 1,489 / 882 | 526 / 344 | 34.250 | 2.984 |

沿用本页的 Windows 开发构建、Python 依赖及单线程环境。新目录重算冻结矩阵、负载和换序对照。旧程序成本与原型探索是另外保存的历史记录，归档回读会复核两份旧开路设计与新板的对应关系。

```powershell
cargo test --locked --offline --bin aieda hdi::carrier::fanout::joint
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/multiple
python -B experiments/composition.py --audit-edit output/composition-modules/multiple/separate10
python -B experiments/composition.py --modules --two-layer --exe target/composition/release/aieda.exe --out build/multiple-repeat
```

相对 `9bcee3f2` 按文件计入测试，通用搜索与重布 +411/−13 行，混合采集流程 +67/−36 行，Python 验证 +263/−14 行。没有新增按板名、具体器件位置或走线坐标触发的生产分支。Rust 全量回归 783 通过、0 失败、原有一项忽略。

后续优先把工艺约束提前到候选选择，复查同输入下的制造结果、温升和耗时。其次比较 5 V、80 mA 原规格的热源分配与散热路径，并把拒绝原因直接放入修改简报。公开十题维持 L3 6/10、完整修改回滚 2 块。USB、BGA、综合板制造证据缺口和 DDR 未连通记录保留，盲题封存。L4、实物和认证单列，无正式发布结论。

## 四路供电加宽与被拒修改的复查

[screen 程序](../output/composition-modules/screen/freeze.json) SHA-256 为 `a29985470ed94e737bc7c5f3bcb53faf48b55455d4f4ade06547e2a370935fe1`。与 `2d8aecde` 的 32 份声明和换序对照相同，347 个库文件不变。另取原双路 10 mA 板做 CAN 扩展。[实验汇总](../output/composition-modules/screen/summary.json)和 [CAN 对照](../output/composition-modules/screen/can/result.json)分开记录。保留本轮两块 M09 UNKNOWN，以便重放下一轮的修复起点。

### 工艺候选与温升

多个网络同时存在窄缝或空腔时，顺序枚举会在前面的网络上耗尽 384 次完整复查。两层预筛改为先检查加宽是否覆盖疑点、移动是否靠近疑点及新增铜是否满足异网间距，最多预筛 6,000 个提案。其余提案沿用完整回放、面积覆盖、几何和路径约束。四路板预筛 594 个提案，完整检查 127 个，GND、NRST、VCC 的已知告警清除。双路原板的完整检查从 57 降到 42，保留物理修订和 CAM。三份旧工程的 `source.json` 记录了筛选次数变化，收据文件相应更新。

| 两层四通道，5 V ±5% | 加宽前 / 后温升，500 µm | 加宽后 250 / 400 µm | 结果 |
|---|---:|---:|---|
| [10 mA](../output/composition-modules/screen/quad10/audit.json) | 32.38 / 16.44 K | 19.13 / 17.17 K | 有包，M09 UNKNOWN，其余五项 PASS |
| [20 mA](../output/composition-modules/screen/quad20/audit.json) | 44.36 / 22.12 K | 25.88 / 23.12 K | 有包，M09 UNKNOWN，其余五项 PASS |
| [80 mA](../output/composition-modules/screen/quad_two/blocked.json) | 116.27 / 56.27 K | 66.44 / 58.85 K | 仍超限，加宽未采用，无包 |

三份都在原工况下试算 161 段供电铜加宽，未加过孔。前两份均通过八个模型工况和最高温升工况的两个细网格筛查。独立回读查到同一个约 16,790 µm² 的底层封闭空腔，内核预筛没有捕获。32 份中 27 份写出工程，六项全过仍为 25 份。另计的换序对照六项全过，CAN 对照未出包。网格尚未证明收敛，均未获生产或实测资格。

[双路改四路的会话](../output/composition-modules/screen/quad10/edit/session.json)绑定四个片选并增加第二组采集模块，46 件增至 60 件，29 网增至 37 网。改动影响 14 个 BOM 位号。预览、提交与冷算修订一致，23 个文件与同声明直接生成结果相同，撤销完整。冷算独立检查复现了同一空腔。其余四次修改继续保留原判据。

### 保持原始 80 mA 与板框的铜厚对照

最高温升工况取 5.25 V 输入、45 °C 环境。按同一加宽记录重建探点和铜图，只调整面铜和芯材厚度。表内每行依次为 35 / 70 / 105 µm 铜对应的温升 K。细网格只对加宽候选试算。70、105 µm 均是模型敏感性对照，制造资格 UNKNOWN。

| 板型 | 原铜图 500 µm | 加宽 500 µm | 加宽 400 µm | 加宽 250 µm |
|---|---:|---:|---:|---:|
| [分轨双路](../output/composition-modules/screen/split80/foil.json)及[细网格](../output/composition-modules/screen/split80/mesh.json) | 123.91 / 104.87 / 95.64 | 101.92 / 86.87 / 80.03 | 64.39 / 46.49 / 38.57 | 70.57 / 50.62 / 41.56 |
| [四通道](../output/composition-modules/screen/quad_two/foil.json)及[细网格](../output/composition-modules/screen/quad_two/mesh.json) | 116.27 / 93.30 / 81.55 | 56.27 / 41.98 / 35.63 | 58.85 / 42.04 / 34.82 | 66.44 / 51.01 / 44.25 |

增厚确实降低模型温升。两板在最厚对照下的三个网格仍全都超过 30 K。网格间差异较大，后续电源拓扑和散热路径的试验仍需逐个工况验证。

### CAN 扩展与拒绝诊断

[五个操作](../output/composition-modules/screen/interface.json)复用组合示例里的三项端口绑定及 `can_phy`、`header` 两个模块。保持两层、两路采集、5 V、10 mA 外部负载和 88 × 52 mm 板框。BOM 增加 TCAN332DR、电容、电阻、排针，变为 50 件 33 网。探点前后 33/33 网均连通，78 个过孔、4 个探点。最高模型温升 90.36 K，热修复未找到符合条件的电源触点，VCC 还留有一个表面狭缝疑点。[拒绝详情](../output/composition-modules/screen/can/blocked.json)保留候选，未写出工程。[交换 TXD、RXD 的反例](../output/composition-modules/screen/interface-compile.json)因逻辑端口绑定错误被拒绝。

[CAN 扩展](../output/composition-modules/screen/can/rejected.json)和[分轨增载](../output/composition-modules/screen/split10/rejected.json)使用已有的 `review_move`。拒绝时父修订、文件摘要和收据保持原值。返回的 `candidate` 单列空产物、UNKNOWN、工程阻断、开路和温升。把 `next` 原样发回同一会话的 `inspect`，可用 `review_read` 查询每个工况及热点。错误修订、错误摘要、附带文件名的请求均被拒绝。结果与同一声明直接计算的工况逐项一致。只留一份只读诊断，下次进入修改求解、撤销或关闭会使其失效。未复用完整失败板，也不占用 `project_read` 的项目缓存。

### 工艺筛选的成本

与 multiple 对照，仍用 `o200k_base`，空白项无独立制造回读。第一对汇总行包含四路，下面三行拆出同输入的单次成本。四次拒绝复查调用包括打开、预览、读回父修订、关闭。额外工况查询和三种错误查询单列。完整构建、单元测试和未纳入归档的算法探索未计入调用成本。本机运行有并行负载，耗时取实测单次值。

| 调用 | 次数 | 字节入 / 出 | Token 入 / 出 | 调用秒 | 独立秒 |
|---|---:|---:|---:|---:|---:|
| 前次 32 份简报及换序 | 33 | 36,204 / 34,235 | 12,391 / 11,081 | 710.712 | 27.427 |
| 前次 阻断详情 | 7 | 8,067 / 3,436,594 | 2,779 / 1,351,688 | 458.462 | — |
| 前次 其中四路 10 mA | 1 | 1,241 / 587 | 435 / 164 | 100.031 | — |
| 前次 其中四路 20 mA | 1 | 1,241 / 588 | 435 / 164 | 99.856 | — |
| 前次 其中四路 80 mA | 1 | 1,241 / 589 | 435 / 164 | 121.489 | — |
| 本次 32 份简报及换序 | 33 | 36,204 / 35,996 | 12,391 / 11,737 | 664.474 | 32.150 |
| 本次 阻断详情 | 5 | 5,557 / 2,253,550 | 1,901 / 883,889 | 212.762 | — |
| 本次 其中四路 10 mA | 1 | 1,241 / 1,486 | 435 / 483 | 82.863 | 2.555 |
| 本次 其中四路 20 mA | 1 | 1,241 / 1,486 | 435 / 490 | 82.220 | 2.642 |
| 本次 其中四路 80 mA | 1 | 1,241 / 599 | 435 / 166 | 92.433 | — |
| 新 CAN 简报 | 1 | 1,328 / 584 | 468 / 163 | 14.675 | — |
| 新 CAN 详情 | 1 | 1,342 / 430,191 | 472 / 167,358 | 13.277 | — |
| 双路及 CAN 编译 | 2 | 1,219 / 22,003 | 452 / 7,586 | 0.024 | — |
| 三板探点及铜厚 | 21 | 1,948,395 / 358,486 | 786,392 / 141,957 | 53.434 | — |
| 拒绝声明及叠层 | 11 | 431,111 / 1,788 | 173,983 / 404 | 0.175 | — |
| 缓冲器增设 RC 会话 | 6 | 2,686 / 8,277 | 952 / 2,918 | 0.155863 | — |
| 缓冲器增设 RC 冷算 | 1 | 1,316 / 884 | 464 / 347 | 0.113 | 0.139 |
| RS485 增设 RC 会话 | 6 | 2,879 / 8,285 | 1,046 / 2,963 | 0.874544 | — |
| RS485 增设 RC 冷算 | 1 | 1,508 / 884 | 541 / 356 | 0.613 | 0.353 |
| 双路增载 会话 | 6 | 2,544 / 7,975 | 909 / 2,841 | 50.412371 | — |
| 双路增载 冷算 | 1 | 1,293 / 882 | 460 / 356 | 43.269 | 2.450 |
| 双路改四路 会话 | 6 | 3,020 / 9,139 | 1,105 / 3,262 | 166.778833 | — |
| 双路改四路 冷算 | 1 | 1,531 / 882 | 557 / 358 | 119.011 | 3.797 |
| 双路改分轨 会话 | 6 | 2,936 / 8,911 | 1,041 / 3,099 | 48.807326 | — |
| 双路改分轨 冷算 | 1 | 1,489 / 882 | 526 / 344 | 29.080 | 2.090 |
| 旧分轨增载 拒绝复查 | 4 | 1,920 / 3,480 | 645 / 1,302 | 57.188307 | — |
| 新分轨增载 拒绝复查 | 4 | 1,920 / 4,402 | 645 / 1,582 | 63.679152 | — |
| 新分轨增载 读取功耗 | 1 | 327 / 1,369 | 123 / 480 | 0.000074 | — |
| 新分轨增载 错误请求 | 3 | 1,003 / 846 | 351 / 216 | 0.000218 | — |
| 新 CAN 拒绝复查 | 4 | 2,296 / 4,261 | 798 / 1,548 | 30.490981 | — |
| 新 CAN 读取功耗 | 1 | 327 / 1,382 | 130 / 489 | 0.000372 | — |
| 新 CAN 错误请求 | 3 | 1,003 / 848 | 365 / 216 | 0.000901 | — |

复用本页的 Windows 开发构建和环境，完整重算使用空目录。两个不同程序的归档均可独立重读。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/screen
python -B experiments/composition.py --audit-edit output/composition-modules/screen/quad10
python -B experiments/composition.py --modules --two-layer --exe target/composition/release/aieda.exe --out build/screen-repeat
```

相对 `2d8aecde` 按文件计入测试，通用项目和修改会话 +164/−43 行，混合采集工艺筛选 +49/−6 行，Python 验证 +127/−20 行。没有新增板名或器件坐标分支。Rust 全量回归 784 项通过、0 项失败、原有 1 项忽略。公开验收和实物等级不变。下一项验收要求在同一输入下清除独立回读发现的封闭空腔，并重做修改、冷算和撤销。

## 两层四通道的空腔修复与独立温场复算

[10 mA 工程](../output/composition-modules/corner/quad10/package/receipt.json)和[20 mA 工程](../output/composition-modules/corner/quad20/package/receipt.json)都通过 M09、M10、M11、L2、几何与 CAM 六项独立检查。两个工况共用同一套布线。各有 60 件、213 个端子、37 个网络、4 个探点。保持两层 35/35 µm、88 × 52 mm、5 V ±5%、45 °C 最高环境温度和 30 K 温升限值。外部负载是两份设计的不同输入。

[程序与六份输入的摘要](../output/composition-modules/corner/freeze.json)绑定 SHA-256 `ee4e790aa75d8c349425c85c07ebd3a6992d7ea3fcc93f19818611d466dadcda`。对比 `8f43fcc0` 的六份相同声明，器件库、模块、求解预算和独立制造检查器均未改变。定向复验四路三个负载点、双路共用及分轨供电、双路加 CAN。前轮全组结果仍归属前轮程序。

![独立回读的底层铜图，左侧标出改线前的封闭空腔，右侧为同位置改线后](quad-copper.svg)

图中画出 [改线前](../output/composition-modules/screen/quad10/package/cam/L2.gbr)和[改线后](../output/composition-modules/corner/quad10/package/cam/L2.gbr)的同一底层窗口。根据实际 Gerber 正片图元及钻孔记录绘制，橙色来自独立铜面合并后的空腔边界。原有内核把这处角落当成开口，造成了 M09 缺证。

- 两条斜线与圆形过孔焊盘围合时，新增从拐角内侧找空腔的步骤。4 µm 网格中，窄的铜重叠处可能误判为可通过。对疑似重叠的网格再细分为 1 µm 方格。只有每个小方格的四角都被某一个凸铜图元覆盖，才把整个网格判作铜。原有访问和区域预算不变，新增旋转、镜像、相切附近和真实留缝的回归用例。
- 局部原型先尝试小偏移，独立几何检查仍发现约 1,322 µm² 的残余空腔。对已经发现封闭空腔的普通信号，先试较大的允许偏移，继续核对异网间距、连通、探点和最终铜图。四路板本次预筛 595 个提案，做了 128 次完整检查。没有按网名、器件位置或样题写生产分支。
- 两份四路工程各自与旧工程对比，只有 `UART1_TX` 的线段由 20 段变成 22 段，其他 36 个网络未动。焊盘、孔位、夹具、探点、原理图和工况不变。[原 M09 UNKNOWN](../output/composition-modules/screen/quad10/independent.json)保留。双路对照的 NRST 也有局部走线变化，分轨对照逐字节复现前次收据，两者六项全过。

### 产物与证据

| 设计 | 500 µm 最高温升 | 250 / 400 µm 复算 | 证据与限制 |
|---|---:|---:|---|
| [四路 10 mA](../output/composition-modules/corner/quad10/input.json) | 16.44 K | 19.13 / 17.17 K | [六项 PASS](../output/composition-modules/corner/quad10/audit.json)，[三档独立热复算](../output/composition-modules/corner/quad10/thermal-network.json) |
| [四路 20 mA](../output/composition-modules/corner/quad20/input.json) | 22.12 K | 25.88 / 23.12 K | [六项 PASS](../output/composition-modules/corner/quad20/audit.json)，[三档独立热复算](../output/composition-modules/corner/quad20/thermal-network.json) |
| [四路 80 mA](../output/composition-modules/corner/quad_two/blocked.json) | 116.27 K，加宽试算 56.27 K | 本程序未另算 | 37/37 网，超限，无制造包 |
| [双路加 CAN](../output/composition-modules/corner/can/blocked.json) | 90.36 K | 未算 | 33/33 网，超限，无制造包 |

四路 10、20 mA 均加宽 161 段供电铜，重新评估八个工况。取最高温升工况，沿用 `module_heat.solve` 从成品 Gerber 和钻孔文件重建热网络、独立解温场。两板各三次，对应网格的热点单元相同，最高温升差的绝对值均小于 0.000001 K。复核与内核共用功耗条件、焦耳损耗分布及边界假设。它能发现同网格求解不一致，不能证明网格收敛或真实板温。两板的主机电平、基准、噪声、启动时序、装配和上板性能仍需验证。

可从 [10 mA 可编辑原理图](../output/composition-modules/corner/quad10/package/schematic.json)、[板源](../output/composition-modules/corner/quad10/package/design.json)、[BOM](../output/composition-modules/corner/quad10/package/cam/BOM.csv)、[制造文件清单](../output/composition-modules/corner/quad10/package/cam/manifest.json) 和 [20 mA 工程目录](../output/composition-modules/corner/quad20/package/)逐级检查。简报仍按生成时点报告独立状态 UNKNOWN，事后复核独立存档并绑定收据。

### 修改复验与成本

在 [双路 10 mA 父工程](../output/composition-modules/corner/load10/package/receipt.json)上，先用 `bind` 将 CS 扩展为 CS1 至 CS4，再用 `add` 添加第二个 `sar_pair` 实例，绑定 CS3、CS4、IN3、IN4。没有给定器件坐标或走线。[会话记录](../output/composition-modules/corner/quad10/edit/session.json)显示 BOM 增加 14 个位号，影响 12 个网络。拓扑修改重新生成布局布线。预览、提交和冷算的分支修订均为 `9bb9980f06dc`。分支收据保留父修订和操作记录，物理修订为 `478dcbb70765`。23 个文件逐字节复现同声明直接生成的工程。[独立修改复核](../output/composition-modules/corner/quad10/edit/independent.json)六项 PASS，撤销恢复父修订 `a835ce1b04e6`。

同六份输入的简报调用合计由 311.93 秒增至 321.04 秒。六次修改会话由 166.78 秒降至 154.99 秒，其中本次预览 70.86 秒，提交 70.75 秒。独立冷算 83.45 秒。程序相同的调用按相同方式计量，两次运行的编译及并行负载未隔离。下表使用 `o200k_base`，热复算行包括在本地脚本与内核之间交换的焦耳损耗数据，未送入日常简报。调用秒为各次墙钟之和，独立秒为另外运行的制造回读或温场复算时间。

| 调用 | 次数 | 字节入 / 出 | Token 入 / 出 | 调用秒 | 独立秒 |
|---|---:|---:|---:|---:|---:|
| 修复前六份简报 | 6 | 7,135 / 7,050 | 2,480 / 2,238 | 311.927 | 10.655 |
| 修复前两份阻断详情 | 2 | 2,597 / 1,033,935 | 911 / 405,955 | 100.622 | — |
| 修复前其中四路 10 mA | 1 | 1,241 / 1,486 | 435 / 483 | 82.863 | 2.555 |
| 修复前其中四路 20 mA | 1 | 1,241 / 1,486 | 435 / 490 | 82.220 | 2.642 |
| 修复后六份简报 | 6 | 7,135 / 7,056 | 2,480 / 2,228 | 321.039 | 12.443 |
| 修复后两份阻断详情 | 2 | 2,597 / 1,034,184 | 911 / 406,056 | 84.868 | — |
| 修复后其中四路 10 mA | 1 | 1,241 / 1,488 | 435 / 483 | 92.294 | 3.523 |
| 修复后其中四路 20 mA | 1 | 1,241 / 1,488 | 435 / 480 | 92.650 | 3.566 |
| 四路 10 mA 热复算 | 3 | 320,907 / 1,068,494 | 129,873 / 1,005,059 | 3.644 | 4.620 |
| 四路 20 mA 热复算 | 3 | 320,928 / 1,067,998 | 129,873 / 1,004,836 | 3.625 | 4.061 |
| 修复前双路改四路 | 6 | 3,020 / 9,139 | 1,105 / 3,262 | 166.778833 | — |
| 修复前修改冷算 | 1 | 1,531 / 882 | 557 / 358 | 119.011 | 3.797 |
| 修复后双路改四路 | 6 | 3,020 / 9,143 | 1,106 / 3,261 | 154.988294 | — |
| 修复后修改冷算 | 1 | 1,531 / 882 | 558 / 354 | 83.449 | 2.764 |

复算方法沿用本页前述的 Windows 开发构建设置、单线程环境和 Python 依赖路径。完整求解要求新目录。归档复核会重读线路、收据、Gerber、钻孔、修改分支，并核对热计算的输入摘要与结果。重求独立温场使用最后一条命令。

```powershell
cargo test --locked --offline --bin aieda hdi::carrier::pocket::diagonal
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/corner
python -B experiments/composition.py --audit-edit output/composition-modules/corner/quad10
python -B -c "from pathlib import Path; import composition as api, module_trials as trials; trials.compare_corners(Path('build/corner-repeat'), api, Path('target/composition/release/aieda.exe').resolve())"
```

相对 `8f43fcc0`，按文件计入测试，通用空腔检测 +120/−6 行，混合采集候选排序 +8/−1 行，Python 验证与复用 +178/−47 行。Rust 全量回归 786 通过、0 失败，原有 1 项忽略。新增实验不进入公开十题。公开 L3 仍为 6/10，完整修改回滚仍为 2 块。USB、BGA、综合板的制造缺证及 DDR 未连通记录保留，盲题封存。L4、实物与认证单列。本轮只同步开发分支。

### 当时的验收顺序

1. 以双路改四路为同输入对照，拆分预览、带期望修订的提交与冷算耗时。优先减少验证相同输入时重复的布局和工艺搜索，保留过期修订拒绝、独立冷算和逐文件比较。把求解开销与日常简报 Token 分开衡量。
2. 保持 5 V、80 mA 和 30 K 上限，比较带有来源的供电拓扑与铜面散热路径。在输入上下限和所有负载下复算压降、热点、细网格和制造。只有各项同时通过才改变原板结论。
3. CAN 板先分辨发热器件与可散热的供电触点，保留总功耗并重新评估驱动工况，消除窄缝后再做同一修订的独立复核。用没有参与本轮调参的声明检查迁移效果。

## 两层模块修改的确认耗时与热点来源

[新旧程序与输入摘要](../output/composition-modules/guarded/freeze.json)和[四组修改记录](../output/composition-modules/guarded/summary.json)对应相同的 347 份 JSON 库文件。旧程序来自 `0b23e37f`，SHA-256 为 `ee4e790aa75d8c349425c85c07ebd3a6992d7ea3fcc93f19818611d466dadcda`。本轮开发程序为 `f6e43824a85788f06786ba6ca8a4a1f920042e38eeb0a485d0997e02e7604448`。两份程序均未改动元件库、板型入口、预算和验收上限。每个工程保留 1,800 秒、8,192 MiB、8 个逻辑核、零手工修补的声明。

### 可以交付的开发工程

| 修改 | 物理文件数 | 分支修订 | 撤销后 | 直接工程与冷算 |
|---|---:|---|---|---|
| 双路加第二组 SAR，扩展四路片选 | 23 | `9bb9980f06dc` | `a835ce1b04e6` | [四路工程](../output/composition-modules/corner/quad10/package/receipt.json)和[冷算](../output/composition-modules/corner/quad10/edit/cold/receipt.json) |
| 双路只改外部负载 10 → 20 mA | 22 | `53811c4d92` | `a835ce1b04` | [20 mA 工程](../output/composition-modules/guarded/load20/package/receipt.json)和[冷算](../output/composition-modules/guarded/load20/edit/cold/receipt.json) |
| RS-485 控制线插入 RC | 20 | `db96b5c963` | `a2fcfb99d5` | [接口工程](../output/composition-modules/screen/bus_filter/package/receipt.json)和[冷算](../output/composition-modules/screen/bus_filter/edit/cold/receipt.json) |
| 缓冲器输入插入 RC | 20 | `badfbb195b` | `629dc2be06` | [缓冲工程](../output/composition-modules/screen/buffer_filter/package/receipt.json)和[冷算](../output/composition-modules/screen/buffer_filter/edit/cold/receipt.json) |

四组都走 `hardware_project`、`review_open` 和原来的 `review_move`，通过 `review_read` 查变化后撤销、关闭。双路改四路以一条 `bind` 和一条 `add` 将 46 件、29 网改为 60 件、37 网。声明中没有坐标或走线。四组均重新执行了冷算和独立回读。每个分支的预览、提交、冷算与交付收据绑定一致，父修订撤销后完整恢复。M09、M10、M11、L2、几何和 CAM 各通过四次。在线简报在外部复核前仍报告 UNKNOWN。四组旧、新冷算逐文件相同，直接工程的物理文件也一致，分支收据另记修改历史。重复的文件集引用原归档。20 mA 对照的历史父板早于局部走线修复，重新生成了与本次父板同程序的对照。

### 确认一次预览

原来确认模块编辑时还会重跑布局、热搜索、探点和工况求解。现在每条在线分支只保留最后一次成功预览的求解数据，按序列化大小限制在 8 MiB 以内。这个限制仅控制是否复用，大报告仍按原流程计算。它不代表实际堆内存峰值。物理移动继续只保存原来的供电工况。没有共享跨会话结果。

确认需携带当前父修订、完整有序修改以及刚返回的期望修订。内核重新解析父板和子板的器件、模块锁、供电、工艺与约束，再生成可编辑原理图、CAM 和收据。整份收据匹配后才更新分支并报告 `preview_reused=true`。该标记只出现在确认应答中。先前的 `layout_reused` 表示该方案求解时已复用父布局。无期望值的提交和 `review_replay` 均重新计算。进入下一次修改求解、撤销或关闭会清掉待确认结果。预览不会改变当前可读的文件。

[反例记录](../output/composition-modules/guarded/guards.json)覆盖错误父修订、预读尚未提交的子板、错误期望修订、交换操作次序、无期望提交，以及预览后仅在隔离库副本中把新增 RC 的默认电阻从 10 kΩ 改为 1 kΩ。库变动导致拒绝并保留父板。Rust 测试还篡改了预览的基础规格和收据摘要，检查失败后没有新增撤销点。[真实过期修改与 CAN 超温拒绝](../output/composition-modules/guarded/can/rejected.json)保留了原 `screen` 父修订拒绝、当前父修订超温拒绝和只读工况诊断。错误诊断摘要、错误修订和混用文件选择器均拒绝。打开、拒绝和读回的父板文件摘要相同。

### 各步骤实测秒数

数值为旧程序 → 本轮冻结程序，均从头打开工程。六次调用含读回、撤销、关闭。冷算和独立验收另记。

| 设计变更 | 打开 | 预览 | 带期望修订的确认 | 六次调用合计 | CLI 冷算 |
|---|---:|---:|---:|---:|---:|
| [双路增至四路](../output/composition-modules/guarded/quad10/confirm.json) | 15.8697 → 17.5905 | 82.6404 → 105.2681 | 84.7556 → 0.3580 | 183.2707 → 123.2228 | 129.6867 → 96.6929 |
| [双路 10 → 20 mA](../output/composition-modules/guarded/load20/confirm.json) | 19.2872 → 12.3473 | 31.5609 → 20.0052 | 29.8958 → 0.2238 | 80.7503 → 32.5805 | 53.3499 → 41.6884 |
| [RS-485 加 RC](../output/composition-modules/guarded/bus_filter/confirm.json) | 0.4426 → 0.4006 | 0.3508 → 0.2792 | 0.3836 → 0.0313 | 1.1784 → 0.7127 | 0.8580 → 0.6285 |
| [缓冲器加 RC](../output/composition-modules/guarded/buffer_filter/confirm.json) | 0.0465 → 0.0327 | 0.0881 → 0.0748 | 0.0989 → 0.0257 | 0.2350 → 0.1343 | 0.1528 → 0.1075 |

四组日常会话合计节省 40.98%。双路改四路节省 32.76%，其中预览耗时上升至 105.27 秒。旧程序与新程序在本机不同时间运行，有并发构建、测试或另一块板的求解负载。这里只记录单次实际耗时。冷算完全绕开预览复用，不能把冷算耗时差归因于新逻辑。会话峰值内存缺测，四路冷算抽样峰值为旧 99,434,496 字节、新 102,764,544 字节。

### 超温候选与铜厚

[原 80 mA](../output/composition-modules/guarded/quad_two/blocked.json)和[原 CAN](../output/composition-modules/guarded/can/blocked.json)保持输入不变。[CAN 20 mA](../output/composition-modules/guarded/can20/input.json)仅调整外部负载。三者均保留 5 V 输入、两层 35/35 µm 铜以及 30 K 温升上限，未生成生产文件，独立制造复核为 UNKNOWN。

- 既有候选没有清掉开口时，允许两层水平或垂直电源线只加宽端部。沿同一中心线切分，保留远端线宽。候选仍受原有搜索预算、间距、空腔覆盖、供电与连通检查约束。CAN 板此次选中 VCC 的一段 300 µm 长的端部，宽度从 250 µm 增至 1,250 µm。其余 32 个网络和原工况保持不变。探点前的表面调查从 1 处窄缝降到 0。该结果仅为布线阶段检查。
- 如果热点单元落在带损耗的信号脚，且发热触点属于同一器件，两层板可尝试该器件上已有损耗记录的可调供电与回流线。仍按各焊盘原有功耗重算。两份 CAN 设计都从 `line_U.4` 找到 `line_U.3`，只修改供电和地线宽度，工况 4 项。四路 80 mA 保留原有 8 项工况，设计与前轮失败记录相同。未通过的候选不覆盖原始布线。

表内每格按 **35 / 70 / 105 µm** 顺序列出最高温升 K。以原工况中最热的一项复算，500 µm 为原始网格，另两档独立改变离散尺寸。70 和 105 µm 是固定总板厚的敏感性试验，制造能力仍为 UNKNOWN。

| 方案 | 原线 500 µm | 加宽后 500 µm | 加宽后 400 µm | 加宽后 250 µm |
|---|---:|---:|---:|---:|
| [四路 80 mA](../output/composition-modules/guarded/quad_two/foil.json)，[161 段](../output/composition-modules/guarded/quad_two/mesh.json) | 116.27 / 93.30 / 81.56 | 56.27 / 41.99 / 35.63 | 58.84 / 42.03 / 34.82 | 66.44 / 51.01 / 44.25 |
| [CAN 10 mA](../output/composition-modules/guarded/can/foil.json)，[138 段](../output/composition-modules/guarded/can/mesh.json) | 90.34 / 79.76 / 75.96 | 86.62 / 77.58 / 73.68 | 124.71 / 112.35 / 105.65 | 113.26 / 107.45 / 104.93 |
| [CAN 20 mA](../output/composition-modules/guarded/can20/foil.json)，[138 段](../output/composition-modules/guarded/can20/mesh.json) | 91.93 / 80.16 / 76.43 | 86.93 / 77.96 / 74.10 | 126.16 / 113.69 / 106.90 | 113.55 / 107.79 / 105.31 |

### 热点由谁贡献

[热方程复核](../experiments/module_heat.py)使用加宽后 35 µm 铜的同一失败工况。利用已有 `rail_audit` 导出电热矩阵和铜损分布。先用另一套稀疏直接法复算电位和温升，按焊盘尺寸、位置及旋转重建器件热源，逐单元核对热源与铜损总和。再对同一对称热导矩阵，在热点单元施加单位右端项求解一次。结果向量分别与每个器件的发热向量和铜损向量点乘，得到它们在该热点的温升贡献。保持原负载、每个引脚热量和最终铜损分布。六次分解中，分项和与原峰值的最大偏差为 2.08 × 10⁻⁷ K 以内，逐单元复算最大差小于 3.1 × 10⁻⁷ K。导出上限为 60,000 单元，覆盖 500 和 400 µm 两档，250 µm 未分解。

| 加宽候选 | 主导器件 | 500 µm 主导贡献 / 总温升 K | 400 µm 主导贡献 / 总温升 K | 铜损贡献 K，500 / 400 µm |
|---|---|---:|---:|---:|
| [四路 80 mA](../output/composition-modules/guarded/quad_two/sources.json) | U1，TLV75533PDBVR | 54.09 / 56.27 | 56.60 / 58.84 | 0.050 / 0.039 |
| [CAN 10 mA](../output/composition-modules/guarded/can/sources.json) | line_U，TCAN332DR | 83.51 / 86.62 | 109.93 / 124.71 | 0.086 / 0.131 |
| [CAN 20 mA](../output/composition-modules/guarded/can20/sources.json) | line_U，TCAN332DR | 83.51 / 86.93 | 109.93 / 126.16 | 0.104 / 0.154 |

该分解与内核共享热导矩阵，独立复算只检查方程求解和热源记账。没有制造文件可做这三块板的独立 Gerber 回读。不同网格的峰值、位置变化明显，物理接触热阻、封装内部热流和实际总线占空比仍缺证。铜损项只描述铜自身的发热，铜箔导热对器件散热的作用已包含在热导矩阵中。

### 调用成本与复验

下表汇总本轮新旧对照的实测成本。四路分项已计入四组合计。字节和 Token 均按输入 / 输出计，使用 `o200k_base`。独立秒为额外回读或直接法复算时间。导出矩阵、详细工程和再求解只在本地验证时使用。Token 数按传输数据折算，不代表送给 AI 的实际上下文。未计构建、计数器本身、探索性运行及额外的归档重读。

| 环节 | 调用 | 字节 | Token | 调用秒 | 独立秒 |
|---|---:|---:|---:|---:|---:|
| 旧四组会话 | 24 | 11,129 / 33,681 | 4,008 / 11,970 | 265.43440 | — |
| 旧四组冷算 | 4 | 5,648 / 3,532 | 2,022 / 1,407 | 184.04738 | 8.9420 |
| 旧双路改四路会话 | 6 | 3,020 / 9,143 | 1,106 / 3,261 | 183.27072 | — |
| 旧四路预览 | 1 | 537 / 3,138 | 198 / 1,075 | 82.64043 | — |
| 旧四路确认 | 1 | 600 / 1,292 | 238 / 506 | 84.75556 | — |
| 旧四路冷算 | 1 | 1,531 / 882 | 558 / 354 | 129.68675 | 5.1770 |
| 新四组会话 | 24 | 11,129 / 33,767 | 4,008 / 11,990 | 156.65025 | — |
| 新四组冷算 | 4 | 5,648 / 3,532 | 2,022 / 1,407 | 139.11725 | 5.6487 |
| 新双路改四路会话 | 6 | 3,020 / 9,165 | 1,106 / 3,265 | 123.22276 | — |
| 新四路预览 | 1 | 537 / 3,140 | 198 / 1,075 | 105.26812 | — |
| 新四路确认 | 1 | 600 / 1,312 | 238 / 510 | 0.35804 | — |
| 新四路冷算 | 1 | 1,531 / 882 | 558 / 354 | 96.69285 | 2.7435 |
| 缓冲器守卫反例 | 19 | 7,182 / 25,188 | 2,544 / 8,764 | 0.53679 | — |
| CAN 过期、超温和父板复查 | 5 | 3,001 / 4,552 | 1,045 / 1,631 | 38.87709 | — |
| CAN 诊断及三次错误查询 | 4 | 1,330 / 2,225 | 474 / 698 | 0.00039 | — |
| 旧 20 mA 直接生成 | 1 | 1,027 / 1,474 | 350 / 484 | 46.18140 | 3.4925 |
| 新三个超温项目简报 | 3 | 3,897 / 1,798 | 1,371 / 498 | 171.85021 | — |
| 新三个超温项目详情 | 3 | 3,939 / 1,479,359 | 1,383 / 579,184 | 156.56816 | — |
| 重建探点、复算铜厚与网格 | 21 | 1,940,933 / 359,519 | 782,473 / 142,092 | 58.05263 | — |
| 导出矩阵与热点分解 | 6 | 560,126 / 41,651,401 | 226,120 / 19,675,191 | 3.55960 | 4.3640 |

与 [corner 简报](../output/composition-modules/corner/summary.json)中相同的两份输入相比，CAN 10 mA 从 12.97 增至 34.69 秒，回复从 584 字节、163 Token 增至 599 字节、166 Token。原程序在信号脚处终止，本次多做了线宽搜索和完整工况重算。四路 80 mA 从 88.68 增至 101.85 秒，回复由 601 字节变为 602 字节，均为 166 Token。各只调用一次。CAN 20 mA 为新增对照。

沿用本页 Windows 开发环境、单线程数值库和依赖路径。第一条命令复核归档并输出各板修订、独立检查或阻断及来源。第二条用同摘要的本地程序重新导出六个矩阵，核对逐件贡献。最后一条需要保留的旧二进制和一个新目录，重新执行完整对照。开发程序不随证据提交。

```powershell
python -B experiments/composition.py --modules --two-layer --audit output/composition-modules/guarded
python -B -c "from pathlib import Path as P; import composition as a, module_heat as h; h.rejected_sources(P('output/composition-modules/guarded'),a,P('build/guarded/rails.exe').resolve())"
python -B -c "from pathlib import Path as P; import composition as a, module_trials as t; print(t.compare_confirmations(P('build/guarded/repeat'),a,P('build/guarded/rails.exe').resolve(),P('build/corner/design.exe').resolve()))"
```

相对 `0b23e37f`，含测试的通用分支事务 +146/−39 行，通用两层工艺候选 +92/−8 行，混合采集电热修复 +62/−11 行，Python 复验 +442/−16 行。没有增加按题名选择的板型分支。Rust 全量 789 通过、0 失败、1 项原有忽略。保留 joint 布局复用、screen 拒绝与 corner 六份历史输入的复核。开发实验未改冻结十题。公开 L3 仍为 6/10，有完整修改回滚证据的仍为两块。USB、BGA、综合板制造缺证及 DDR 未连通记录保留，盲题封存。L4、实物和认证单列。

### 下一轮验收顺序

1. 保留四路 5 V、80 mA 与 30 K 限值，先从有来源的供电候选比较稳压损耗和散热路径，逐项复核输入上下限、每个负载、压降、细网格与制造回读。
2. 为 CAN 明确有依据的发送、接收和总线负载工况，核查封装热流分配及散热接触，保留目前的高功耗包络。用不同于调参输入的组合验证迁移。
3. 单独计量第一次预览中布局、工艺筛选、探点与电热求解的耗时。保持冷算和反例门槛，优先移除可证实的重复计算。

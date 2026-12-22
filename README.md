# AI-EDA 0.74.0

AI-EDA 是供 AI 调用的离线 Rust 电路与 PCB 设计引擎。AI 在工程声明里决定电路拓扑、器件、端口和约束，内核展开网表、计算电气条件、布局布线并生成制造文件。可沿用原有中文需求入口。运行时无需图形界面、模型密钥、GPU 或其他 EDA 后端。

[Windows x64 便携包](https://github.com/NoOneAhead/AI-EDA/releases/tag/v0.74.0) · [验收与成本](docs/validation-074.md) · [变更记录](CHANGELOG.md) · [研发记录](docs/development.md) · [分级规则](docs/acceptance-stages-060.md) · [v1.0 合同](docs/acceptance-v1.md) · [历史完整包与波形](https://github.com/NoOneAhead/AI-EDA/releases/tag/v0.28.0)

## 源码开发实验

[自由板框与工业接线布局](docs/layout-quality.md)支持省略尺寸、限定范围或固定板框。用实例信号指定接口边、配套端子、局部距离和丝印，按需查选板记录。见[双路接口板](examples/composition/layout/serial-free.json)、[两层 MCU 节点](examples/composition/layout/controller-swd.json)和[四层控制板自由尺寸声明](output/development/layout-quality/short-input.json)。[样板图与完整工程](output/development/layout-quality/)可直接对照 104 mm 自由选板结果和 96 mm 紧凑方案。需要从当前源码构建，独立于已发布的 0.74.0 便携包和正式成绩。

## 用声明生成和修改 PCB

在解压后的根目录运行以下命令，每次输出到新目录。源码环境可把 `./dist/aieda.exe` 换成 `./target/release/aieda.exe`。

```powershell
./dist/aieda.exe hdi examples/composition/ladder.json --out demo-ladder
./dist/aieda.exe hdi examples/composition/controller.json --out demo-controller
./dist/aieda.exe hdi examples/composition/attached.json --out demo-capture
```

|目的|输入与操作|
|---|---|
|自定义拓扑|从[阻容网络](examples/composition/ladder.json)开始，在 `hardware_project.brief.instances` 中声明本地料号或版本化模块。相同网名连接端口。见[器件和模块混用](docs/catalog-projects.md)及[组合原理](docs/composition.md)。|
|扩展数字接口|参考[控制器、复位、调试和 RS-485](examples/composition/controller.json)，或[MCU、双路 ADC、CAN、RS-485](examples/composition/attached.json)。外设复用、供电和负载模型须完整。见[接口接入范围](docs/composition-attached.md)。|
|改变物理约束|参考[紧凑板与板边容量](docs/edge-space.md)、[信号探点和禁入区](docs/signal-access.md)、[带载电阻的额定功耗](docs/standard-dissipation.md)和[不同铜厚及叠层的温升对照](docs/rail-screens.md)。|
|局部修改和撤销|在一个 MCP 会话用 `review_open` 打开声明，提交 `review_move` 预览，按简报中的 `next` 确认或撤销。可按修订和报告摘要提取详情。见[修改成本](docs/review-cost.md)及[独立重放](docs/edit-verification.md)。|

成功时先读简报的文件清单、`independent_review`、风险与下一步。目录中的 `request.json` 是工程简报输入，`source.json` 和 `schematic.json` 保存板源、网表和原理图，`design.json` 保存 PCB，`cam/` 包含 BOM、贴片坐标、Gerber、钻孔和工艺记录。按 `receipt.json` 核对文件摘要。没有写出文件时，按网络、端点或工况诊断修改原声明。[失败诊断](docs/composition-diagnostics.md)保留无法完成的例子。

交付候选保持 `review_only`。独立回读需用开发环境并绑定同一修订，见[整组复验](docs/validation-074.md)。器件支持范围受本地封装、引脚、电气模型和工艺数据约束。缺失证据和超限结果分别记录。实物、认证和生产放行均未完成。

[双 MCP 现场设计与独立回读](docs/dual-mcp.md) · [双通道采集与 CAN 修改的交付件](output/composition-modules/dual-mcp/fitCan/edit/cold) · [同型号外接支路和两层重布](docs/atlas-ports.md)

[从开源原理图和 PCB 选择电路再生成新板](docs/atlas-link.md) · [五份可直接复验的标准请求](output/atlas-link/requests) · [开发实测](output/atlas-link/report.json)

## 0.74 · 公开十题通过 L3

**L1、L2、L3 各 10/10，L4 为 0/10。** BGA、DDR3L 和综合板新增通过。四板的 133 份文件经两次冷算、干净重建及 MCP 读回对照。两层采集、四层 MCU 和多通道 ADC 三题另有完整修改、冷算和回滚证据。

L3 覆盖同一修订上的设计与制造数据。USB 温升和综合板模拟满量程误差超限，其余八题的整板电气证据不完整。DDR 有阻抗与飞行时间风险。工厂联合公差签核、实物验证和认证仍未取得。工程供审核，不能直接投产。

[公开十题与成本](docs/validation-074.md) · [完整工程](output/v0.74.0/project74) · [四板研发与两次撤回](docs/public-l3.md)

### 0.73 · USB 通过同版制造和装配复核

公开十题 **L1、L2 各 10/10，L3 升至 7/10，L4 为 0/10**。两层采集、四层 MCU 和多通道 ADC 三题有完整修改、冷算、回滚证据。USB 使用面板线束，随板采购附件 W1。保留温升超限。DDR3L 维持 110 网连通，新修订消除外层同网开缝、封闭空腔及两个比例时钟角点的明确额定冲突。追加检查在内层检出 7 条窄缝记录和 2 处小空腔。第 9、11、15 题仍缺制造数据。

[USB 交付物及适用条件](docs/validation-073.md#usb-交付条件) · [公开工程](output/v0.73.0/project73) · [四板研发记录](docs/public-l3.md)

### 0.72 · 组合设计和独立回读

公开十题 **L1 和 L2 均为 10/10，L3 为 6/10，L4 为 0/10**。两层采集、四层 MCU、多通道 ADC 三题已有局部修改、冷算与回滚证据。高速存储从上版严格通过 80/110 网进展到同版独立回读 110/110 网。快时钟角点超限、同网铜缝、封闭空腔和叠层缺证仍保留。USB、BGA 和综合板的制造缺证未关闭。

固定 Windows 程序后，23 份组合声明各自生成可编辑工程与 CAM，分别通过六项独立数据检查。隔离重建程序重算得到相同的 500 份交付文件。组合实验单列，公开十题分母保持不变。未启封盲题。

[存储总线从布通到控制器工程](docs/ddr-readback.md) · [同程序组合实验](output/v0.72.0/independent/composition.json) · [公开工程](output/v0.72.0/project72)

<details>
<summary>组合、布线与电热的分阶段实验，保留当次程序和失败记录</summary>

[紧凑板布局与尺寸冲突](docs/edge-space.md) 新增[两层缓冲板](examples/composition/dense-filter.json)与[四层 RS‑485 节点](examples/composition/dense-node.json)，支持在落位前给出器件占用面积和板边下界。

[MCP 修改简报](docs/review-cost.md) 复验 41 次局部修改，保留修订、风险和按需读取。日常五步调用回复 Token 减少 41.5%。

[电阻额定功耗](docs/standard-dissipation.md) 用[带载分压示例](examples/composition/standard-dissipation.json)复验标称、端点和区间内部超限。

[声明信号探点](docs/signal-access.md) 可指定网络、探测面和夹具禁入区。[双支路示例](examples/composition/signal-access.json) 同时约束容差与底面接入。[布局布线对照](docs/route-recovery.md) 保留紧凑板的失败和修复。

[三块板的局部修改与回滚](docs/edit-verification.md) 两层采集、四层 MCU 和四层精密采集在同一程序上通过修改、冷算和回滚复验。精度结论限于声明工况。

[直接声明器件和模块](docs/catalog-projects.md) 可按料号、引脚和网名设计电路，沿用工程交付、分支修改和独立复核。支持[直流工作点与指定频点增益约束](docs/catalog-projects.md#同一工程的直流和交流约束)。

[开发实验 · 结构化模块组合与独立回读](docs/composition.md) 使用同一份开发程序复验双路、四路采集与排针扩展。

[两层模块修改的确认耗时与热点来源](docs/composition-modules.md#两层模块修改的确认耗时与热点来源) 四组修改都通过独立回读、冷算和撤销。双路改四路的确认从 84.76 秒降至 0.36 秒。四路 80 mA 与双路加 CAN 仍超温。

[两层分轨和四通道采集的多网重布](docs/composition-modules.md#两层分轨和四通道采集的多网重布) 已将两种 5 V、80 mA 设计分别接通至 30/30、37/37 网，均仍超温。分轨 10 mA 工程通过六项独立复核，修改后 23 个文件冷算一致，撤销恢复父修订。

[两层四通道的空腔修复与独立温场复算](docs/composition-modules.md#两层四通道的空腔修复与独立温场复算) 5 V、10 mA 和 20 mA 四通道开发板均已生成工程并通过六项独立复核，80 mA 仍超温。双路改四路完成冷算和撤销。

[两层采集板的联合重布与电热复验](docs/composition-modules.md#两层采集板的联合重布与电热复验) 原始双通道板已接通 29/29 网，5 V、80 mA 温升仍超限。三个供电或负载对照交付并通过独立回读。负载修改已复验冷算和撤销。

[前一轮两层组合复验](docs/composition-modules.md#两层组合复验) 当时的开发程序交付 19/20 份两层声明并通过独立回读。MCU 加双通道 ADC 当时有 NRST 开路，未生成制造包。四层双路、四路均复现历史收据，缓冲器和 RS485 加 RC 已验证冷算和撤销。

[四路采集板恢复交付与七份声明复验](docs/composition-routing.md#恢复四路采集板的原始声明) 修复局部换网引发的 CS1 开路。原 88 × 52 mm 四路板的 37 网全部接通，收据及 25 个文件逐字节复现。修改 C10 后复核冷算和撤销。两层 RC、RS485 与四层采集组合均有独立回读记录。

[四路双总线板的布线和温升复验](docs/composition-routing.md) 原始 5 V 独立供电声明下，72 件、45 网全部连通，制造回读和编辑回滚通过。两张细网格覆盖 8 个工况，模型最高温升 25.697 K。保留修复前的封闭铜腔和超温证据，未做实物验证。

[工艺约束与 CAN 组合复验](docs/composition-process.md) 保留同一程序的制造回读、局部编辑与回滚、布线失败和热敏感性反例。

[失败诊断按需读取](docs/composition-diagnostics.md) 通过现有 `project_read` 读取指定网络的焊盘或超限工况。开发实验包含同一声明的成本对照、重试结果和热源分配复算。

[局部编辑差异与回滚](docs/composition-impact.md) 支持按网络选件、查看铜图和约束变化，并按预览修订提交。四路采集加 CAN 的日常对照从 11 次调用降到 8 次，回复 Token 从 269,754 降到 3,833。完整验收和耗时另计。

[局部移动提交的电热复用](docs/composition-timing.md) 只对同一会话中与预览匹配的提交复用求解结果。本轮串行实测中，四路加 CAN 和双路采集的提交分别耗时 0.392 和 0.364 秒，日常流程分别缩短 29.08% 和 26.68%。冷算仍逐项求解。

[多工况电热复核](docs/composition-solver.md) 在已有预算内并行计算独立工况。四路 ADC 加 CAN 的 8 次日常调用从 159.88 秒降至 67.90 秒，双路从 62.01 秒降至 28.23 秒。保留不同并发度的 CPU、内存、完整求解输出对照及热超限反例。

[总线换孔与回流约束开发实验](docs/bus-routing.md#缩短-a8-并保留地脚路径) 复用 `hardware_project` 和 `brief.coupled`。A8 含孔壁的导体路径由 45.69 缩至 21.94 mm，通孔由 5 个减至 3 个。单对和三对声明均冷算到 107/110 网，90 对配长通过。当时 A10、A12、BA2 仍开路。保留工艺冲突、预算回滚和回流风险记录。[后续修复和剩余缺口](docs/ddr-readback.md)单列。

</details>

## 0.71 · 八层混合接口板的引脚与供电路径

整板布局现在会检查球阵引出压力，尝试兼容引脚，并在布通后重新核对去耦、探点和非镀孔周边铜。第 15 题从原始中文需求重建 131 件、67 网和 11 个探点。与前版相比，初始展开减少 58,356 步，少用 5 个孔，参考投影中断减少 40 段。叠层和混装配合仍缺证据，未校正 ADC 误差约 1.965%，超过 1%。

公开十题正式 L3 为 6/10，L1、L2 各 9/10，未分级 0。L4 和原合同均为 0/10。仅供离线设计与审查。

[混合板的失败与修复](docs/project-071.md) · [复验与接口成本](docs/validation-071.md) · [工程证据](output/v0.71.0/project71)

## 0.70 · 球阵外围扇出与钻孔回读

当规则球阵内部放不下普通贯孔时，`hardware_project` 可以在阵列外围交错排孔。第 9 题八层板的 61 个已连接球各自到达独立的首孔，38 个网络全部连通。成孔直径上偏 100 µm、每孔每轴偏移 50 µm 的压力条件下，异网孔距最小余量约为 8.58 µm。残环、成孔下界和阻焊套准仍有限制。

公开十题正式 L3 保持 6/10，L1 和 L2 各 9/10，未分级 0。L4 和原合同均为 0/10。没有实物验证、投产或认证结论。

[扇出算法与工艺边界](docs/project-070.md) · [逐板验收与成本](docs/validation-070.md) · [工程证据](output/v0.70.0/project70)

## 0.69 · 异面逃线和电热求解

`hardware_project` 接入固定端点的异面搜索。遇到阻挡时，求解器可以在原搜索预算内移动附近的换层孔、重接支路，再核对已有配长结果。电热求解共用稀疏矩阵列索引，三组固定回放的中位耗时下降 9.28% 至 13.91%。

公开十题正式 L3 保持 6/10，L1、L2 各 9/10，未分级 0。第 11 题存储总线严格合格 80/110，物理连通 87/110，另有 6 对超差和 18 对未测。回流投影中断净增 8 段。L4 和原合同均为 0/10，无实物、投产或认证结论。

[复跑与局限](docs/project-069.md) · [十题复验、退化与成本](docs/validation-069.md) · [工程证据](output/v0.69.0/project69)

## 0.68 · 八层 BGA 逃线与存储总线配长

`hardware_project` 根据工艺卡安排球阵出口，检查过孔的双面开窗并回读制造数据。存储总线在原预算内尝试修短、补偿和整段换层。供电分析支持圆形焊盘热源细化，保留不同网格的计算与拒算证据。

公开十题正式 L3 保持 6/10，L1、L2 各 9/10，未分级 0。BGA 38/38 连通，三项制造条件待证，热压力样本温升 63.462 K 超过 30 K。存储总线严格合格增至 78/110，仍有 25 个物理开路。L4 与原合同均为 0/10，无实物、投产或认证结论。

[复跑与模型限制](docs/project-068.md) · [十题复验、退化与成本](docs/validation-068.md) · [工程证据](output/v0.68.0/project68)

## 0.67 · 四层 USB 双向布线与功耗复算

`hardware_project` 为全速 USB-C 转 UART 生成双向布线、板边与定位孔、接地铜桥及探测点。打开已有工程时重算热工况。高速存储工程的默认简报返回开路数量、最差配长偏差和完整问题列表摘要，详情保留原始失败。

公开十题正式 L3 仍为 6/10，L1 和 L2 各 9/10，未分级 0。USB 制造工艺 M09 通过，定位柱配合与依赖装配的测试接入仍未证实，输入预算压力温升 79.226 K 超出 30 K 限值。L4 与原合同均为 0/10。没有投产、实物或认证结论。

[原题重建与已知限制](docs/project-067.md) · [逐板分级与接口成本](docs/validation-067.md) · [同版工程证据](output/v0.67.0/project67)

## 0.66 · 六层重铜、双面综合与高速存储诊断

`hardware_project` 复用同一组工程与制造接口。六层三相板从登记叠层生成接地铜网，重查孤铜、窄缝、残铜差和探测接入。八层双面控制板可从需求生成 131 件、67 网的审查工程。高速存储板会返回包含未闭合条件的拒绝记录。

公开题正式 L3 从 5/10 增至 6/10，L1 和 L2 均为 9/10。三相板按名义尺寸通过制造数据复核，缩孔压力条件下存在插针干涉。双面控制板有混合引脚和压合缺证，ADC 误差超限。高速存储仍有开路和长度失败。L4 与原合同仍为 0/10，未进行投产、上电或认证。

[原题重建与限制](docs/project-066.md) · [十题分级、计时与接口成本](docs/validation-066.md) · [同版证据](output/v0.66.0/project66)

## 0.65 · 八层 BGA 与三相功率板

`hardware_project` 可从中文需求自动生成八层球阵控制器和六层三相功率板。两者都交付可编辑原理图、PCB、BOM、装配坐标、Gerber 及钻孔数据，并独立核对同一修订的连接、装配与测试接入。

公开十题 L1、L2 各 8 题，正式 L3 保持 5 题，2 题未分级。两块新板的工艺证据仍不完整，三相板的测量范围与保护动作区间重叠。L4 与原合同均为 0/10。只作离线审查。

[重建工程](docs/project-065.md) · [逐题复核、性能与接口成本](docs/validation-065.md) · [八层 BGA](output/v0.65.0/project65/peers/9/cold/initial/package) · [六层三相](output/v0.65.0/project65/peers/12/cold/initial/package)

## 0.64 · 双路降压与供电端口

`hardware_project` 可从中文需求生成四层双路降压板。两路稳压各自校验电感后输出、反馈和自举，按同一版实际铜图复核装配与测试端口。

公开题正式 L3 从 4/10 增至 5/10，L1、L2 各 6/10，4 题未分级。第 5 题 USB 仍缺混合孔薄板的叠层证据。第 4 题的纹波、热边界与全工况效率仍待验证。L4 和原合同均为 0/10。L3 只代表设计和制造数据通过离线复核。

[生成双路降压板](docs/project-064.md) · [独立核对和调用成本](docs/validation-064.md) · [图纸与制造数据](output/v0.64.0/project64/peers/4/cold/initial/package)

## 0.63 · 精密采集与 USB 差分接口

从原始中文需求开始，`hardware_project` 现能生成四层精密采集板和 USB-C 转 UART 板。两者沿用原理图、PCB、物料与坐标输出，按实铜检查装配和探点。默认只返回修订、风险与证据入口。

公开组正式 L3 从 3/10 增至 4/10，新增精密采集板。L1、L2 各 5/10，5 题尚未分级。USB 接口板达到 L2，仍缺符合插座厚度与混合孔工艺的叠层证据。精密采集仍缺全温误差及主机边界。L4 和原合同均为 0/10。L3 不含电气放行、实物或认证。

[运行两种工程](docs/project-063.md) · [独立复核和调用成本](docs/validation-063.md) · [精密采集图纸与制造文件](output/v0.63.0/project63/peers/3/cold/initial/package) · [USB 工程](output/v0.63.0/project63/peers/5/cold/initial/package)

## 0.62 · 从 CAN 与 RS-485 需求生成审查工程

同一 `hardware_project` 入口现覆盖双层采集、四层 MCU 和 CAN 与 RS-485 接口板。公开组 10 题里有 3 题经独立复核达到 L3，完成无实物阶段的单板设计和制造数据验收。L1、L2 也各 3 题，7 题尚未分级。L4 与原合同均为 0/10。独立盲题继续封存。

[接口板示例](docs/project-062.md) · [同批验证和调用成本](docs/validation-062.md) · [分级范围](docs/acceptance-stages-060.md) · [完整原理图、BOM、PCB 与 CAM](output/v0.62.0/project62/peers/6/cold/initial/package)

接口板从原题冷启动生成 21 件、66 个端子、15 个网络。独立检查覆盖引脚、供电连接、去耦、装配及三个探点。输出保留 `structure_only` 和工程阻断。60% 效率假设下两种负载分配都超出 30 K 温升限制。未知的应用额定、外部条件和未完成的修改回滚单列。所有图纸与制造文件仅供审查，未投产、未实测、未认证。

## 0.61 · 从双通道采集需求到制造数据

在 Windows x64 便携包根目录执行以下命令。两个工程共用 `hardware_project`、原理图、布线、装配、测试接入、制造文件和回读流程。默认返回简报，完整资料随工程保存在本地。

```powershell
dist/aieda.exe hdi examples/adc_data/request.json --out build/capture61
dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller61
```

在本地数据副本中登记兼容的 ADC 或补充滤波元件后，同一个可执行程序就能重新选型并布线。新增 ADC 在原滤波设置下因单点温升 58.43 K 超过 30 K 而落选。改滤波后的方案温升较低，但去耦绕行变长，制造复核发现窄缝和空腔。两次换件试验都单独留档。

两种工程通过 L1 至 L3，公开成绩各为 2/10。另 8 题未分级。L4 和原合同端到端均为 0/10，未开启盲测。没有生产、实物或认证结论。

[数据和接口](docs/project-061.md) · [独立验证与调用成本](docs/validation-061.md) · [采集工程](output/v0.61.0/project61/peers/1/cold/initial/package/) · [四层 MCU](output/v0.61.0/project61/cold/initial/package/) · [原始十题](output/v0.61.0/current_public.json)

## 0.60 · 端子负载、热点改线与独立回读

在 Windows x64 便携包根目录执行 `dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller60`。工程入口从中文需求生成独立可编辑的四层 MCU 工程。发现开关应用条件缺口时，会尝试将控制支路迁移到空闲端子，搜索局部走线并保留每个候选的结果。

新增 `control_header`、`thermal_spread` 和 `rail_audit.feedback`。可从实际热点反查铜线，在保持旁路端点和过孔的条件下比较换角、加宽与局部偏移。变更后重新求解，每档热网格都要使用同一份铜。对照程序分别回读电源网络、接触面、开窗及制造文件。

十道公开题中，四层 MCU 已通过自主设计、布局布线和制造数据三级审查。其余 9 题未分级。整板离线验证仍为 0/10，未开启盲测。

[分级说明](docs/acceptance-stages-060.md) · [调用和模型](docs/project-060.md) · [验收与成本](docs/validation-060.md) · [首板分项证据](output/v0.60.0/project60/contract.json) · [候选温升](output/v0.60.0/project60/physical/spread.json)

## 0.59 · 电源误差复核与热网格修正

在便携包根目录执行 `dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller59`，可从中文需求生成四层 MCU 工程。`rail_envelope` 增加 `polar_sheet`，按实际圆盘和孔壁剖分铜平面。`rail_audit` 可以定位同一条走线在热网格中被分断的位置，按预算细化并重新求解。

在第 2 题的 75 ℃ 等温铜模型中，500 和 400 µm 两档的 267 项观测与独立参考相比，最大偏差上界分别为 0.748 和 0.609 µV。原始浮点负值保留，供电顺序由铜连接和传递系数独立复核。实际负载、散热及 400 kHz 服务仍缺证据。公开端到端 0/10，独立题继续封存。

[请求与模型边界](docs/project-059.md) · [同板复验](docs/validation-059.md) · [时钟与上升沿](docs/clock-release-059.md) · [电容筛查](docs/mlcc-screen-059.md)

## 0.58 · 电源误差和侧向散热支路

在便携包根目录执行 `dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller58`，从原始中文需求生成四层 MCU 工程。对同一份板源调用 `rail_envelope`，可用 `circular_land` 计算走线到理想圆盘等势边界的距离。通过 `heat_branch` 可自动搜索中段扩铜及侧向导热孔，保留冻结区、失败记录和未采纳的候选。

在这块板的 75 ℃ 等温铜模型上，对照独立片阻解的 267 项观测，400 µm 网格的最大偏差上界从 5.3212 降至 0.9386 µV。500 µm 档仍为 1.1352 µV。实际运行负载、启动、热边界和时钟条件尚不完整。第 2 题六组门槛通过四组，M02–M08 继续阻断，公开题 0/10。五道独立题保留封存。

[接口及模型](docs/project-058.md) · [复验与限制](docs/validation-058.md) · [热分支](docs/heat-branch-058.md) · [供电反例](docs/rail-topology-058.md)

## 0.57 · 多触点稳压器重布、热流细化与独立复验

运行 `dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller57` 从冻结的中文需求重建四层 MCU 工程。对生成的源可调用 `mcu_supply_trials` 自动重排多触点供电器件，或通过 `rail_audit` 按首轮热流选择局部网格。

主板在两次 Windows 冷启动中重现，37 件、20 网全通。四张替代供电板由上轮的 16、16、17、17 网连通提升到各 20/20 网，已分别复算电流分配。在偏流和使能电流假设为零的压力下，未扩铜的替代板 64 个热工况全部超限。未切换主板。首板六组验收通过四组，M02–M08 仍缺证据，公开组 0/10，独立题继续封存。

[操作与模型](docs/project-057.md) · [数值与复验](docs/validation-057.md) · [替代板散热对比](docs/branch-thermal-057.md) · [时钟与器件边界](docs/clock-replay-057.md)

## 0.56 · 分段扩铜、局部热网格与替代电源

`dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller56` 从原始中文需求生成可编辑的四层 MCU 工程。内核沿真实过孔支路分段扩铜，复验去耦、供电端序与热响应。可在同一修订上搜索多输出脚供电拓扑、比较晶体两侧电容和局部热网格。

Windows 两次冷启动得到相同的 24 项文件及交付回执，37 件、20 网、297 段、71 个布线孔。四组替代供电仍有未通网络。较弱换热时分片铜模型温升 31.06 K，超过 30 K 上限，局部细化模型给出不同结论。首板 M02–M08 仍缺证据，公开题端到端 0/10。未送厂、上电或实物验证。

[新增接口与算法](docs/project-056.md) · [本轮测量与限制](docs/validation-056.md) · [首板追踪](docs/first-board-050.md)

## 0.55 · 按接口选配电源、贴片排针与制造检查

`dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller55` 从中文需求重建四层 MCU 候选。内核按端口功能选配电源与 NC，搜索焊盘出口并从加工窗口反推过孔焊环。独立复核装配图、Gerber 层角色、孔镀层和探针空间。

同一修订在两次 Windows 冷启动中重现。首板的制造、装配与测试组通过软件复核，仍有七项证据不足，涉及工作电流、器件额定、热网格、晶体和外部接口。公开题端到端仍为 0/10。没有送厂、通电或实物认证。

[运行与模型](docs/project-055.md) · [复验与限制](docs/validation-055.md) · [前版起点](docs/first-board-050.md)

## 0.54 · 供电端序、热路径与表层铜联合搜索

`dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller54` 从原始中文需求生成四层 MCU 候选。供电树、时钟外围、散热路径和表层铜修改共用一次候选复核。按端子报告工作上限的证据缺口，在最终铜图上复算供电与回流，并从制造文件回读焊盘、钻孔和封闭铜缝。

同一题仍有八项证据不足。外部负载、封装接触、弱对流、晶振启动、总线服务和工艺公差尚不能全部证明。公开原题端到端仍为 0/10，独立盲题继续封存。

[运行与模型](docs/project-054.md) · [验证与限制](docs/validation-054.md) · [原始起点](docs/first-board-050.md)

## 0.53 · 按供电脚和实际布线检查四层控制器

`dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller53` 从原始中文需求重新搜索控制器、外围和叠层。可选器件独立加载，默认器件库保留旧版回放。控制器搜索会检查多个电源域、引脚间的电位次序、按键偏置、局部近距铜缝、热路径和实际装配标记。MCP 沿用 `inspect`。

公开第 2 题的候选为 37 件、20/20 网。端子分流、晶振起振、400 kHz 实际服务率和制造公差还缺证据。弱对流温升有超限反例。公开原题完整通过数仍为 0/10。`ok` 仅表明成功生成审查包。

[入口与搜索](docs/project-053.md) · [验收与失败](docs/validation-053.md) · [供电](docs/mcu-supply-f0-053.md) · [电流分配](docs/mcu-load-053.md) · [时钟](docs/clock-feedback-053.md) · [接口边界](docs/clock-domain-053.md) · [工艺](docs/mcu-process-053.md) · [装配](docs/mcu-fab-053.md)

## 0.52 · 从原文生成四层控制器并复验

`dist/aieda.exe hdi examples/acceptance/hardware-project.json --out build/controller` 从中文需求及约束搜索供电、上拉电阻、限流和旁路，生成布局、布线、探点、原理图、装配标识和制造文件。MCP 复用 `inspect`。分支可在包含局部线宽与多组电流工况的工程上修改及撤销。

第 2 题候选含 36 件，接通 21/21。I²C 正偏角点仍超出 22 Hz，`signal_check` 保留硬失败。`ok` 表示成功生成审查结果。公开原题端到端仍为 0/10，独立盲题保持封存。

[接口](docs/project-052.md) · [复验与缺口](docs/validation-052.md) · [供电](docs/supply-052.md) · [时钟](docs/clock-052.md) · [工艺](docs/mcu-fab-052.md) · [探针](docs/fixture-window-052.md) · [端子](docs/mcu-erc-052.md)

## 0.51 · 叠层、电热与机械孔工艺

`dist/aieda.exe hdi examples/acceptance/stack-search.json --out build/stock-one` 从控制器需求重新生成探点板，在相同板厚和走线下比较铜厚及面层介质。返回每个候选的判据和最终审查包。使用 `point_stress=true` 替代示例中的 `nominal_point` 可对全部附加负载同时检查两种热模型。给定候选全失败时保留证据，不写成功包。

USB 修复可启用 `options.thermal_repair`。重新分析避空、双层铜厚、散热孔、阻抗角点和热敏感性。制造清单区分普通元件引脚孔、路由孔、填盖孔及非镀孔。所有结论限于离线审查。

[叠层](docs/stack-search-051.md) · [独立复核](docs/stack-parts-051.md) · [USB](docs/usb-thermal-051.md) · [孔处理](docs/finish-051.md) · [回归与成本](docs/validation-051.md)

## 0.50 · 同板混合采集与电热复核

`dist/aieda.exe hdi examples/acceptance/mixed-brief.json` 将同板 MCU 与双通道采集需求编译为共用电源入口和地的四层设计。控制器分配时钟、数据和两路片选，转换器从分频与角点约束中选择。使用 `review_package` 输出编辑包。电平和时序仍为条件筛查。

多板需求在 `recover=true` 时可增加 `power_repair=true`，同时复查缓冲负载与电源转换损耗。稀疏迭代复用规则行，仍执行全局残差检查。存储板的 `bus_domains.augment=true` 允许对拥堵网络执行有预算的局部拆线重连，失败保留前案。

[同板设计](docs/mixed-050.md) · [器件](docs/mixed-parts-050.md) · [布局](docs/compose-050.md) · [供电修订](docs/buffer-power-050.md) · [稀疏迭代](docs/rail-perf-050.md) · [DDR](docs/ddr-augment-050.md) · [复验](docs/validation-050.md)

## 0.49 · RMII 子板与跨板电平复核

`dist/aieda.exe hdi examples/acceptance/rmii-brief.json` 将中文需求编译为 PHY、磁性连接器、时钟与主机接口，按差分端点搜索布局并回验连续铜和叠层。审查包使用 `op=review_package`，以该文件的完整对象作为 `brief`。未校核外部主机、电源、隔离或有效电容时仅供审查。

多板需求支持 `recover=true` 派生接收缓冲候选，保留原方案。MCU 载板的 `claims` 可逐路声明 UART 和 I²C 负载。DDR 域约束增加 `remap=true` 可选端子再分配，必须同时考虑退化和额外搜索成本。

[接口子板](docs/rmii-049.md) · [器件和路径](docs/rmii-parts-049.md) · [缓冲修订](docs/logic-recovery-049.md) · [端口核对](docs/logic-ports-049.md) · [DDR](docs/remap-049.md) · [验证](docs/validation-049.md)

## 0.48 · 可编辑审查分支与 MCU 交付

`dist/aieda.exe hdi examples/acceptance/mcu-package.json --out build/mcu-review` 从中文需求选择器件、分配引脚、生成实际测试探点及可重放制造数据。使用新的输出路径。原方案和高负载条件的失败均保留。当前结果供审查，禁止据此推断实际可生产。

在同一 MCP 连接的 inspect / hdi 中使用 `review_open`、`review_move`、`review_read`、`review_undo` 和 `review_close`。局部移动只更新相关端点，已有铜和探点受保护。命令行 `review_replay` 按前置修订和操作顺序从原始需求重建分支。DDR 固定端点求解器可显式设置 `bus_domains` 优先保证供电与参考网络，该策略会牺牲部分普通信号。

[编辑协议](docs/branch-048.md) · [MCU](docs/carrier-048.md) · [器件审查](docs/mcu-evidence-048.md) · [存储布线](docs/domains-048.md) · [复验](docs/validation-048.md)

## 0.47 · 扰动复算与电路改版

`dist/aieda.exe hdi examples/acceptance/precision-review.json` 从公开精密采集需求生成设计，提取参考、地和两处去耦的三端口电阻，联合计算误差及周期脉冲响应。使用 `sweep` 批量改变漏电、参考偏差或脉冲。一项超限即返回失败。

在精密 ADC 或 CAN 与 RS-485 的中文 review 请求中加入 `"recover":true` 可比较实际改版。原设计、未布通分支和工程证据缺口保留。采集板修订必须重新通过电气、铜层、接触和误差筛查才能导出审查资料。接口不会把候选自动写回原案。

[误差模型](docs/precision-review-047.md) · [前端修复](docs/precision-recovery-047.md) · [独立证据](docs/precision-evidence-047.md) · [通信板修复](docs/carrier-recovery-047.md) · [工艺复核](docs/can-evidence-047.md) · [复验](docs/validation-047.md)

## 0.46 · 一次生成可编辑设计与审查包

`dist/aieda.exe hdi examples/acceptance/review-package.json --out build/first-review` 将双路采集需求编译为候选比较、原理图、加入探点的可编辑 PCB、制造文件与核验清单。需使用新的输出目录。每个文件都有对应摘要，便于分批读取。自动选型或重新布线保留失败尝试。所有输出仅供离线审查。

`dist/aieda.exe hdi examples/acceptance/usb-repair.json` 在双向插接约束下搜索真实铜线与折返布局。两个方向均有可行干路，但压力温升超限。DDR 新增可选多网协商，保留旧输入、预算和全部失败。

[请求与文件](docs/review-package-046.md) · [USB 重布](docs/usb-repair-046.md) · [电气与工艺](docs/usb-review-046.md) · [DDR 协商](docs/ddr-mesh-046.md) · [复验](docs/validation-046.md)

## 0.45 · 原理图、跨面引出与多板需求

`dist/aieda.exe hdi examples/acceptance/fpga-wide.json --out build/wide` 根据时钟、端口与 Bank 需求生成四层载板。可选的 bridge 策略在相同布局和选脚上把 29/31 提高到 31/31，代价是增加过孔。新增 `schematic_review` 可投影已绑定的端子和网络，按需输出 SVG。图中保留开路及上游阻断状态。

`dist/aieda.exe hdi examples/acceptance/system-brief.json` 生成分板设计，自行识别 MCU 复用、插座及供电端，生成 UART 和 SPI 接线候选。样例保留电平和上游热阻断。BGA 示例 [bga-package.json](examples/acceptance/bga-package.json) 显式指定稳压器封装修订。

[多板输入](docs/system-045.md) · [原理图](docs/schematic-045.md) · [跨面布线](docs/fpga-bridge-045.md) · [DDR 预留层](docs/ddr-lanes-045.md) · [封装与供电](docs/bga-audit-045.md) · [复验](docs/validation-045.md)

## 0.44 · 共地传感器接口和板间连接

`dist/aieda.exe hdi examples/acceptance/sensor-brief.json --out build/sensor` 从有序的 4–20 mA 和 0–10 V 输入生成四层采集板。也可调用结构化 `sensor_interface`。筛查含满量程激励、电阻发热、输入与回流铜、参考及误差预算。制造审查会从输入重新计算。

`dist/aieda.exe hdi examples/acceptance/interconnect.json` 联合生成三板，搜索 UART、SPI 插座、控制脚、线序与返回端。按电源极值计算逻辑裕量。样例能完成接线，仍有 8 路电平适用范围及上游热问题。

[传感器与限制](docs/sensor-044.md) · [板间连接](docs/interconnect-044.md) · [验证报告](docs/validation-044.md)。均为离线审查，不提供防护、装配、生产或精度保证。

## 0.43 · FPGA 载板和 DDR 全板搜索

用 `dist/aieda.exe hdi examples/acceptance/fpga-brief.json --out build/carrier` 从中文供电、外部时钟、JTAG 和 GPIO 分组生成载板审查件。用 `dist/aieda.exe hdi examples/acceptance/ddr-recover.json` 在原 DDR3L 工程上比较全板方案。增加 `"detail":true` 可查分配、搜索、未连接端子和约束证据。

[载板](docs/logic-043.md)原例 25/25 网连通，宽接口例 29/31。前者的制造回读通过，动态负载和时序仍待复核。[存储板](docs/ddr-recover-043.md)可同时接通两个平面和全部配长网络，普通网络仍有开路。[验证报告](docs/validation-043.md)分列原题、诊断候选与未覆盖条件。

## 0.42 · 从审查失败生成候选

用 `dist/aieda.exe hdi examples/acceptance/acquisition.json` 比较两种 ADC。将文件换成 `bus-converter.json` 或 `bus-thermal.json`，可分别检查降压取样和原稳压方案扩铜。用 `usb-margin.json` 和 `mixed-margin.json` 搜索差分宽度、间距和叠层。默认返回精简结果，添加 `"detail":true` 读取详细证据。

[模拟采集](docs/sar-042.md)在 0.5 mm 网格的最大温升从 38.15 K 降至 12.08 K，条件误差增加约 0.71 mV。[双总线](docs/spread-042.md)保留超温原案和未证实的候选。[差分调参](docs/link-optimize-042.md)后需重新核验实际工艺。[局部修改](docs/eco-042.md)允许预览、独立检查和回滚。候选、审查文件和工程放行分开记录。见[验证报告](docs/validation-042.md)。

## 0.41 · 三相桥的信号与功率布线

`dist/aieda.exe hdi examples/acceptance/phase.json` 生成连接、器件和保护条件分析。运行 `dist/aieda.exe hdi examples/acceptance/drive.json` 可继续布局、布线和冷复核。普通 HDI 板也可按[功率布线约定](docs/power-041.md)声明重载端子、宽度、缩颈与过孔冗余。

96 件板布通 58/58 网，延时复位变体布通 59/59 网。两者均有 12 项动态失败和 6 项未知，且欠压恢复没有足够裕量。自动流程阻止工程放行。详见[电路与模型](docs/phase-041.md)、[器件证据](docs/phase-parts-041.md)和[验证报告](docs/validation-041.md)。仅限离线设计。

**旧 USB 方案复核警告**。独立细网格重算得到 99.148 Ω，超过 99 Ω。公开第 5 类工程重新判为 FAIL。历史原生检查和逐截面证据均保留。

## 0.40 · 以太网、USB 和模拟采集的协同布局

运行 `dist/aieda.exe hdi examples/acceptance/ether.json` 合成多接口原理连接和 BOM，或用 `dist/aieda.exe hdi examples/acceptance/integrated.json` 进行布局、分组布线和叠层筛查。中文 `hardware_brief` 支持按通道数、采样速率、差分目标等条件提交。原理、引脚和工艺边界见[综合板](docs/ether-040.md)、[器件](docs/ether-parts-040.md)、[布线](docs/groups-040.md)与[验证报告](docs/validation-040.md)。

公开第 15 类的 131 件板达到 67/67 网，制造图独立回读一致。USB 与以太网的阻抗仍有越界，模拟满量程需比例换算，电热与 EMC 待审。审查级文件不能直接用作生产依据。

## 0.39 · 存储总线和逐段时延

在便携包目录执行 `dist/aieda.exe hdi examples/acceptance/flight.json`。用 `ddr_controller` 合成电源树、封装和连接，用 `ddr_explore` 搜索总线布局与走线，或用 `bus_audit` 复核已有铜。中文 `hardware_brief` 也可提交第 11 类存储需求。相同十进制工程量的单位变换加入输入摘要回归。

50 网总线试片在第 26 次搜索同时满足连通、90 项长度关系和三个角点的飞行时间条件。含电源和去耦的完整候选最高 45/110，时钟偏差仍冲突，工程阻断。见[复验](docs/validation-039.md)、[布线](docs/bus-039.md)、[电路](docs/ddr-039.md)和[器件](docs/ddr-parts-039.md)。

## 0.38 · 从各路额定值到降压电源板

在便携包根目录运行 `dist/aieda.exe hdi examples/acceptance/buck38.json --out build/buck-review`，指定尚未使用的审查目录。也可用 `hardware_brief` 提交中文的输入电压范围、各路电压电流、负载区间、稳态偏差、带宽、纹波和满载效率。支持一至两路独立同步降压。输出含可编辑板源、实际铜回路、物料和有条件的电气筛查。纹波等指标超限时拦截导出。

局部回流把示例的最坏稳态偏差从 2.96% 降到 2.68%，同时增加了续流投影面积。负载动态、器件极限与板厂工艺还缺证据。七类公开需求可编译，完整工程验收仍无通过项。

[综合方法](docs/buck-038.md) · [物料证据](docs/buck-parts-038.md) · [反馈和纹波模型](docs/ripple-038.md) · [复验记录](docs/validation-038.md)

## 0.37 · 从中文需求生成 PCB 审查候选

在便携包根目录执行 `dist/aieda.exe hdi examples/acceptance/hardware.json --out build/adc-review`。示例只给出中文需求、尺寸与层数，输出四通道精密采集板审查资料。切换到 `stage=compile` 可检查结构化需求和假设，`detail=true` 可取回可编辑设计、候选记录和未闭合条件。

目前支持受控中文的六类工程。十个公开开发题中四个得到审查资料，两个被热约束拦截，四个尚不支持。六类都未达到完整工程验收。

[中文接口与边界](docs/brief-037.md) · [精密采集](docs/precision-037.md) · [器件资料核验](docs/precision-parts-037.md) · [单预算路由](docs/frame-037.md) · [验证结果](docs/validation-037.md)

## 0.36 · 多候选布线与多端电源

在便携包根目录运行 `dist/aieda.exe hdi examples/acceptance/bga.json`。要求 144 球 MCU、两路 SPI、两路 UART、SWD 和 16 路 GPIO 同时可用。加入 `"detail":true` 可取得原理图、元件表、引脚分配、自动布局布线结果和供电模型。选用 `portfolio` 可比较多个布线策略并保留代价和退化记录。标称电热筛查通过，附加压力工况超限，整体资格未知。

[八层工程](docs/bga-036.md) · [球位和器件](docs/bga-parts-036.md) · [走线与逃逸](docs/coupon-036.md) · [多端压降](docs/envelope-036.md) · [验证结果](docs/validation-036.md)

## 0.35 · 多层固定端点与双层采集

在便携包根目录运行 `dist/aieda.exe hdi examples/acceptance/analog.json`。引擎从双通道采集要求选择元件、生成原理图与 48 × 32 mm 双层 PCB。13 网已布通，集中热源筛查仍超过 30 K，不导出该工况的整板制造文件。可用 `detail=true` 取得完整候选、原始失败及电热输入。

[固定端子路由](docs/perimeter-035.md) · [采集原理和接口](docs/analog-035.md) · [热源与导热](docs/sheets-035.md) · [验证报告](docs/validation-035.md)

## 0.34 · 从原理图核对制造文件

将详细设计交给 `hdi` 的 `fabrication_review`，一次核对原理图、BOM、供电测试点和制造文件。指定 `repair=true` 生成保留原走线的分支，按原差分要求与电热工况复核。用 `files` 比较实交字节。示例和可执行步骤见[复核接口](docs/validation-034.md)、[测试点约束](docs/dft-034.md)和[独立读回](docs/readback-034.md)。

双总线与两个 USB 候选各补入 3 个测试点。双总线过热工况和原 USB 开路仍被拒绝。所有制造输出仅供离线审查。

## 0.33 · 回流路径与电热联合复算

[USB 换层候选](examples/acceptance/usb-return.json) 的引脚和 4 mm 支路上限与原输入一致。该路径按过孔间距和外介质厚度约束生成。背面局部接地铜必须覆盖内段并接到两端回流孔。[双总线输入](examples/acceptance/can485.json) 给定显式负载，超过温升限值时禁止输出该工况的制造文件。

~~~powershell
.\dist\aieda.exe hdi examples/acceptance/usb-return.json --out usb-return
.\dist\aieda.exe hdi examples/acceptance/can485.json
~~~

第一条生成 15 网、42 个孔的研究候选，截面阻抗筛查覆盖不同轴向节距。第二条 14 网连通，60/50 mA 工况热筛查失败。两者均未取得量产或协议资格。详见[回流铜](docs/fold-033.md)、[双总线装配](docs/can485-033.md)、[电热模型和验证](docs/validation-033.md)。

## 0.32 · 从 USB 电气条件到差分走线

[公开输入](examples/acceptance/usb.json) 只指定功能、电气目标、工艺和计算约束。命令从器件档案生成可编辑的 18 件装配、双向触点和保护网络，试排、布线，再按失败端子局部限制排针位置。

```powershell
.\dist\aieda.exe hdi examples/acceptance/usb.json
$q = Get-Content -Raw examples/acceptance/usb.json | ConvertFrom-Json
$q.max_stub_um = 8000
$q | Add-Member -NotePropertyName detail -NotePropertyValue $true
$q | ConvertTo-Json -Depth 12 -Compress | .\dist\aieda.exe hdi - --out usb-exploration
```

**原 4 mm 支线设计限值仍失败，13/15 网，阻止 CAM。** 第二条是单独的 8 mm 研究条件，15/15 网，39 孔。主干三组假设截面的差分阻抗为 84.903 至 92.519 Ω。电流上限、完整链路及制造资格未知。详见[数据依据](docs/usb-parts-032.md)、[布局](docs/arrange-032.md)、[差分求解](docs/link-032.md)与[独立验证](docs/validation-032.md)。

## 0.31 · 按中文需求生成 MCU 接口板

编辑 [mcu.json](examples/acceptance/mcu.json) 中的需求文字和工作假设。以下命令从本地能力库选型，枚举外设引脚组合，选择 I²C 上拉，执行真实布局布线、带载电热复核并导出候选。当前仅覆盖限定语法和已有能力档案。

```powershell
.\dist\aieda.exe hdi examples/acceptance/mcu.json --out mcu-candidate
.\dist\aieda.exe verify mcu-candidate
```

[公开四层 MCU 验证](docs/mcu-031.md) · [铜阻反馈](docs/copper-031.md) · [补充器件证据](docs/evidence-031.md) · [输入规则与集成回归](docs/validation-031.md)

示例的 MCU 电流为假设值 10 mA，改成 50 mA 后 6 个方案均超过温升限制。程序保留失败信息，不导出违规候选。制造、电子行为及完整工程均需进一步审查。

## 0.30 · 从中文约束搜索无源电路

在解压目录编辑 [brief.json](examples/acceptance/brief.json) 的 `text`，指定板框、层数、输入峰值、源阻抗、负载电阻和各频点的增益区间。在 PowerShell 中运行以下命令，将候选导出到新目录。

```powershell
.\dist\aieda.exe hdi examples/acceptance/brief.json --out filter-candidate
.\dist\aieda.exe verify filter-candidate
```

内核从可替换的器件池搜索连接结构和参数，检查标称值和容差端点，生成原理图、可编辑板源和制造文件。当前仅支持[限定语法和理想 RC 模型](docs/validation-030.md)。超出语法的硬条件会得到错误与分句位置，缺少工况的器件额定验证保留未知。

其他入口包括[固定端点布线](docs/endpoints-030.md)、[基于实布结果的布局反馈](docs/feedback-030.md)和[器件证据审查与封装修订](docs/device-030.md)。

## 0.29 · 联合逃逸、布局恢复与无源电路自动交付

[自动布线](docs/routing-029.md) · [自动布局](docs/placement-029.md) · [器件与拓扑](docs/catalog-029.md) · [工程验证与复现](docs/validation-029.md)

在解压根目录运行以下命令。输出目录必须尚不存在。

```powershell
.\dist\aieda.exe hdi examples/acceptance/passive.json --out rc-board
.\dist\aieda.exe verify rc-board
.\dist\aieda.exe eval rc-board/source.board
```

示例给定源、负载、两处频响范围、阻容池与板框。引擎枚举无源连接图，计算器件容差角点，再对候选进行两种自动布局、走线及制造文件回读。目录中保留可编辑板源、原理图与 PCB 视图、BOM、坐标、Gerber、钻孔及验证清单。MCP 复用 `inspect` 的 `topic=hdi`，同一请求加 `detail=true` 可读出板源、电路模型、失败原因与择优依据。MCP 不写盘。

现有板可在 `rules` 指定 `placement=graph`。HDI 的联合逃逸适用于每网一个阵列端子、测试点可自由分配的子问题。对指定远端的布线能力需另行评估。选型与软件验证均不能据此推断可投产。历史工程中的 OREG 孔距与原厂器件不符，详见工程验证。

## 0.28 · 从失败证据重新设计硬件

[离线交互审查](output/v0.28.0/review.html) · [系统架构与模型](docs/architecture-028.md) · [CLI、DSL、MCP](docs/protocol-028.md) · [七组工程和限制](docs/validation-028.md) · [性能与回归](docs/performance-028.md) · [复验与重建](docs/replay-028.md)

引擎把硬件需求绑定到计算结果，指出失败条件、关联端口和证据，再按规则提出可回滚的电路和 PCB 修改。每条候选保留独立变更、受影响模块、风险与实算结果。新增动态故障链、额定审核、电源树、回馈能量、长时外部激励和每轮局部细化的电热反馈。

**软件通过发布检查，伺服整机尚未合格。** 旧厚铜板有 24 个有效点超过 0.10 A。固定原 1,080 点后，联合通过从 266 点提高到追加 AD8410A 候选的 900 点，三相同时从 48/360 提高到 240/360。该候选的板温升峰值为 19.963 K，局部网格跨度 0.336 K。仍有采样时序、长时电流、保护响应、SOA、真实 BOM 和装配问题。未通电、制造或认证。

完整与精简 Windows x64 包均可从解压根目录运行以下命令。`ok` 表示调用处理结果，完整工程是否通过要检查 `summary.status`。

```powershell
.\dist\aieda.exe -V
.\dist\aieda.exe hdi examples/repair28/assembly.json
.\dist\aieda.exe hdi examples/repair28/qualify.json
.\dist\aieda.exe hdi examples/repair28/repair.json
```

[修订版板源及输出](output/v0.28.0/F/revised/) · [追加候选](output/v0.28.0/F/follow/) · [冻结后迁移](output/v0.28.0/G/) · [硬件验收](output/v0.28.0/verification.json) · [软件验证](output/v0.28.0/acceptance.json)

## 0.27 · 多板系统与周期稳态

[离线交互审查](output/v0.27.0/review.html) · [硬件系统和物理内核](docs/architecture-027.md) · [AI 操作](docs/protocol-027.md) · [工程、误差和阻断项](docs/validation-027.md) · [性能](docs/performance-027.md) · [复算与发布](docs/replay-027.md)

系统输入将板源、器件、引脚、连接器针序、供电域与故障场景关联起来。原生周期射击求解器按外部激励计算整周期损耗。通过异步闭锁与六路输出使能的电路候选检查故障暴露，按模型、电源、电流和热网格复核候选。解压 Windows 包后，在包根目录运行以下命令。

~~~powershell
.\dist\aieda.exe hdi examples/system27/A-three.json
.\dist\aieda.exe hdi examples/system27/assembly.json
.\dist\aieda.exe hdi examples/system27/faults.json
~~~

- [硬件需求](examples/system27/requirements.json)与[控制板](output/v0.27.0/D/source.board)对应 24 V 三相离线研究。功率板和控制板共 169 个元件、595 个必连端点，独立核对 20 对接口针脚。查看[厚铜候选板源](output/v0.27.0/E/stress/thick/power/source.board)、[系统 BOM](output/v0.27.0/E/stress/thick/bom.csv)及[两板连接](output/v0.27.0/E/stress/thick/interconnect.svg)。
- 候选 7 原双脉冲事件折算 74.46 mW，整条记录折算 139.53 mW。连续运行的 16 个角点中最坏为 47.04 mW，改用 4.7 nF 后降为 35.26 mW。脉冲和纹波承受能力仍待验证。
- **工程未放行。** 厚铜板 DREV 热点局部复算温升 60.73 至 61.25 K，超过 55 K 门槛。[阻断清单](output/v0.27.0/disposition.json)单列热、采样与保护结果。原三相板新增 108 组连续采样计划中，648 个时刻仅 120 个有效。保护模型含未知行为，替代电荷模型暴露 56 Ω 方案过压。审查页可查看两套模型、失效模式和热网格敏感度。所有激励仅供软件计算，无实物、制造或工业安全认证。

## 0.26 · 从铜电流分布到三相采样

[离线交互审查](output/v0.26.0/review.html) · [电磁与电路算法](docs/architecture-026.md) · [结构化接口](docs/protocol-026.md) · [六组工程与误差](docs/validation-026.md) · [性能与消融](docs/performance-026.md) · [复算与发布](docs/replay-026.md)

输入有方向的焊盘路径，按铜厚、平面和孔壁上的电流分布计算多端口模型。原生瞬态核在同一电路中联立六只 MOSFET、共享母线与回流、耦合电感、浮动星点和负载。采样模型将干扰传播到 ADC，输出误差预算和采样窗口。功率板优化按相同输入比较 192 个候选与工况组合，再对入选方案复查铜、损耗和板温。

下载便携包并解压后，在根目录运行以下命令。完整三相波形较大，可通过 MCP 分页读取。

```powershell
& ./dist/aieda.exe hdi examples/field26/A.json > ports.json
& ./dist/aieda.exe hdi examples/field26/D.json > joint.json
& ./dist/aieda.exe hdi examples/field26/F.json > split.json
Start-Process ./output/v0.26.0/review.html
```

**使用边界**　重布板在声明的 108 个动态工况中将最坏采样干扰降低 80.47%。六款器件中只有一款的独立 Qoss 对照达到 10% 目标。旧半桥候选 11 在新模型下越限。新增候选仍需核查吸收支路负荷、SOA 和封装热边界。全部为软件与数值证据，无实测或投产批准。

## 0.25 · 从 PCB 铜几何计算开关瞬态

[本地交互审查](output/v0.25.0/review.html) · [电路与寄生算法](docs/architecture-025.md) · [CLI、DSL、MCP](docs/protocol-025.md) · [工程与模型误差](docs/validation-025.md) · [性能与回归](docs/performance-025.md) · [复现](docs/replay-025.md)

从实际焊盘、过孔和回流路径生成带互感的降阶网络。Rust 内核按电荷和磁链积分，联立驱动器、上下管、外部脉冲与负载求波形，再把耗散送入热场。可查询六款硅 MOSFET 的曲线、相同工况下的 17 个半桥候选，以及三相独立 Kelvin 采样改板。

解压便携包后从根目录运行。离线报告在浏览器中打开，原始数据与图在相邻目录。

```powershell
.\dist\aieda.exe hdi examples/pulse25/B.json
'{"op":"dynamic_model","mpn":"CSD18540Q5B"}' | .\dist\aieda.exe hdi -
Start-Process .\output\v0.25.0\review.html
```

24 V 半桥的入选方案自动增加、放置并布通 RC 支路。下管峰值由 75.14 V 变为 34.39 V，代价是额外耗散与板温升高。原板越额定、参数敏感性、独立求解偏差与采样动态风险均保留。只完成软件和离线模型验证，工程资格与硬件测量均未通过验证。

## 0.24 · 功率电子与统一铜几何

[六块板的离线审查](output/v0.24.0/index.html) · [统一物理模型与大电流布线](docs/architecture-024.md) · [CLI、DSL、MCP](docs/protocol-024.md) · [工程证据与阻断项](docs/validation-024.md) · [性能、消融与误差](docs/performance-024.md) · [复现步骤](docs/replay-024.md)

同一份铜轮廓驱动制造输出、导电场和热计算。保留物理引脚、分段线宽、PTH、分层孔、局部铺铜和接触电阻。AI 可以给定电流与压降预算，比较候选、查询损耗与分流，并复算有版本约束的工况。

解压后直接运行，生成文件时请使用新目录。

```powershell
./dist/aieda.exe hdi examples/power24/C-summary.json
./dist/aieda.exe hdi examples/power24/B-search.json
./dist/aieda.exe hdi examples/power24/C.json --out review-C
```

原 p06 的 36 个工况均通过计算筛查。工业电源板 B 的铜损减少 25.77%。32 通道工程的 34 次网格试验均在原 0.5 K 门槛内。半桥自身的网格敏感性仍偏高。四层密集阵列恢复旧版连接数，高预算组 28/35 全通，6021/6220 网连接。

**工程限制**　六块板均为供审查的离线候选。所有功率器件结温保持未知，开关模型含假设。未核准工业保护、生产工艺、实物性能或安全资格。

## 0.23 · 多层通道与固定端点布线

[六组离线审查](output/v0.23.0/index.html) · [算法和物理模型](docs/architecture-023.md) · [CLI、DSL、MCP](docs/protocol-023.md) · [工程与限制](docs/validation-023.md) · [性能和消融](docs/performance-023.md)

70 组历史输入保持原板框、端点和规则。高预算组全通从 9/35 提升至 28/35，累计 5923/6220。20×20 阵列在 10 层和 12 层均达到 400/400。四层大阵列仍有退步。固定连接器核心板、双 BGA、两类差分接口、混合信号板及冻结后新增的测温板均完成全网布线和独立制造文件回读。

解压便携包，在根目录运行 `./dist/aieda.exe hdi examples/route23/B.json` 查看紧凑摘要。运行 `./dist/aieda.exe hdi examples/route23/D.json --out review-D` 生成双轨接口板的制造文件，输出目录须尚不存在。MCP 的 inspect 支持增量事务和按网查询。历史 v0.22 路径可显式选择 `"solver":"v22"`。

几何通过不代表协议认证或制造放行。32 通道温度跨网格差异仍超过 0.5 K，历史 Touchstone 差异保留。未采购、未打样、未送厂。

## 0.22 · 球阵列逃线与 HDI

[离线工程审查](output/v0.22.0/index.html) · [架构和算法](docs/architecture-022.md) · [JSON、CLI、MCP](docs/protocol-022.md) · [工程与验收](docs/validation-022.md) · [性能与限制](docs/performance-022.md)

新增分层 Padstack、普通多层板与一级增层工艺、盘中激光孔、狗骨扇出、局部拆线修复和多候选搜索。四块物理引脚验证板共 155 个网络完成布线，分别通过基础 ERC、几何 DRC 与独立 CAM 回读。验证只覆盖已实现的制造数据子集。板厂资格与实物均未验证。

解压后在包根目录运行 `./dist/aieda.exe hdi examples/hdi/B.json` 查看摘要。运行 `./dist/aieda.exe hdi output/v0.22.0/B/solve.json --out review-B` 重建选中的细间距板。目标目录须尚不存在。器件扩展位于 `library/hdi`。原有板源与组件接口继续可用。

20×20 压测仍有未通网，旧 32 通道热模型跨网格差异仍超过 0.5 K。当前差分约束只检查几何长度差，未实现全程同步双轨或协议认证。

## 0.21 · 从器件资料到工程验证

[打开离线审查页](output/v0.21.0/index.html) · [Component IR 与架构](docs/architecture-021.md) · [查询和导入](docs/protocol-021.md) · [工程 A 至 E](docs/boards-021.md) · [验证与缺口](docs/validation-021.md) · [实测性能](docs/performance-021.md)

便携包内含 1068 个去重料号、16 家厂商与 42 条典型曲线。独立器件包供更新数据使用。Rust 只读索引，在没有文档解析环境的机器上也能查资料、按工况筛选和运行设计。封装、布局、功率、制造与实测各自标记资格。

在便携包根目录用 PowerShell 7 运行。先验证索引，再读取数据和设计目标。

```powershell
'{"op":"audit"}' | .\dist\aieda.exe component -
'{"op":"search","mpn":"LMR54410DBVR","limit":1}' | .\dist\aieda.exe component -
'{"op":"qualify","mpn":"LMR54410DBVR","field":"synthesis"}' | .\dist\aieda.exe component -
'{"op":"curve","mpn":"TLV75533PDBVR","id":"TLV755P-5-13-3","x":"250 mA"}' | .\dist\aieda.exe component -
Get-Content -Raw examples/component21/buck.json | .\dist\aieda.exe field - |
    ConvertFrom-Json | Select-Object selected,topology,metrics,unknown
```

冻结 Rust 后，新导入的 9 个型号均进入原始 3 块验证板，另保留 4.05 V 输入对照。资料解析使用按文档标定的规则和独立复核。5 V LDO 未达到效率目标，C7 的两种替代均待审，32 通道板焊盘均温仍有跨网格差异。所有输出均为工程候选，未经打样或测量。

## 0.20 · 从功率需求到电热审查

打开[离线工程审查页](output/v0.20.0/index.html)，切换四层降压板、线性稳压板或五种 32 通道六层板。查看分层温度、功率流、铜与孔壁损耗、瞬态负载及候选取舍。页面无需联网，无嵌入式软件或仪器操作。

在便携包根目录运行 PowerShell 7。第一条查询根据输入范围、目标、工艺与允许物料生成板源和功率树。第二条在入选方案的实际几何上重新计算。

```powershell
Get-Content -Raw examples/power20/industrial.json | .\dist\aieda.exe field - |
    ConvertFrom-Json | Select-Object selected,topology,metrics,stress,unknown
$board = "output/v0.20.0/supplies/p06"
Get-Content -Raw "$board/request.json" | .\dist\aieda.exe physics "$board/source.board" - |
    ConvertFrom-Json | Select-Object status,critical,metrics,numeric,junction_c
```

24 V、1 A 工况下，功率线宽和铜厚从 400 / 35 µm 调至 500 / 70 µm，最大支路压降从 18.25 降至 9.40 mV。热格 1 mm 的预测温升从 16.61 降至 13.28 K，0.2 mm 时从 21.35 降至 17.06 K。**候选排序一致，绝对板温未收敛。** 结温、商业芯片稳定性、保护和实物性能未知。工程保留所有拒绝、制造阻断与数值未通过项。

[功率与电热架构](docs/architecture-020.md) · [CLI 与 MCP](docs/protocol-020.md) · [四组工程与资料](docs/boards-020.md) · [独立验证与网格误差](docs/validation-020.md) · [性能](docs/performance-020.md) · [测量计划](examples/power20/validation.json)

## 0.19 · 从 PCB 铜层到 SI、PI 与回流分析

在解压根目录打开[离线物理审查页](output/v0.19.0/index.html)，按网络和位置查看六层 32 通道主板的 305 项原始中断、五组修改、端口收敛、F405 时域曲线及测量缺口。使用 PowerShell 7 可直接在板源上计算。

```powershell
./dist/aieda.exe physics examples/f405.board '{"op":"path","from":"U1.PA5","to":"J4.3","series":["R2"],"plating_um":20}'
./dist/aieda.exe physics examples/f405.board '{"op":"path","from":"U1.PA11","to":"J1.3","pair":{"from":"U1.PA12","to":"J1.4"},"plating_um":20}'
./dist/aieda.exe physics output/v0.19.0/cluster/E/system.board '{"op":"emc","ground":"GND","budget_ohm":1,"hz":[1e6,1e7,1e8],"pitch_um":100}'
```

- [求解架构与模型等级](docs/architecture-019.md)和[CLI、MCP 请求](docs/protocol-019.md)覆盖分段互连、二维多导体截面、受限 Touchstone 与 IBIS、频域多端口供电、去耦筛选、三角元直流计算与分支复验。
- [主板、F405、4/8 路采集器与 15 个试件](docs/boards-019.md)记录修改与代价。主板 E 将中断从 305 项降至 141 项，最差供电压降增加约 9.55 µV，仍有装配和制造未知项。
- [独立验证、失败清单、性能及复现](docs/validation-019.md)保留冻结结果 248/260、S2P 端口顺序复核 36/36 和截面网格对照 2/3。所有结果为软件计算或工程筛查，尚无实测、板厂确认或 EMC 认证。

## 0.18 · PCB 自动布局、增量布线与物理优化

从[六层板离线审查页](output/v0.18.0/index.html)查看 305 处中断、三档电源网格和局部编辑。下载便携包后直接打开该文件，或在解压根目录运行 PowerShell 7。

```powershell
./dist/aieda.exe profile examples/pcb18/auto1000.board
./dist/aieda.exe pcb output/v0.17.0/4ch/system.board '{}'
./dist/aieda.exe pcb output/v0.17.0/4ch/system.board '{"op":"optimize","seed":"X0_U","steps":4,"lock":["U1"],"objectives":["vias","interruptions","length_um"]}'
```

- 使用 `placement=escape` 预留出线空间，同一八通道 0 号输入的六网拥塞得以解除。新方案增加过孔与模拟路径差异。原失败和成功方案都保留。千件合成板有 700 个器件由引擎在分区内自动放置，其余连接器和测试点固定。
- 局部编辑会保留无关走线，重新检查整板。四个历史移动都能使用合法性预览。默认规范模式继续检查确定性。CLI 预览与 MCP 分支支持指定网重布、比较候选、检查约束、复算物理工况及显式提交与撤销。
- 三档六层板直流模型均通过代数检查，离散误差仍需评估。192 处原未决位置已找到邻近电源铜路径，交流参考仍待验证。六层样板厚度触发制造阻断。所有工程均未进行本版实物验证。
- 产品范围聚焦硬件。采集器导出 `interfaces.json`，保留旧 `firmware.json` 契约。只提供引脚、外设、DMA、采样与接口条件，供外部 Agent 消费。无嵌入式代码生成器、编译器或 CPU 仿真器。

[架构与算法](docs/architecture-018.md) · [CLI 和 MCP](docs/protocol-018.md) · [五组工程](docs/boards-018.md) · [性能和误差](docs/performance-018.md) · [复现验证](docs/verification-018.md) · [已知限制](docs/limits-018.md)

## 0.17 · 模块、产品族与增量构建

从 [RC 模块数组](examples/family/filterbank.json)开始，或用[同一产品声明](examples/family/products.json)派生八个采集器型号。接口控制板可以组合电源、MCU、串口、调试、SPI 和 I²C，无需为该产品修改求解器。模块从 [31 个本地定义](library/modules)按需读取。旧版端口覆盖问题已修复，四个历史项目恢复全部 969 个连接端点，另保留 128 个 NC。

```powershell
./dist/aieda.exe family examples/family/filterbank.json
./dist/aieda.exe family examples/family/products.json
./dist/aieda.exe family examples/family/gateway.json
./dist/aieda.exe manufacturing_verify output/v0.17.0/cluster/cam
```

打开[离线产品与依赖审查页](output/v0.17.0/index.html)，查看 16 个工程、五种共板配置和一块含 532 个装配件的四节点六层板。双击解压后的 index.html 即可使用筛选。32 路方案在原采样率下采用四条外接通信链路，整板铜层与孔连接已由软件回读。仍有未决回流和装配条件，工业资格及电容替换均未放行。

[架构与迁移](docs/architecture-017.md) · [模块语言和 MCP](docs/protocol-017.md) · [工程及 ECO](docs/boards-017.md) · [验证与重跑](docs/verification-017.md) · [性能对照](docs/performance-017.md) · [已知限制](docs/limits-017.md)

## 从产品要求到四层采集控制器

v0.16 能从 [声明式需求](examples/system/controller.json) 生成独立模拟通道、偏置、供电、MCU、SWD、RS485、测试点和机械安装结构。输入中没有内部网表、布局和走线路径。使用便携包时在解压目录运行以下命令，首次导出使用新目录。

```powershell
$eda = 'dist/aieda.exe'
& $eda system budget examples/system/controller.json
$p = Get-Content -Raw examples/system/controller.json | ConvertFrom-Json
@{op='export'; product=$p; out='build/scanner'} | ConvertTo-Json -Depth 30 -Compress | & $eda system -
@{op='verify'; product=$p; dir='build/scanner'} | ConvertTo-Json -Depth 30 -Compress | & $eda system -
```

[打开离线审查页](output/v0.16.0/index.html)可查看框图、原理图、PCB、三维装配、成本和测试证据。四路 A 使用 81 个采购件、16 个测试点，45 个网络全部布通。双路、八路和独立三路工程使用相同编译器。24 V 工业扩展因器件和保护资料不足被阻断。所有工程均待审查，未连接实物或放行生产。

[系统架构](docs/architecture-016.md) · [ADC 与电源通信](docs/models-016.md) · [CLI 与 MCP](docs/protocol-016.md) · [工程报告](docs/boards-016.md) · [独立验证](docs/verification-016.md) · [性能](docs/performance-016.md) · [适用边界](docs/limits-016.md)

## 从 PCB 到离线实验

v0.15 可从归档工程生成测试计划，检查七探针夹具，将波形与同条件预测比较，排序故障假设，选择下一步测量，并用独立保留集复核样板级模型。所有示例使用软件预测或合成数据。当前版本禁用真实设备连接，未完成实物验收。

在便携包根目录用 PowerShell 7 运行以下示例。构建源码时改用 `target\release\aieda.exe`。创建记录需要新目录。

~~~powershell
$eda = ".\dist\aieda.exe"
& $eda experiment plan examples/experiment/plan.json
& $eda experiment replay '{"record":"output/v0.15.0/capture"}'
& $eda experiment simulate examples/experiment/simulate.json
& $eda experiment import examples/experiment/import.json
& $eda experiment report examples/experiment/report.json
& $eda experiment diagnose examples/experiment/diagnose.json
& $eda experiment validate examples/experiment/validate.json
~~~

预期得到偏置偏差和基准漂移假设。新报告位于 `build/lab/report/review.html`。最后一行复验独立的频扫校准样本。可打开随包提供的[夹具三维审查](output/v0.15.0/fixture/index.html)、[接线表](output/v0.15.0/wiring.csv)及[七通道偏差报告](output/v0.15.0/deviation/review.html)。

[实验室接口和采集模板](docs/protocol-015.md) · [数据与证据架构](docs/architecture-015.md) · [数值方法](docs/models-015.md) · [工程案例](docs/boards-015.md) · [验证与错误注入](docs/verification-015.md) · [性能](docs/performance-015.md) · [适用限制](docs/limits-015.md)

## 从 PCB 生成装配体并复验干涉

在解压根目录用 PowerShell 7 运行。源码构建后将 `dist` 改为 `target\release`。导出的目录必须是新目录。

~~~powershell
$eda = ".\dist\aieda.exe"
& $eda assembly examples/assembly/check.json
& $eda assembly '{"op":"motion","design":"examples/assembly/edge.json","id":"insert/J1"}'
& $eda assembly examples/assembly/export.json
& $eda assembly examples/assembly/repair.json
~~~

首个命令检查工业调理板、外壳、紧固件与夹具，返回 157 个实例、21 条运动、0 项确定违规和 2 项尺寸未知。后两个未知项是 J1 和 J2 的极限尺寸，整板维持 `unknown`。打开 [edge-100 三维审查](output/v0.14.0/edge/index.html) 或生成目录的 `index.html`，可离线剖切并按网络定位。还附有 [sense](output/v0.14.0/sense/index.html)、[adc-4](output/v0.14.0/adc/index.html) 和 [STM32F103](output/v0.14.0/mcu/index.html)。

[隔离修复](examples/assembly/repair.json)冻结连接器，在三个加强筋位置中选择合格候选。[机电搜索](examples/assembly/poses.json)通过原有工程任务重新布局布线和制造复验，保留不合格候选。未定或失败的候选不会写回原工程。本次没有打样或实物装配。

[三维使用与 MCP](docs/protocol-014.md) · [研发与工程证据](docs/boards-014.md) · [独立验证](docs/verification-014.md) · [性能](docs/performance-014.md) · [能力边界](docs/limits-014.md) · [新增依赖许可](docs/notices-014.md)

## 审查两版设计，验证一次变更

v0.13 增加工程对象身份、语义差异、分层铜图形比较、影响分析、证据复验、ECO、三方合并和本地协同队列。同一对输入可从精简摘要逐级查到对象、原始声明和检查证据。已有工程保持只读，新的合并与重算写入独立候选。

在便携包根目录用 PowerShell 7 执行。源码构建后将 `dist` 改为 `target\release`。需要写入的示例要求输出目录尚不存在。

~~~powershell
$exe = '.\dist\aieda.exe'
& $exe review examples/review/summary.json
& $exe review examples/review/report.json
& $exe review examples/review/channels.json
& $exe review examples/review/edge-eco.json
& $exe review examples/review/edge-conflict.json
& $exe review examples/review/edge-resolve.json
& $exe review examples/review/edge-merge.json
~~~

打开 `build/review/industrial/index.html`，或直接查看[随包报告](output/v0.13.0/reports/edge-25-edge-100/index.html)。两版调理板的器件位置与 183.543 mm 走线相同，底层 GND 铜图形对称差仍有约 16.492 mm²。冲突示例预期返回 `accepted:false`。联合求解示例保留更严格的工艺下限，再检查实际生成的板。

112 个定向审查场景均达到各自断言，3 个场景保留身份歧义。48 组三方合并中 8 个预期可合并案例全部通过，34 个应阻断案例均被拦截，6 个探索案例中 4 个通过。另有 2 组联合用电试验。`verified_candidate` 只表示声明范围内的软件候选。尚无用户审批、板厂放行与实测结论。

[身份、差异、ECO 与合并](docs/architecture-013.md) · [调用和协同示例](docs/protocol-013.md) · [真实工程](docs/boards-013.md) · [验证与复现](docs/verification-013.md) · [性能](docs/performance-013.md) · [限制](docs/limits-013.md)

## 从需求生成并复验设计

v0.12 的设计任务会根据实际失败选择下一步。引擎可以在去耦放置失败后重新分组布局，在探针缺失时新增测试铜并重新布线，或在器件缺货时重新选型并核对原来的压力条件。每一步保存父状态、动作、原始测量和验证证据。遇到未知项时可按状态 ID 查询，失败不会覆盖原工程。

在解压目录用 PowerShell 7 运行以下示例，输出目录应当尚不存在。

```powershell
.\dist\aieda.exe design_job build/adc examples/jobs/adc-1.json
.\dist\aieda.exe design_job build/adc '{"op":"diagnose"}'
.\dist\aieda.exe design_job build/adc '{"op":"verify"}'
.\dist\aieda.exe design_job build/adc '{"op":"export","out":"build/adc-review"}'
.\dist\aieda.exe manufacturing_verify build/adc-review
```

v0.13 可只读检查 v0.12 四通道历史任务，再由当前版本重新生成并冷复验。

```powershell
$exe = '.\dist\aieda.exe'
$base = 'output/v0.12.0/jobs/adc-4'
$rev = (& $exe review (@{op='snapshot';base=$base} | ConvertTo-Json -Compress) | ConvertFrom-Json).revision
& $exe review (@{op='revalidate';base=$base;revision=$rev;out='build/review/adc-4'} | ConvertTo-Json -Compress)
```

v0.12 的 18 个工程任务中有 15 个取得模型范围内合格的候选。62 个故障场景中，有独立可行样本的 26 项修复了 25 项，27 个不应接受的样本误接受 0 项。缺货运放、稳压器交期和精密电阻替代仍未解决。仅进行软件验证，制造输出仍需工程与工厂审查。

[任务规范与示例](docs/protocol-012.md) · [工程验收](docs/boards-012.md) · [故障与重放](docs/verification-012.md) · [性能](docs/performance-012.md) · [已知限制](docs/limits-012.md)

## 从板源生成可审查的制造候选

v0.11 增加独立工艺库、异形板与孔槽、背面放置、制造与装配检查、探针规划、工艺层修复、旋转拼板和逐单元回读。Rust 核心和 Windows x64 便携程序保持离线。新设计可继续使用已有需求综合、元件库、电气、物理和采购接口。

在解压目录使用 PowerShell 7。输出目录必须尚未存在。

```powershell
$exe = '.\dist\aieda.exe'
& $exe manufacture examples/industrial.board '{"profile":"economy","finish":"ENIG"}'
& $exe manufacture examples/sense.board '{"op":"testpoint","detail":true}'
& $exe manufacture examples/industrial.board '{"op":"panelize","quantity":100,"panel":{"method":"route","rows":2,"cols":2,"rotation":90}}' --out build/panel
& $exe manufacturing_verify build/panel
```

[工艺与 DFM](docs/rules-011.md) · [装配、钢网与测试](docs/assembly-011.md) · [拼板、修复和成本](docs/protocol-011.md) · [独立验证](docs/verification-011.md) · [性能实测](docs/performance-011.md) · [工程结果和限制](docs/boards-011.md)

[工业调理板](output/v0.11.0/industrial/F_Assembly.svg) · [双面异形板背面](output/v0.11.0/sense/B_Assembly.svg) · [工艺修复对照](output/v0.11.0/repair-evidence.json) · [独立 CAM 比较](output/v0.11.0/cross.json)

**放行边界**　所有输出为待审候选。公开工艺配置只覆盖可核对的子集，示例费率为假设。异形板最终铣切留桥未通过。工厂审核、打样、夹具校准和实物测试尚未执行。旧版矩形板 export 与 verify 路径继续保留。

## 从需求到可供料的 PCB 候选

v0.10.0 将采购条件接入综合。相同的板可以按批量、企业库存、交期和预算重新计价。换料会生成隔离候选，重做适用电气、布局布线和制造检查。程序只生成计划，不连接支付、订单或仓库写入接口。

便携包解压后在根目录运行以下 PowerShell 7 命令。第一条检查公开历史快照的库存证据，第二条重放包括成本、独立基准和新反馈电容的 B2 设计。批量导入和生产成本工具另需 Python 3.11+。

```powershell
$exe = '.\dist\aieda.exe'
& $exe supply '{"op":"stock_check","snapshot":"market","mpn":"TLV9002IDR","as_of":1797168660}'
& $exe designcheck output/v0.10.0/optimization/3
```

**工程结论**　B2 原需求负载为 100 kΩ。独立基准候选在 2,097,152 个模型组合中未越界。100 块物料历史估价 301.29 美元，原方案 332.99 美元。万板批次仍缺接插件。供应数据来自不同时间和地区，未计完整税费与物流，须重新询价。未打样或实测。

[工程证据](docs/boards-010.md) · [B2 模型](docs/reference-010.md) · [原理图](output/v0.10.0/optimization/3/b69ce85f239b363ff4a6/schematic.svg) · [PCB](output/v0.10.0/optimization/3/b69ce85f239b363ff4a6/board.svg) · [数据覆盖](docs/coverage-010.md) · [Supply 与 BOM IR](docs/ir-010.md) · [成本公式](docs/cost-010.md) · [测试](docs/accuracy-010.md) · [性能](docs/performance-010.md) · [限制](docs/limits-010.md)

## v0.9 历史基准与器件资料

v0.9.0 增加 47 个有来源的完整料号，覆盖 7 类。41 个新增料号可运行限定范围的电气夹具，13 个新增阻容可参与综合、布局和制造候选导出。查询已有模型和生成 PCB 直接运行 Rust 程序。重建资料库时才使用独立的 Python 工具及可选 PDF 解析组件。

在便携包根目录使用 PowerShell 7。源码构建请将 `dist` 换成 `target\release`。

```powershell
$exe = '.\dist\aieda.exe'
& $exe component '{"op":"explain_parameter","mpn":"TLV9002IDR","field":"vos_max"}'
& $exe component '{"op":"catalog_search","category":"resistor","capability":"synthesis"}'
& $exe component '{"op":"validate_component","mpn":"C0805C103F5GACTU"}'
$q = '{"catalog":"qualified","corners":true,"budget":{"parameters":5000000,"candidates":1,"beam":6}}'
& $exe design examples/intent/sensor.intent $q
& $exe designcheck output/v0.9.0/sensor_gain
```

使用原有两份需求和全部 32 个容差角点，B1 的越界从 20 降至 0，B2 从 24 降至 0。两板均重新完成制造文件回读。**另加 ±1% 供电的联合测试中，B2 仍有 36,480/65,536 个偏置越界。** 不应直接据此投板。未打样、未做实物测量。

[B1 设计文件](output/v0.9.0/sensor/bca1232688cb5f9a444c/) · [B2 设计文件](output/v0.9.0/sensor_gain/3863d5e6ca9ceba0212e/) · [工程改进](docs/boards-090.md) · [数据来源与泛化核验](docs/accuracy-090.md) · [性能](docs/performance-090.md) · [已知限制](docs/limits-090.md)

## v0.8 需求综合基线

[综合架构](docs/architecture-080.md) · [需求与功能图](docs/intent-080.md) · [设计协议](docs/protocol-080.md) · [验收报告](docs/boards-080.md) · [性能](docs/performance-080.md) · [限制](docs/limits-080.md)

## 从要求生成电路

在便携包根目录使用 PowerShell。源码构建后将 `dist` 替换为 `target\release`。导出请选择新目录。

```powershell
$exe = '.\dist\aieda.exe'
& $exe design examples/intent/filter18.intent
& $exe design examples/intent/filter40.intent
& $exe generate examples/intent/filter40.intent --out build/my-filter
& $exe designcheck build/my-filter
& $exe design examples/intent/sensor.intent '{"op":"explain","target":"R3"}'
& $exe designcheck output/v0.8.0/stm32
```

只将 5 kHz 最低衰减从 18 dB 收紧到 40 dB，综合结果从单级 RC 变为双级，实际模型衰减从 23.59 dB 变为 46.05 dB。两组 100 Hz 衰减均低于 1 dB。[两级原理图](output/v0.8.0/filter40/2f34c197d884c9aa8c82/schematic.svg) · [板源](output/v0.8.0/filter40/2f34c197d884c9aa8c82/source.board) · [物料表](output/v0.8.0/filter40/2f34c197d884c9aa8c82/bom.csv) · [布局布线](output/v0.8.0/filter40/2f34c197d884c9aa8c82/board.svg)

[拓扑格式与搜索](docs/topologies-080.md) · [选型与求解](docs/selection-080.md) · [MCU 分配](docs/mux-080.md) · [需求样本](examples/intent/) · [工程证据](output/v0.8.0/)

v0.8 基线只在已声明模型内评价。其两组调理板均有超出要求的容差角点，MCU 内部与固件仍为 unknown。独立 CAM 和数值检查不能替代实物验证。投板前请先阅读[已知限制](docs/limits-080.md)。

[原有物理架构](docs/architecture-070.md) · [物理 IR 与材料](docs/ir-070.md) · [模型与边界](docs/physics-070.md) · [物理接口](docs/protocol-070.md)

## 从物理约束到制造文件

[低压配电板](examples/distribution.board) 有六路 33 Ω 负载和两个供电域端子组。以 1.65 V 输入、六路各 50 mA、环境 25 °C、双面对流系数 10 W/(m²·K) 为固定工况，电热迭代计算得到最差回路压降 0.758 mV。12 个方案中有 5 个满足压降和温升目标。按压降优先，选择四层铜厚均由 35 µm 改至 70 µm 的隔离候选，预测压降 0.498 mV、温升 22.69 K。铜用量增加，工艺待板厂复核。[全部候选](output/v0.7.0/optimization.json) · [复算结果](output/v0.7.0/fixture.json) · [候选源文件](output/v0.7.0/distribution-best/source.board) · [制造清单](output/v0.7.0/distribution-best/manifest.json)

![原始配电板顶层板温](output/v0.7.0/views/temperature.svg)

[电位](output/v0.7.0/views/potential.svg) · [电流密度](output/v0.7.0/views/density.svg) · [供电压降](output/v0.7.0/views/drop.svg) · [阻抗](output/v0.7.0/views/impedance.svg) · [回流](output/v0.7.0/views/returns.svg) · [PDN](output/v0.7.0/views/pdn.svg) · [差分波形](output/v0.7.0/views/signal.svg)

```powershell
$exe = '.\dist\aieda.exe'
& $exe field '{"op":"impedance","width_um":400,"height_um":200,"copper_um":40,"er":4.2}'
& $exe physics examples/f405.board '{"op":"return_path"}'
$case = Get-Content -Raw output/v0.7.0/fixture.json | ConvertFrom-Json
$q = $case.conditions.thermal | ConvertTo-Json -Depth 20 -Compress
& $exe physics examples/distribution.board $q
& $exe physics output/v0.7.0/distribution-best/source.board $q
& $exe verify output/v0.7.0/distribution-best
```

六层 F405 在原始八策略下由 4/8 提升到 8/8，全部为互异设计并经独立 CAM 回读。原板 193 段参考中断仍完整保留。F103 双层、四层均为 7/8。[五组工程](docs/boards-070.md) · [独立数值对照与网格收敛](docs/accuracy-070.md) · [性能与复测](docs/performance-070.md) · [已知限制](docs/limits-070.md)

软件测试、独立计算和工程审查各有边界。所有样板均未打样、实测或完成 Level 4 定标。稳压器环路、USB 合规、热可靠性及具体制程仍需独立确认。未收敛的瞬态结果保留在证据目录。

[旧版电气 IR](docs/ir-060.md) · [电气协议](docs/protocol-060.md) · [板级 DSL](docs/protocol-050.md) · [仿真方法](docs/solver-060.md) · [调理板](examples/conditioner.board) · [频响](output/v0.7.0/conditioning-ac/wave.svg) · [瞬态](output/v0.7.0/conditioning-tran/wave.svg)

## 第一次运行

从 [GitHub Releases](https://github.com/NoOneAhead/AI-EDA/releases) 下载 Windows x64 便携包，解压后在包的根目录打开 PowerShell。如果使用 Git 克隆源码，请先按文末说明构建，再将下列命令的 `dist` 换成 `target\release`。

```powershell
.\dist\aieda.exe --version
.\dist\aieda.exe catalog list
.\dist\aieda.exe catalog STM32F103C8T6 pin.PA6
.\dist\aieda.exe sim .\examples\divider.circuit
.\dist\aieda.exe sim .\examples\rc.circuit
.\dist\aieda.exe sim .\examples\conditioner.board '{"op":"dc","select":["v:ADC","v:REF"]}'
$q = Get-Content -Raw .\output\v0.7.0\conditioning-ac\request.json
.\dist\aieda.exe simout .\examples\conditioner.board $q fresh-ac
.\dist\aieda.exe simcheck fresh-ac
.\dist\aieda.exe verify .\output\v0.7.0\stm32
.\dist\aieda.exe stack .\examples\stm32-4.board
.\dist\aieda.exe quality .\examples\f405.board
.\dist\aieda.exe space .\examples\coupon8.board '{"op":"net","net":"V"}'
.\dist\aieda.exe erc .\examples\mcu.board
.\dist\aieda.exe inspect .\examples\mcu.board M_U.PA1
.\dist\aieda.exe explore .\examples\mcu.board
.\dist\aieda.exe export .\examples\mcu.board --out .\build\run1 --views
.\dist\aieda.exe verify .\build\run1
```

上面的 ATtiny412 示例默认采用 4 号方案。请保留包内的 `library` 目录和原有相对路径。查看 `build\run1\erc.json` 核对引脚、上拉和去耦路径，打开 `board.svg`、`schematic.svg` 查看布线与带引脚名的原理图。重复导出需选用新目录，已存在时返回 `E_EXISTS`。

| 输入 | 验证重点 |
|---|---|
| [stm32.board](examples/stm32.board) | 基于 17 种料号的 MCU 最小系统，含 5 V 转 3.3 V、9 条去耦路径、晶振、复位、启动、SWD、UART、SPI、I²C、灯、按键和扩展 |
| [mcu.board](examples/mcu.board) | ATtiny412-SSN、串口、I²C 和 UPDI，参见[引脚及原厂资料核对记录](docs/attiny412.md) |
| [analog.board](examples/analog.board) | 自定义 8 脚双列封装、区域放置、非网格焊盘和底层 GND 覆铜 |
| [quad.board](examples/quad.board) | QFP32、72 个焊盘和 26 个网络，保留已选方案 4，方案 0 可复现 A4 阻塞 |
| [filter.board](examples/filter.board) | 两路 RC、显式空脚、邻近放置、多端地网 |
| [filter4.board](examples/filter4.board) | 四路 RC、移动 R1 时复用其他走线 |
| [crossing.board](examples/crossing.board) | 顶层交叉的两组端点，换层用两个过孔。将 `vias=on` 改为 `vias=off` 可复现求解失败 |

`spec` 打印完整的两路示例，`spec analog` 输出合成八脚示例，`spec mcu` 输出带器件语义的控制板。`erc`、`eval`、`inspect` 和 `export` 都可用 `-` 从标准输入读取。求值和检查失败时退出码非零，标准输出含 `status` 和 `error`。CLI 进程间不共享状态，`edit` 会先建立基版再做一次局部修改。反复改板优先用 MCP 常驻会话。

## 电气分析与提交

`sim FILE [JSON]` 对板默认做分层检查，对电路默认执行文件内的分析。可在一次请求中提供 `set`、`checks` 和 `select`。通过 `simout FILE JSON 新目录` 保存可重放结果、SVG 和 CSV。电气请求请直接检查 `status`，`unknown`、`unsupported`、`unconverged` 都不能计作通过。制造回读只验证指定范围的几何和文件。

常驻 `inspect topic=electrical` 保留电气状态，支持参数反解、回填、冷求解对照、比较、条件提交和撤销。`eval` 可附加 `electrical` 检查，失败不会替换已提交的板。参见 [示例请求与状态约定](docs/protocol-060.md)。

## 电路模块与电气检查

`device("ATtiny412-SSN")` 按料号从[独立器件库](library/)载入模型，其信号脚可以使用名称或物理脚号。`part` 仍用于普通封装，不会根据任意料值字符串猜测芯片功能。固定的 VDD、GND 和本模型保留的 PA0 编程口不能覆盖。通用 GPIO 用 `pin` 声明设计所需的端口模式，固件需与声明一致。

下面的模块在实例化时把各端子合入板级网络。完整工程见 [mcu.board](examples/mcu.board)。

```text
module Pull(V, SIG)
R = part("R0805", "4.7k") | auto(5mm, 4.6mm, 25mm, 9mm)
net V = [R.1]
net SIG = [R.2]
end

use D = Pull(VCC, SDA)
use K = Pull(VCC, SCL)
```

每次 `use` 会生成带实例前缀的元件和内部网络，例如 `D_R`、`K_R`。形参是网络名，按位置绑定，每个端口必须有对应的 `net`。端口合并后，每个网络至少两个引脚。模块可以包含器件、`net`、`pin`、`nc`、`require distance`，当前支持单层模块，至多 32 个端口和 96 次实例化。封装、板框、工艺规则和覆铜在顶层定义。

| 声明或结果 | 含义 |
|---|---|
| `pin J1.1 = source(3.3V)`、`pin J1.4 = ground` | 外部正电源和地参考。供电值保留至毫伏 |
| `power_in`、`ground_in` | 要求相应网络有供电或地参考 |
| `input`、`output` | 输入需要驱动或电阻偏置。推挽输出不得与另一输出、开漏或电源轨直连 |
| `open_drain` | 允许多个开漏脚共享网络，要求通过正阻值 R0805 上拉到已声明电源 |
| `io`、`passive` | 双向或无源端子，不视为确定的驱动源 |
| `pass`、`partial`、`unmodeled`、`fail` | 分别表示已实现规则通过、仍有角色警告、未声明电气模型、存在阻断错误 |

`erc FILE` 在放置与布线前检查网络，返回 `issues`、引脚、电源、上拉和推导的去耦要求。`fail` 返回非零退出码。结构或语法错误另以 `status=error` 返回。`eval`、`explore` 和 `export` 不会放行有阻断错误的候选。`partial` 和 `unmodeled` 仍可做几何实验，不能据此判断电路功能。旧版工程继续可用。

- `E_ERC_POWER`、`E_ERC_UNPOWERED`、`E_ERC_VOLTAGE` 提示电源冲突、缺失和标称电压越界。
- `E_ERC_DRIVER`、`E_ERC_FLOAT`、`E_ERC_NC` 提示驱动冲突、输入悬空或必需端子被留空。
- `E_ERC_PULLUP`、`E_ERC_LEVEL`、`E_ERC_BYPASS` 提示缺少有效上拉、上拉电压不匹配或缺少独立去耦电容。
- 建模 MCU 的 100 nF 去耦电容由连接关系识别。显式写出电容和连接，用 `auto()` 让求解器放置。器件模型使用项目策略限制中心距离和顶层直接路径，见[测量方法与限制](docs/attiny412.md)。缺件时引擎报告错误，不会默默添加器件。
- 规则范围限于声明的角色和本地网络拓扑。电阻值支持正数和 `R`、`k`、`K`、`M` 后缀，暂不解释 `4k7`。去耦电容按模型标称值匹配，`100nF` 还支持 `0.1uF` 或 `100000pF`。可用 `bypass C1.1 = U1.VDD_1` 指定专用电容。器件型号、时序、负载及外围电路仍需工程复核。

## 比较候选并重现布局

```powershell
.\dist\aieda.exe explore .\examples\quad.board
.\dist\aieda.exe inspect .\examples\quad.board U1 --variant 4
.\dist\aieda.exe export .\examples\quad.board --variant 4 --out .\build\quad4 --views
.\dist\aieda.exe verify .\build\quad4
```

`explore FILE [COUNT [VIA_COST_UM]]` 从编号 0 开始，默认比较 8 个策略。排序分数为走线长度、过孔数乘以过孔代价以及软约束罚分之和，越低越优。代价默认 4000 µm，可设为 0 至 1000000 的整数。线长按每段中心线四舍五入至微米，不计覆铜和垂直孔长。这个分数用于比较候选，不代表电气性能。

| 八脚示例的命令 | 选中编号 | 走线长度 | 过孔 |
|---|---:|---:|---:|
| `explore examples/analog.board` | 0 | 103.159 mm | 1 |
| `explore examples/analog.board 8 0` | 4 | 102.971 mm | 2 |

- classic 模式的编号 0 至 3 依次采用第一个具有多个可行朝向的自动布局器件的第 1 至第 4 优朝向，不足 4 种时循环。编号 4 至 7 复用相应布局并反转初始布线顺序。优化模式改用区域和未来连接引导的不同位置起点。并行工作线程最多 4 个，排序和编号与线程完成顺序无关。
- `best` 指向排名第一的编号。`candidates` 折叠物理结果相同的方案，`equivalent` 列出别名。`route_solves` 是实际布线任务数，单个任务可能重试。`failures` 按编号记录受阻原因。搜索本身成功但没有可行解时，`status=no_candidate` 且 `best=null`，此时不要导出。 另有 `pareto` 列出多目标互不支配的候选编号。
- `eval`、`inspect` 和 `export` 都接受 `--variant N`，导出源码含所选的 `variant = N`。在相同版本、相同输入下重算。命令行的 `explore` 不会修改源文件。

## AI 如何连续改板

有 Python 3 的环境可直接运行 `python .\examples\edit_session.py`。该脚本用标准库模拟客户端，依次预检 R1 的移动、创建并比较分支、切换分支、回读四路板、比较另一块八脚板的候选、选用缓存结果、预检 MCU 供电错误并恢复初始设计。演示结束自动清理临时输出。

以 `aieda.exe mcp` 启动 stdio 服务，每行一条 JSON-RPC 消息。进程内保留一份设计，退出时释放。下方是支持 `mcpServers` 的客户端配置示例，按实际解压位置调整路径。导出目录相对于服务工作目录，启动时选用可写目录。

```json
{
  "mcpServers": {
    "aieda": {
      "command": "C:/AI-EDA/dist/aieda.exe",
      "args": ["mcp"]
    }
  }
}
```

完成 MCP 初始化后，用 `tools/list` 获取工具描述。下表每行是一次 `tools/call` 的工具名和 `arguments`。将首行的占位文字替换为文件全文，或先用 `inspect` 和 `{"topic":"example"}` 取得两路示例。工具返回的 JSON 文本位于 `result.content[0].text`，失败时 `result.isError` 为真。

| 工具 | 参数 | 四路示例结果 |
|---|---|---|
| `eval` | `{"code":"<filter4.board 全文>"}` | 创建版本 1 |
| `tx` | `{"base":1,"action":"checkpoint","tag":"original"}` | 保存快照，版本不变 |
| `eval` | `{"base":1,"edits":[{"id":"R1","at_um":[14000,18000]}],"delta":true}` | 版本 2，复用 7 条网络，只改动 IN1、OUT1 的走线 |
| `inspect` | `{"target":"R1"}` | 一脚中心变为 `[13000,18000]` µm |
| `export` | `{"base":2,"dir":"filter_run1","views":true}` | 导出修改后的设计 |
| `tx` | `{"base":2,"action":"rollback","tag":"original"}` | 恢复原设计，版本升至 3 |

- 始终使用上次返回的 `rev` 作为写操作的 `base`。过期请求返回 `E_STALE`。失败的修改不改变设计或版本，完全相同的源码返回 `unchanged`。
- `patch` 用赋值左侧名称定位对象，替换等号右侧整行。每次最多 128 项。新增或删除对象、调整规则时发送完整 `code`。通过 `inspect` 的 `{"topic":"source"}` 读取当前文本，空参数取得索引。
- `tx` 支持最多 16 个命名快照或分支和单步 `undo`。详见[预检、分支、比较与恢复](docs/protocol-040.md)。导出只接受新的一级目录名，可用 ASCII 字母、数字、下划线和短横线。
- `edits` 直接更新被移动的器件，局部重连或重布受影响的网络。必要时扩大范围。结构性修改走 `patch` 或 `code` 路径，重新解析和放置。所有求解结果都复查全板。增量会话可保留历史路径，单独重算源码可能得到不同的合法路径。留存选定结果时请保存整个导出目录。

### 用 MCP 预检改动

`inspect` 的 `topic` 可选 `mcu`、`catalog`、`expanded`，分别读取控制板示例、器件模型和当前模块展开结果。用 `target` 查询 `M_U.PA1` 等单个引脚。模块内的补丁键由模板名和局部赋值左侧组成，例如 `Pull.R` 同时影响两个上拉实例。只改变单个实例的端口绑定时更新 `use D`。

| 调用 | 参数 | 效果 |
|---|---|---|
| `erc` | `{"code":"<mcu.board 全文>"}` | 只检查逻辑，无需创建会话版本 |
| `eval` | `{"code":"<mcu.board 全文>"}` | 首次求解后取得版本 1 |
| `erc` | `{"base":1,"patch":{"pin J1.1":"source(6V)"}}` | 在文本副本上得到 `E_ERC_VOLTAGE`，原设计仍为版本 1 |
| `erc` | `{}` | 读取当前设计的完整检查和从走线几何计算的路径长度 |

`erc` 预检不改变版本、快照或候选缓存。阻断错误使 MCP 返回 `isError=true`，结构化诊断仍放在 `content[0].text`。手工编辑与 MCP 选中方案都使用同一套检查。

### 在 MCP 中选用方案

`inspect` 的 `{"topic":"analog"}` 可取得新示例。在新会话中调用 `explore`，参数为 `{"code":"<analog.board 全文>","count":8,"via_cost_um":0}`。有当前设计时可以省略 `code`，传入 `base` 校验版本。搜索不会更改当前设计或 `rev`。

如果返回 `rev=0, batch=1, best=4`，调用 `eval` 并传入 `{"base":0,"batch":1,"variant":4}`。返回的 `from_explore=true` 表示直接使用已检查的布局和走线。每个会话只保留最近一批，下一次搜索、成功改板、回滚或撤销会使旧批次失效。过期批次或不可用的编号返回 `E_BATCH`。使用批次号时不能同时提交 `code` 或 `patch`。若要从当前源码重新选择策略，可传 `{"base":1,"variant":0}`。

## 设计文本

一行一条语句，`#` 引入注释。长度用 `mm`，最多三位小数，内核以整数微米计算。坐标原点在板框左下角，X 向右、Y 向上。示例中的 `rules` 行也是默认值。

```text
board pair = rect(20mm, 10mm) | layers(2)
rules grid=0.2mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm vias=on
J1 = part("HDR2") | at(3mm, 6mm)
R1 = part("R0805", "1k") | at(10mm, 6mm)
TP1 = part("TP") | at(17mm, 6mm)
net IN = [J1.1, R1.1]
net OUT = [R1.2, TP1.1]
nc = [J1.2]
require distance(TP1.1, R1.2) <= 6mm
```

- 名称以 ASCII 字母开始，后面可用字母、数字、下划线。每个引脚必须且只能出现一次，每个网络至少两个引脚。闲置脚显式放入 `nc`。
- `at` 固定位置，`rotate(90)` 逆时针旋转，支持 0、90、180、270 度。`near(J2.1, max=3mm)` 在半径内寻找最近的合法位置，比较本器件一脚与目标脚中心。经典模式按固定件、自动布局件、邻近件三个阶段放置，同阶段按源码顺序处理，半径最大 10 mm。`require distance` 检查中心直线距离。
- `R0805`、`C0805` 需填值，参考点在中心，未旋转时一、二脚分别偏移 −1、+1 mm，焊盘为 1.2 × 1.4 mm。`TP` 是直径 1.2 mm 的顶层测试点。`HDR2/3/4/5/6/8` 分别表示对应脚数的单排连接器，一脚在参考点，其余脚默认向下排列，间距 2 mm，焊盘直径 1.4 mm，孔径 0.8 mm。
- 支持每边 4 至 200 mm 的偶数铜层矩形板。最多 512 个器件、2048 个接线端子，信号层总计最多 1200 万个网格点。网格可用 0.1、0.125、0.2、0.25、0.5 mm。器件参考点须落在网格上。IC 的物理焊盘中心保留原始偏移，检查引脚时 `at_um` 为实际中心，`entry_um` 为焊盘内部的网格接入点。找不到接入点时返回 `E_GRID`，请减小 `grid`。
- 布线采用多层网格 A*，默认 `angles=90` 保持正交，`angles=45` 增加四个斜向移动方向。弯折、换层有额外代价，受阻时有限次调整顺序。设置 `strategy=balanced` 开启多轮冲突协商、局部拆线与试探优化。`E_ROUTE` 表示当前搜索失败。`vias=off` 禁止新增过孔，保留通孔连接器。

### 参数化封装、区域和覆铜

下面是 [analog.board](examples/analog.board) 中的关键语句，完整输入包含板框、连接器和网络。

```text
footprint Device8 = dual(8, 1.27mm, 5.4mm, 1.6mm, 0.6mm)
U1 = part("Device8", "Demo8") | auto(7mm, 4mm, 23mm, 16mm)
C1 = part("C0805", "100nF") | rotate(90) | near(U1.8, max=4mm)
pour GND = bottom
```

- 封装先声明再引用。参数依次为外圈脚数、同侧脚距、两排焊盘中心线间距、焊盘径向长度和切向宽度。使用偶数微米尺寸。双列 `dual` 支持 4 至 64 个偶数脚，四边 `quad` 支持 8 至 128 个脚且脚数为 4 的倍数，`sot` 支持 3、5 或 6 脚。零度时一脚位于左上角，沿左边向下逆时针编号。三脚右侧单脚居中，五脚右侧两脚与左侧外端对齐。
- `quad` 可用第六个参数给出中心方形焊盘的边长。该焊盘有独立脚号，必须加入网络或 `nc`。内置示例为 `SOIC8`、`SOIC14`、`SOIC16`、`SOT23`、`SOT23_5`、`SOT23_6`、`QFP32`、`QFN16`。其中 `QFN16` 的中心焊盘为 17 脚。这些旧定义按焊盘整面开钢网。新 `qfn` 生成器对裸露焊盘开四个窗口。`soic`、`tssop`、`lqfp`、`chip`、`header` 和编号规则详见[参数说明](docs/protocol-040.md)。
- `auto()` 使用全板，`auto(xmin,ymin,xmax,ymax)` 要求整个器件占位框在区域内。默认试四个朝向，添加 `rotate` 可锁定角度。引擎由粗到细搜索，按各引脚到同网已放引脚的最近距离平方和排序，同时检查间距和已知距离约束。它不保证全局最优。把某个器件从 `auto` 改为 `at` 会改变放置顺序，其他自动布局器件可能连带移动。
- 新设计可用 `layer` 声明专用平面，或在任意铜层设置带优先级、热焊盘和净距的多边形 `zone`。每次局部更新都重新判断整板铜的连通性。旧式 `pour NET = top` 或 `bottom` 仍保留单层扫描线，不能与同层 zone 叠用。参见[叠层与覆铜](docs/protocol-050.md)。

## 导出和回读

端子和铜层由同一设计导出。每个物理铜层一个 Gerber，另有双面阻焊、顶层钢网、顶层丝印、板框和 `PTH.drl`。附带层叠、质量、ERC、DRC、CAM 回读报告、源码、`routes.json`、`bom.csv`、`placement.csv` 和校验清单 `manifest.json`。BOM 排除测试点，使用外部模型时附带 MPN。坐标表包含顶面贴片件和参数化通孔排针，排除旧版 HDR 和测试点。走线段为 [x1,y1,x2,y2,layer]，单位 µm，L1 为顶层，LN 为底层，每段线宽见 widths_um。

`verify` 在本程序支持的格式子集内，从铜和孔重建连接，检查断路、短路、浮铜、间距、板边、孔环、板框、层序、区域、丝印及阻焊和钢网开口，并核对文件 SHA-256。`scope=cam_subset` 限定通过范围。摘要用于发现意外改动，不提供签名认证。参考 [Gerber 格式](https://www.ucamco.com/files/downloads/file_en/554/gerber-layer-format-specification-revision-2026-05_en.pdf)、[XNC 格式](https://www.ucamco.com/files/downloads/file_en/452/xnc-format-specification-revision-2021-11_en.pdf) 和 [MCP 工具协议](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。

## 源码构建与复测

在源码目录使用 Rust 1.88 或更新版本，Windows x64 使用 MSVC 和 Windows SDK。构建产物在 `target\release\aieda.exe`。直接依赖仅有 `serde_json` 和 `sha2`。

```powershell
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --release --locked
cargo build --release --locked
python -I -S .\experiments\bench_engine.py .\target\release\aieda.exe
python -I -S .\experiments\bench_erc.py .\target\release\aieda.exe
python -I -S .\experiments\bench_explore.py .\target\release\aieda.exe
```

`library/` 定义器件，`src/catalog.rs` 校验并按需加载，`modules.rs` 展开模块，`erc.rs` 处理引脚角色、拓扑和去耦路径。`lang.rs` 和 `model.rs` 定义输入与几何，`footprint.rs` 生成焊盘，`place.rs` 求解位置。`route.rs` 求解走线，`fill.rs` 生成覆铜，`check.rs` 提取物理连通关系。`explore.rs` 负责候选去重、并行计算和排名。`constraints.rs` 管理网络和空间约束，`engine.rs`、`edit.rs` 和 `mcp.rs` 管理语义修改、查询与版本。`fab.rs`、`readback.rs` 和 `view.rs` 负责导出、回读和可选视图。stack、zones、quality、cleanup 和 space 模块处理叠层、区域、参考投影、路径清理和空间查询。`tests/cli.rs` 从进程外测试，包含故意损坏铜、孔和其他文件的反例。

[output/v0.7.0](output/v0.7.0/) 保存十七组可复验制造导出、电气分析、成功和失败候选、独立验证及性能数据。历史物理数据见[0.7 报告](docs/performance-070.md)，新一轮实测和复跑步骤见[0.8 报告](docs/performance-080.md)。Windows x64 构建后可用 `python -I -S experiments/package_windows.py` 生成便携包并在独立目录完成解压测试。

### 历史基准

源码目录中的 `output/v0.3.0` 保存六组输出及本机基准。旧版样本在各自版本目录中。`bench_erc.py` 在同一 MCP 进程中预热 10 轮、测量 100 轮。控制板逻辑预检中位耗时为 0.233 ms，指定 4 号方案完整重算为 7.428 ms。均不含模型推理、导出与渲染。两项工作范围不同。另有 `bench_engine.py` 测量四路板 CLI、改板与查询，`bench_explore.py` 测量候选比较、选择与重算。

运行 `uv run --with gerbonara==1.6.3 python experiments/check_exports.py` 可用另一套解析器复核 v0.3.0 六组示例文件的板框角点、孔数、钢网图元数、双面孔位和铜线端点、层号、线宽。还会独立复核控制板芯片焊盘、钢网、阻焊和引脚分配。程序运行时不加载该库。

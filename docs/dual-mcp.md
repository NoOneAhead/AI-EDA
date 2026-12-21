# 从用户需求到两块采集板

本轮由对话中的模型协调两个本地 stdio MCP 服务。用户授权自选验证对象。模型选定一个台架节点，要求两路低压缓变信号、调试和数据口、预留 CAN 扩展，板框不超过 90 × 60 mm。双通道和 CAN 延续之前的研发需求。具体供电、采样指标、层数和尺寸都是本次实验选择。

## 分工与记录

- OpenHardwareAtlas 负责检索器件位置、引脚分组、原件和来源修订。模型发出 [K 中的查询](../output/composition-modules/dual-mcp/calls/K.json)，先查跨型号接线，再缩到 STM32，追到两端器件并查看引脚卡。检索条件、证据摘要和来源均已保存。
- AI-EDA 独立读取本地器件库与模块库。模型填写 `hardware_project` 的 `brief.instances`、`bind`、`params`、工艺和预算。结构化求解器自动选 MCU 的可行映射、转换器、无源件、供电实现、摆放和走线。本轮模型选择了架构和参数，**ADS7866IDBVR 的具体型号由内核在 AD7476ABRMZ 与 ADS7866IDBVR 中自动选择**。CAN 模块提供 TCAN332DR。没有照抄源板布局或导入整板。
- 这次会话没有直接挂载两项服务。模型通过通用 stdio 记录器逐次发送 JSON-RPC，经历 `initialize`、`notifications/initialized`、`tools/list` 和 `tools/call`。记录器只处理传输和计量。完整取件按回执文件名及 `next_offset` 分批请求。记录器未预置电路、器件或选型流程。两个服务之间没有彼此调用。CLI 用于启动服务、独立复核和复现先前实验，未代替本轮设计调用。
- 新程序沿用 `inspect` 的 `topic=hdi`。用 `query={"op":"module_catalog"}` 发现版本及请求形状，再用 `{"op":"module_catalog","modules":{"spi_host":"1.1.0","sar_pair":"1.0.0","can_phy":"1.0.0","header":"1.0.0"}}` 看端口、参数和约束。模块解析和版本匹配沿用层级编译器。原程序发现请求会误入 Deck 解析，见[原失败 E #3](../output/composition-modules/dual-mcp/calls/E.json)。
- [冻结记录](../output/composition-modules/dual-mcp/freeze.json)固定 Windows 程序 `77558760…1d13`、353 份库文件的汇总摘要、服务源码及快照 `d5c90ea1…bbdd`。从首次设计至回滚与冷算结束，使用同一份程序及库。环境互不绑定，后续服务升级另记。保留原始 Windows 二进制和全部请求回复在本机 `build/atlas-link/repair-dev18.exe`、`build/dual/bench`。私有仓库存档使用相对路径、数据摘要、指定查询和关键产物，不含外部原始设计文件。

## 实际选择

K #4 至 #9 的直接接线搜索共 14 个接线组，缩小到 STM32 后有 4 组。`anyshake/explorer` 的 F103C8Tx 到 ADS1262 有 7 条同修订图板一致的直连，包含写入、启动和复位。`JacobParent7/Mixed-Signal-STM32-Dev-Board` 的 F103CBT6 到 ADC141S626 有片选和回读直连，时钟经 R309 的 0 Ω。两者的 14、15、16 脚均对应 PA4、PA5、PA6。目标选择只回读的 SPI，ADC 各有独立片选。内核解析为 PA4 / PA3、PA5 时钟、PA6 回读。K #13、#15 按两个候选的型号前缀均未命中。源板只支持接线思路，缺少相同转换器的开源实装佐证。图板对照只覆盖共同端子，许可证线索不等于可复制许可。

K #10 至 #12 对照了 `JochiSt/OpenFlowMeter` 的 3.3 V 收发器和 `Vaaarad07/PCB_Designs` 的 VBUS 接法。选择 3.3 V、非隔离、外部终端的经典 CAN，目标速率 250 kbit/s。K #16 至 #20 补查 TCAN332 系列。`enkhbold470/spinner` 的 U8 有 TCAN332GDR 物料支持，另一份的值为 TCAN332。没有将 GDR 和 DR 当成相同订货号。实际互换性、线束、终端、保护、EMC 仍待验证。

采用本地 5 V 输入、3.3 V 数字电源，12 位下限，输入 0.25 至 2.75 V，源阻抗 100 Ω，80 Hz 通带，12 kHz 阻带，标称每路 24 kS/s。保留 SWD、UART 和 35 mA 外部负载。公共条件沿用 0 至 45 °C、30 K、压降比例上限 0.03、0.15/0.15 mm 线宽和间距、0.25 mm 成品孔。预算 1,800 秒、8,192 MiB、8 个逻辑 CPU、0 次人工布线。未计入公开十题或盲题。

## 从失败到可复核产物

|板框与铜厚|输入变化或结果|判定|
|---|---|---|
|86 × 56，2 × 35 µm|初次有包，独立校验拒绝 0.20 mm 孔下限及两处改写过的公共条件|`E_COMMON` 保留，改用公共合同重建|
|同板同负载|51.72 K 初筛，增宽后 29.29 K，细分网格最高 36.90 K|图板与 CAM 可复核，热筛查失败|
|同板 2 × 70 µm|初筛 42.50 K，工艺线距升至 180 µm，GND 表面修复失败|未交付，单纯加厚未解问题|
|2 × 35 µm 独立外部稳压|自由布局 43.18 K，保位候选 52.22 K|均拒绝，负载没有下调|
|2 × 35 µm 加 CAN|初筛 132.01 K，热修复仍受阻|没有制造包|
|86 × 56，4 × 35 µm|基础板与加 CAN 板各有完整回读，只有 400 µm 一档细分|热网格 `UNKNOWN`|
|84 × 54，4 × 35 µm|调小板框后在相同单网格计算预算内可取 300 / 400 µm|标称最热工况的两档筛查都在上限内|

[工程调用 E2](../output/composition-modules/dual-mcp/calls/E2.json)和[分支调用 E3](../output/composition-modules/dual-mcp/calls/E3.json)含首次设计、失败诊断、修正、改层、扩展与撤销。重复片选、缺少 CAN 出线排针、旧修订和无效文件均被拒绝。所有工况及校验摘要见[整包索引](../output/composition-modules/dual-mcp/packages.json)。保位是修改目标，材料改变可能导致全面重布，不能将其视为全量复用。

|84 × 54 mm 实际产物|器件 / 网络|引脚 / 图页|线段 / 过孔|两档最高温升|独立回读|
|---|---:|---:|---:|---:|---|
|[双通道基础版](../output/composition-modules/dual-mcp/fitBench/package)|45 / 27|167 / 3|352 / 78|9.48 K|通过|
|[CAN 自由布局](../output/composition-modules/dual-mcp/fitCan/package)|49 / 31|183 / 3|397 / 81|21.63 K|通过|
|[从基础版保位加 CAN](../output/composition-modules/dual-mcp/fitCan/edit/cold)|49 / 31|183 / 3|401 / 82|21.66 K|通过|

[C #5 至 #63](../output/composition-modules/dual-mcp/calls/C.json)含打开、预览、确认、逐项复核和回滚。保住 45 个原件位姿，增加收发器、上拉、去耦和排针。6 网端子变化，重布 7 网，含未改端子的 DEBUG_SWDIO。四层走线全部重新求解，24 网线段结果相同。CANH / CANL 平面线长约 3.579 / 3.608 mm。没有将保位版和自由版的铜视为相同。[R #3](../output/composition-modules/dual-mcp/calls/R.json)在新进程使用 `review_replay`，回执、修订、设计文件和制造清单摘要与提交相同。`edit/cold` 沿用既有复核器的目录名，内容由 `review_read` 实际取回。撤销后重读的 25 份基础版文件逐字节相同。

## 证据与边界

[原理图](../output/composition-modules/dual-mcp/fitCan/edit/cold/schematic.json)可从[结构化声明](../output/composition-modules/dual-mcp/fitCan/edit/cold/request.json)修改再生成。[网表与 PCB](../output/composition-modules/dual-mcp/fitCan/edit/cold/design.json)在 `schematic.nets`、`schematic.nc`、`board` 和 `routes`。[BOM](../output/composition-modules/dual-mcp/fitCan/edit/cold/cam/BOM.csv)、[贴片坐标](../output/composition-modules/dual-mcp/fitCan/edit/cold/cam/placement.csv)和[CAM](../output/composition-modules/dual-mcp/fitCan/edit/cold/cam)均从相同回执读取。CAM 共 14 份文件。原理图仍标有 `held`，面向审查，未提供图形编辑器。

独立 Python 复验沿用 `composition.audit` 和 `module_trials.audit_edit`。它们重新核对绑定、BOM、端子、装配位置、走线、NC、平面、图纸及 Gerber / 钻孔等，几何、CAM、M09 至 M11 和 L2 检查都通过，每包拒绝 24 个篡改控制。[修改复验报告](../output/composition-modules/dual-mcp/fitCan/edit/independent.json)记录条件和未决项。独立热检查核对输入、工况和数值记录的一致性，没有独立热场解或温升实测。四层细分只检查标称最热工况。器件驱动、参考偏置与负载、采样瞬态、噪声、时序、上电、供应商和生产资格仍未闭合。原公开 L3 口径 6/10，实物和认证单列。

```powershell
$root = 'output/composition-modules/dual-mcp'
python -B experiments/composition.py --audit "$root/fitBench/package"
python -B experiments/composition.py --audit "$root/fitCan/package"
python -B experiments/composition.py --audit-edit "$root/fitCan"
```

## 成本

[逐次计量](../output/composition-modules/dual-mcp/meters)以 `o200k_base` 编码紧凑的 `tools/call` 参数和解析后的内容。另列 JSON-RPC 实际报文。启动、证据下载、故障注入、冷算和独立验收分开计数。[成本汇总](../output/composition-modules/dual-mcp/cost.json)的时间为往返累计，部分进程并行，未包括模型思考、离线验收、Token 编码或编译。无计费账单。

|范围|工具调用|输入 / 输出 Token|累计秒|
|---|---:|---:|---:|
|Atlas 检索|18|835 / 17,446|1.56|
|工程决策与迭代，含失败|30|8,295 / 13,692|734.90|
|功耗故障诊断|5|395 / 2,020|0.001|
|额外摘要复核|10|898 / 6,604|0.006|
|拒绝控制|5|545 / 931|0.224|
|三次分支冷算|3|2,051 / 1,272|202.13|
|自动按回执取 12 包、294 份文件|416|40,757 / 4,432,751|0.218|

53 次检索、决策和诊断合计 27,411 / 94,314 字节，9,525 / 33,158 Token。整个实验 487 次 `tools/call`，另有 6 组初始化、初始化通知及工具枚举。E2 #55 是独立供电完整重算，原表标注 cold，汇总按工程决策计。文件原文供本地复核器读取，未将百万级文本作为模型上下文。末轮两个 `hardware_project` 分别耗时 41.93 秒和 49.27 秒，输出 647 / 688 Token。保位预览 41.12 秒，确认复用预览 0.408 秒，撤销 0.006 秒，新进程冷算 72.91 秒。三个相关服务进程的会话峰值均低于 221 MiB。

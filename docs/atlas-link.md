# 从真实电路到新板的联调

后续默认按声明精简取证。复现本页原有完整展开方式时，在选择文件中设置 `"evidence": "full"`。参见[同程序对照和成本](atlas-selection.md)。

实验使用 [Atlas 电路查询协议](https://github.com/NoOneAhead/OpenHardwareAtlas/blob/40500c69b8a79ec11fd977f28632c309d8354952/docs/modules.md) 和已有的 `hardware_project`。AI 选择源位置、决定保留哪些端口、替换哪些器件并提出目标拓扑。Python 读取证据和生成请求，Rust 内核沿用器件库、模块展开、复用分配、布线、工艺及制造输出。新设计没有写入源板坐标或走线。此实验没有训练模型或调用远程大模型服务。

后续实验一并保留了[检测输入与缓冲](atlas-sensing.md)、[自动取串联支路与两级滤波](atlas-twopole.md)和[工艺候选与铜厚对照](atlas-stack.md)。

## 直接复验

[联合复验](atlas-sensing.md) 在同一会话中验证后续的厚铜与检测板声明，并补齐标准输入。下文保留最初的五板数据。

[标准输入](../output/atlas-link/requests) 可分别送给同一开发程序。只生成新板和独立复核时不需要 Atlas。本次使用 Windows、锁定的 Rust 依赖、Python 3.13 和项目已有的独立审图环境。运行目录是仓库根目录。请使用空的输出目录。

```powershell
$env:CARGO_PROFILE_RELEASE_LTO='false'
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS='64'
$env:CARGO_PROFILE_RELEASE_INCREMENTAL='true'
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL='2'
cargo build --locked --offline --release --jobs 4 --target-dir target/composition --bin aieda
$exe = (Resolve-Path target/composition/release/aieda.exe).Path
& $exe hdi output/atlas-link/requests/gateway.json --out build/one-gateway
python -B experiments/composition.py --audit build/one-gateway
```

完整复验从本地只读 MCP 检索开始。要求客户端有 mcp、psutil、tiktoken 和工程原有的独立解析依赖，服务端使用 Atlas 的 Python 环境。指定快照、PCB、原理图、项目设置原件均需在本机保留。本轮有 3,088,236,544 字节的快照，原件和库快照没有随源码上传。

```powershell
python -B experiments/composition.py --exe $exe --out build/atlas-new --atlas ../OpenHardwareAtlas --atlas-python ../OpenHardwareAtlas/.venv/Scripts/python.exe
python -B experiments/composition.py --audit-edit build/atlas-new/gateway
```

[平台和选择声明](../examples/composition/atlas) 可整体复制，用 `--atlas-input` 指定另一目录。修改 `cases` 选用引脚组和两端支路。用 `bases` 替换本地实例与约束，用 `derived` 的标准 `bind` 和 `add` 修改父设计。复用新器件仍需已核对的本地封装、引脚、额定值和适用模型。当前实验投影器支持有匹配表的主控复用、完整端口器件、显式改型连接器和直连非极性 R/C。任意原理图拓扑的自动识别和无库器件建模仍未完成。

## 选型与证据边界

1. [实板控制器](https://github.com/szf2020/STM32-Isolated-RS485-DevBoard/blob/b03b181fbe3ea7c21387590ca5b7f76935c5c32a/RS485_V4.kicad_pcb) 提供 STM32F103C8T6 的 12、13、19 脚控制关系。用本地复用表得到 USART2 和 PB1。30、31 脚和 J5 支持第二串口。改用本地四脚连接器，增加一个地脚。另一候选的 19 脚缺乏可用网络证据。新板使用非隔离接口，不继承隔离性能。
2. [收发器电路](https://github.com/frahlg/nibe-esp32-gateway/blob/4570b11955a0957dc0e0ecd1e8890fdc64ca5bb9/hardware/kicad/nibe-esp32-gateway.kicad_pcb) 提供 THVD1450DR 的完整 8 脚分网、R7 方向下拉、R8 接收上拉、C12 去耦和 R9、R10 可选偏置。另一同型号位置也可核对两个 10 kΩ，偏置是否同样存在未确定。终端经过跳线，未按常接处理。标称值用本地 0805 核对，原封装和额定值不沿用。
3. 先按图板重合度、层数偏好和已观察到的线宽筛选参考。收发器两层来源的最小线宽 250 µm，四层备选为 112.4 µm。复查布局文件及项目设置的文件摘要，保留引脚分组、邻接距离、各网线宽和过孔钻孔。默认网络类不代表逐网约束。目标板仍按本地规则布线、校验间距和成品孔。来源审计范围见 [Atlas 原件核对](https://github.com/NoOneAhead/OpenHardwareAtlas/blob/40500c69b8a79ec11fd977f28632c309d8354952/docs/module-replay.json)。
4. 双 ADC、CAN、供电、调试和其余辅助电路来自原有本地模块。源板复用端子逐一穿透 PCB 绑定、网表和可编辑原理图，位号料号再对 CAM 的 BOM 和坐标表。独立回读同时覆盖整板。引脚同网不能证明功能、电气余量、许可范围或实物可用性。

## 冻结程序后的实测

[全量指标与拒绝记录](../output/atlas-link/report.json) · [来源映射、工况和历史失败](../output/atlas-link/evidence.json)

本次开发程序 SHA-256 为 `b3f33b2578e05ffb9124da229465c1a5c96db5febe723f36e60af63389709392`。353 个库文件的联合摘要为 `90d88fb16f709532bcd43e8b0bb20db2db5d56272ca958b49e1b89d04c4f9a9f`。整轮耗时 177.30 秒。程序、数据、选择声明与核心实验脚本在首尾核对相同。每次设计沿用 1,800 秒、8 GiB、8 逻辑核、零手工编辑的预算。采样内存和 CPU 为观测值，不能当作操作系统对瞬时峰值的强制限制。

|设计|层|器件 / 网|复用端子 / 全板|线段 / 过孔|原理图页 / CAM 文件|简报输入 / 输出 Token|构建 / 独立复核秒|
|---|---:|---:|---:|---:|---:|---:|---:|
|node 主控与收发器|2|20 / 12|17 / 100|216 / 22|2 / 12|612 / 340|0.800 / 0.834|
|service 加第二串口|2|21 / 14|22 / 104|247 / 31|2 / 12|674 / 354|0.916 / 0.668|
|biased 再加偏置|2|23 / 14|26 / 108|253 / 25|2 / 12|732 / 340|0.520 / 0.690|
|capture 加双路 ADC|4|50 / 32|17 / 185|368 / 73|3 / 14|507 / 454|13.176 / 1.895|
|gateway 采集再加 CAN|4|54 / 36|17 / 201|432 / 93|4 / 14|625 / 488|18.820 / 3.137|

每块板的简报先保留 `independent_review=UNKNOWN`。同修订独立脚本再检查 L2、几何、CAM、M09、M10、M11。5 份直接生成与 3 份编辑分支均为 6 项 PASS。每份直接生成的 21 至 25 项产物及 receipt 在空目录冷算一致。详细报告单列。简报 5 次合计输出 1,976 Token，冷算时相同设计用 detail 模式合计 69,808 Token。计本地 o200k_base，未测大模型费用。

Atlas 同一会话内两次候选选择共 0.446 秒，输入 402 字节 / 133 Token，结构化输出 1,902 字节 / 749 Token。加入线宽前同一检索为 704 输出 Token。快照启动与校验另计 22.16 秒。目录和 3 个详细位置另计 4 次、21,666 字节 / 7,806 输出 Token，负例另计 1 次、2,463 输出 Token。完整 SDK 序列化与工具参数分别留在报告。大模型可只读摘要，在本地复核器中保留详细证据。

## 修改与恢复

|动作|BOM 改动数|移动的原件数|重新布线的网数|6 次 MCP 往返总秒|输入 / 输出 Token|
|---|---:|---:|---:|---:|---:|
|service 增加偏置|2|19|14|1.670|1,374 / 2,987|
|node 上拉沿 X 正向移动 100 µm|0|1|2|0.774|1,193 / 3,308|
|capture 绑定主控端口、加 CAN 及接头|4|5|34|31.179|1,317 / 3,568|

每组均执行打开、预览、确认、读差异、撤销和关闭，再启动独立进程冷算分支。撤销回到父修订。结构修改与从头生成的物理修订相同。位置微调只有 R8 与 RX、VCC 改变。增加 CAN 时新增 CTX、CRX、CAN_H、CAN_L，VCC 和 GND 也有端子变化。两个结构修改仍导致较大范围的重排和重布。

## 风险和未决

- 首次两层板 DIR 的同网开槽间隙为 131.155 µm，低于 150 µm。另一板 TX 尚有 1.048 µm 的短缺口。内核加入转角移动和连续带检查。四层无上拉、带终端两例原有同一处约 7,073 µm² 封闭空腔，经共享走线分支裁剪后重新通过检查。算法保留连通、禁布、旁路和候选预算，独立几何判据未放宽。
- 四层初次缺少收发器负载，补数据后仍不支持接收上拉。按 [TI SLLSEY3E 第 5、9 至 10 页](https://www.ti.com/lit/ds/symlink/thvd1410.pdf#page=9) 核对管脚、供电和接收输出测试条件。收发器本体 70 mA 为假设，带载最大电流保持 UNKNOWN。R8 的低电平情景按 3.399 V、10 kΩ、初始容差 1% 上界计 0.343 mA、1.167 mW。四层组合按 4 个电源与通道工况回读，最高温升分别为 16.82 K 与 23.93 K。回读核对条件和结果一致性，未独立重解热场。两层板没有建立完整的温升证据。
- 15 个拒绝例包括明确料号冲突、图板分网不同或缺证、原件修订或字节不同、未装、工艺筛选失败、复用冲突、无效驱动器、过载、缺少灌电流路径和重复负载。330 Ω 上拉超过 8 mA 接收输出测试条件，被拒绝。
- 本冻结程序仅改两层外铜为 70 µm 时，两例 VCC 开槽为 168.52 与 155 µm，低于 180 µm，M09 为 UNKNOWN。另一例 GND 未连通。历史结果不回写。接口电平余量、ADC 噪声、动态负载、端接、时序、EMC、实物和认证仍须补证。
- 本实验独立于冻结十题，未改变既有验收、历史失败、盲题和版本。产物用于开发复核，禁止从 PASS 推断量产资格。

## 加厚铜箔的同程序复验

[追加记录](../output/atlas-link/foil.json) 保留上一轮的 [失败数据](../output/atlas-link/evidence.json) 和原有十题。现有选择声明增加 3 个 `constrain`，分别把 node、service、biased 改为 `copper_um=[70,70]`。可重用上面的完整命令。第一轮的输入及执行代码保留在 [699d2644](https://github.com/NoOneAhead/AI-EDA/tree/699d2644a6e4567b13e87110fb66a0cfdfa70a1f/examples/composition/atlas)。

本轮冻结程序为 `ff1aabf8b2f3945b880cb5053451019242117810162a0f611878ce3a1c595c68`，353 份库数据联合摘要不变。8 个设计、6 组修改、15 个拒绝用例共耗时 207.19 秒。原来 5 个物理修订与 3 个分支修订均保持一致。增加的三板各有两层铜，目标工艺线宽和间距升为 180 µm。三板的原理图网表、BOM 和器件位置保持不变，全部网络重新布线。编辑冷算的物理修订等于直接生成，撤销后恢复父修订。三板和三组编辑的六项检查均通过。

|父设计|搜索展开数 / 350,000|线段 / 过孔|简报输入 / 输出 Token|构建 / 独立复核秒|物理修订前缀|
|---|---:|---:|---:|---:|---|
|node|221,009|238 / 17|620 / 366|0.687 / 0.606|89bdab13|
|service|286,998|265 / 28|682 / 365|1.184 / 0.714|d697b8a8|
|biased|96,029|287 / 33|740 / 372|0.545 / 0.876|d6ae55cd|

两层板的普通通孔可在内部搜索期间同时重接两面分支。变更范围受焊盘半径、旁路、连通和工艺检查限制。若最细网格的协商只剩一条新开路，额外保护这条网络并限一次重试，仍从原预算扣除。service 中受保护的是 NRST，最后 GND 和 VCC 分别消耗 2,201 与 5,794 次。独立脚本复算尝试开销，篡改保护列表、价格、上限、起始网或剩余开路均被拒绝。铜箔加厚的可布性得到软件验证，两层完整带载温升没有测量值。

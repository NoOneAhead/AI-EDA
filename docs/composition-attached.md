# 双通道采集板增加 CAN 和 RS-485

后续的 [5 V 供电、厚铜叠层和重新布线试验](composition-thermal.md) 保留了本页的原始失败与修订。本页费用和结果对应当时的冻结程序。

本轮从 [两层控制板](composition-controller.md) 的 `d870153` 继续。在同一个 `hardware_project` 中，四层双路 ADC、片选、基准、MCU、外引串口、片上备用串口、RS-485 和 CAN 共用一块 PCB。开发试验沿用 30 K 温升限值和声明预算。公开十题 L3 仍为 6/10，完整修改回滚仍为 2 块。USB、BGA、综合板制造缺证和 DDR 未连通不改判。未启封盲题，未新增实物、L4 或认证证据。

## 两个通过复核的设计

两份声明都是 90 × 54 mm、输入 4.25 V ±5%、逻辑电源 3.3 V，外部负载 80 mA。这里的输入电压与原 5 V 试验不同。简报给出工程风险、证据索引和可执行的回读命令。独立复核在生成之后执行，生成阶段的 `independent_review` 始终是 UNKNOWN。

|输入与证据|器件 / 引脚 / 网络|孔数 / 去耦路径|计算最高温升|生成 / 独立复核|
|---|---:|---:|---:|---:|
|[MCU＋双路 ADC＋RS-485](../output/composition-modules/attached-study/acquisition/input.json) · [收据](../output/composition-modules/attached-study/acquisition/package/receipt.json) · [复核](../output/composition-modules/attached-study/acquisition/audit.json)|50 / 185 / 32|109 / 15|17.16 K|23.51 / 4.37 s|
|[再加 CAN](../examples/composition/attached.json) · [收据](../output/composition-modules/attached-study/attached/package/receipt.json) · [复核](../output/composition-modules/attached-study/attached/audit.json)|54 / 201 / 36|117 / 16|22.53 K|26.56 / 4.94 s|

两份交付各有四页可编辑原理图、网表、BOM、贴装、PCB、CAM、测试点与四组电源工况。每份 22 个 NC。独立回读检查连通性、几何、CAM、M09、M10、M11，直接生成的两份包和编辑后的冷回放均为六项 PASS。每份直接交付通过 24 个制造反例检查。两次直接生成的原始收据与先前同输入试算逐字节一致。独立脚本检查各工况输入、负载、电流、热量分配及结果一致性，尚无第二套独立热求解或实测。

[编辑会话](../output/composition-modules/attached-study/attached/edit/session.json) 用一次事务完成 3 个 `bind`、2 个 `add` 和 1 个 `mux`。USART2 的 TX、RX 保持在 U2.12、U2.13。收发方向从 PA1 的 U2.11 改到 PA8 的 U2.29。CAN1 使用 PA12、PA11，标称 500 kbit/s，外部终端。新增总线排针、收发器、偏置和去耦共 4 件，变化网络为 CAN_H、CAN_L、CTX、CRX、DIR、VCC、GND。铜线改变。预览与实测差异一致。

声明修改触发整板重编译。提交和冷回放的分支修订为 `c414efd9…`，其中记录了父修订与事务。直接生成的物理修订为 `bc42cd82…`，与[冷回放收据](../output/composition-modules/attached-study/attached/edit/cold/receipt.json)的 physical_revision 相同。25 个收据覆盖文件逐一相同。撤销恢复 `ef6ae668…` 的原始收据。两层板的局部移动仍单独使用增量路径。

## 为什么先前卡住

[旧输入和试算记录](../output/composition-modules/attached-study/trials.json)包括原始 `unbound physical provider` 错误。此前混合板只允许少数提供者，附加器件只能接已有网络。原主机还把两个 UART 都引到了排针。现在保留一个外引串口，用同一套 `mux` 指定另一组完整信号和方向 GPIO。复用原有器件表、层级网表、装配、设备额定值检查、去耦、板级布线和制造读取。校核端独立展开端口向量、扩展端口、复用组和器件引脚，用负载端子定位电流，避免按数组顺序猜测元件。

备用接口限于未占用的 UART 和定向 GPIO。附加有源器件需要[负载与逻辑模型](../library/system/peripheral_loads.json)，本轮仅收录 THVD1410DR。其局部终端和偏置是库内模块。没有为整块电路增加专用分支、关键词、器件坐标或走线。无模型的 THVD1450DR 会在此路径被拒绝。

[TI THVD14xx Rev E 第 9 至 10 页](https://www.ti.com/lit/ds/symlink/thvd1410.pdf#page=9)给出工作条件和接收器高低电平限值，静态供电电流的表列试验为空载。**70 mA 是含局部偏置的开发负载假设**。它与 CAN 和主机负载一起进入稳压器电流、压降和热计算。带载上限保留 UNKNOWN。尚缺电缆、终端发热、启动、真实动态负载、ADC 噪声、整机时序和 EMC 验证，不具备投产结论。

## 工艺和热约束改变了选择

- 原 88 × 52 mm、5 V、80 mA 工况，SPI1 首次方案仅通 35 网，SPI2 达到 36/36。最高计算温升 40.27 K，拒绝交付。90 × 54 mm 和 96 × 60 mm 的 5 V 同外载工况分别为 33.90、37.56 K，均拒绝。4.2 V 输入在负偏差角触发 LDO 范围检查。
- 88 × 52 mm、5 V、10 mA 外载的温升 29.42 K。改为 4.25 V、80 mA 后为 26.52 K。两者在 VREF 上均有 130 µm 同网铜缝。原搜索只看现有线宽附近，尝试次数为 0。扩大到工艺允许加宽的可达范围后累计尝试 129 次，仍未找到合法修复。保留 M09 UNKNOWN。另一次交换片选，表层估计无待处理网络，独立 CAM 仍检出封闭空洞。
- 冻结程序后改变板框和 GPIO 绑定。90 × 54 mm 带 CAN 的 PA8 通过，去掉 CAN 后同一方向脚留下 65 µm 铜缝。无 CAN 的 PA1 和 PB1 均通过，按较低计算温升选择 PA1。候选比较在开发试验中完成，内核尚未自动联合选择板框、供电和接口。该试验没有证明原 5 V、80 mA 约束可满足。
- [汇总](../output/composition-modules/attached-study/summary.json)另有 9 个声明拒绝和 3 个独立篡改反例，覆盖占脚、方向、误接、型号无模型、错误终端、负载或引脚篡改。[5 V 复跑](../output/composition-modules/attached-study/high_input/brief.json)仍拒绝交付。

## 复现和成本

在仓库根目录采用[同一开发构建配置](composition-modules.md#如何重放)。前两条命令各用一个新目录，后两条可直接复核已归档文件。

```powershell
python -B experiments/composition.py --modules --with-can --exe target/composition/release/aieda.exe --out build/attached-repeat
python -B experiments/composition.py --modules --exe target/composition/release/aieda.exe --out build/leaf-repeat
python -B experiments/composition.py --audit output/composition-modules/attached-study/attached/package
python -B experiments/composition.py --audit-edit output/composition-modules/attached-study/attached
```

程序 SHA-256 为 `267813bcb3c2c4e2d62c8947934ffe3327f16097e724440bca360a03f6744a0a`。342 份库 JSON 的摘要为 `474b4a77a0ff4a1dbad26073c5ce5bd649fe074d2433f4801b6035ab607c1896`。试验前后一致。每行费用取自实际传输，Token 按 o200k_base。

|操作|调用|输入 / 输出字节|输入 / 输出 Token|耗时|
|---|---:|---:|---:|---:|
|无 CAN 直接生成|1|1424 / 1351|495 / 438|23.51 s|
|带 CAN 直接生成|1|1725 / 1471|613 / 468|26.56 s|
|打开、预览、提交、差异、撤销、关闭|6|3973 / 9437|1415 / 3271|65.98 s|
|冷回放|1|2206 / 882|786 / 343|35.50 s|

冷回放后的独立验收另计 2.70 s。部分试算与测试并行，单次耗时仅作开销记录。[回归](../output/composition-modules/attached-study/regression.json)中的双路 MCU＋ADC 和增加 CAN 的原路径均通过六项复核。两层模块 12 次生成和 7 次编辑与上一轮修订一致，26 个反例按预期拒绝。相同双路 RC 请求 1 次 CLI、1024 字节、348 Token，旧程序报错 74.17 ms、160 字节、36 Token，新程序简报 81.74 ms、892 字节、315 Token。另加 detail 后 82.53 ms、输出 18877 字节、6877 Token。

本轮通用 Rust 入口、计算和测试 8 个文件增加 403 行、删除 33 行。按板名新增专用分支 0。实验与复核 5 个文件增加 380 行、删除 63 行。Windows fmt、Clippy 全目标零警告，离线锁定测试 725 通过、0 失败、1 忽略。未发布新版本。

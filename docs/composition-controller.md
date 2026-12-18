# 两层 MCU 与 RS-485 的引脚选择、换口和回读

本轮从 [模块装配试验](composition-modules.md) 的 `a07777c` 继续，使用同一个 `hardware_project`。开发样本不计入公开十题。公开 L3 保持 6/10，完整修改回滚 2 块。USB、BGA、综合板的制造证据仍不足，DDR 仍未连通。没有使用盲题或更新 L4、实物和认证结论。

下一轮已验证[双路 ADC 同板增加 CAN 和 RS-485](composition-attached.md)。下文保留本轮的范围和失败记录。

## 可复验的输入与交付

[控制板声明](../examples/composition/controller.json) 只含板形、工艺要求、实例和绑定。两层 64 × 46 mm，独立 3.3 V 输入，STM32F103C8T6、复位、启动、SWD、THVD1410DR 和终端电阻，不依赖 ADC。用 `cpu.mux` 选择整组外设、GPIO 方向及信号到网络的映射。复用器件的 mux、mux_caps 和引脚角色表，检查重复资源、未声明网络和供电。当前支持一个控制器、UART、GPIO、SWD 和启动绑带。独立脚本按固定版本的库条目重新推导焊盘与网络。

|归档|TX / RX 的 CPU 脚|DIR|钻孔|布线尝试 / 累计展开|生成 / 独立复核|
|---|---|---|---:|---:|---:|
|[USART1](../output/composition-modules/controller-study/controller/package/receipt.json) · [复核](../output/composition-modules/controller-study/controller/audit.json)|30 / 31|29|39|1 / 38,076|422 / 648 ms|
|[USART2](../output/composition-modules/controller-study/uart2/package/receipt.json) · [复核](../output/composition-modules/controller-study/uart2/audit.json)|12 / 13|29|46|6 / 281,530|944 / 612 ms|

两份交付各有 20 件、100 个引脚、32 个 NC、12 个网络、两页可编辑原理图，以及 PCB、装配、BOM 和 CAM。收发器的 TX、RX 分别在 4、1 脚。八条电源去耦路径均重新测量。两种供电探点均可达。每份独立回读的连通性、几何、CAM、M09、M10、M11 全部通过，各拒绝 24 个制造负例。生成时[简报](../output/composition-modules/controller-study/controller/brief.json)保留独立复核 UNKNOWN 和复核命令。应用功能、源与负载、温升、全工况额定值未验，不能据此投产。

[换口会话](../output/composition-modules/controller-study/uart2/edit/session.json) 的单步 `changes` 为

```json
[{"op":"mux","id":"cpu","unit":"USART1","group":{"kind":"uart","unit":"USART2","bind":{"TX":"TX","RX":"RX"},"config":"default"}}]
```

预览中只有 RX、TX 两个逻辑网络变化，BOM 不变，铜线有变化。声明级修改重新编译整板。提交、冷回放、直接改写声明三者的修订及收据覆盖的 20 个文件一致，撤销恢复原收据。另测的 100 µm 移动沿用局部增量修改。打开、预览、提交、差异、撤销、关闭共 6 次 MCP 调用，合计输入 / 输出 3348 / 8144 字节、1224 / 2889 Token、2243 ms。单独的冷回放 1310 ms，独立复核 676 ms。

## 工艺和搜索边界

复用既有自动布局、去耦优先布线和表层铜修复。对多条去耦链路，布局和布线在各自总预算内调整网序、栅格与候选数，先处理上轮未通的网络。累计位置尝试不超过 1,200,000，布线展开不超过 350,000。每个候选重新检查去耦距离。未写死坐标、走线和板型。后续要在放置时排除更多工艺冲突。

[早期记录](../output/composition-modules/controller-study/early.json) 保留首次电源未通、改序后地网未通、表层细缝和孤立空洞，以及四层内铜失败。临时程序没有留存哈希。相同 10 份输入最初仅 1 份生成成功。[冻结程序试验](../output/composition-modules/controller-study/pin-sample.json) 中 USART2 搭配五个方向脚全部通过，USART1 只有 PA8 通过。USART1 + PA0 的 phy_U3.2 焊盘桥接检查拒绝，PA1 缺 SWDIO，PB1 缺 RX，PB10 缺 DIR 和 GND。失败时无交付包。这组开发样本与公开分母无关。

[分压器](../examples/composition/divider.json) 另做了一次数据验证。沿用上一轮程序 `faa80162…`，初始缺少精确外形。按 [TDK 特性表第 1 页](https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/charasheet/c2012x7r1c105k125aa.pdf#page=1) 增加 [尺寸摘录](../library/system/evidence/C2012X7R1C105K125AA.json) 和对应外形后，仍用原型号，4 件、10 脚、3 网通过[回读](../output/composition-modules/envelope/audit.json)。此时库为 340 份 JSON。摘要绑定本地摘录，未归档厂商 PDF 字节或其摘要。新程序和外形复核器均核对摘录与极限尺寸。

## 复验与开销

在仓库根目录使用[同一构建配置和独立验证依赖](composition-modules.md#如何重放)。完整实验要求一个新输出目录。归档回读无需重建程序。

```powershell
python -B experiments/composition.py --modules --exe target/composition/release/aieda.exe --out build/controller-repeat
python -B experiments/composition.py --audit output/composition-modules/controller-study/controller/package
python -B experiments/composition.py --audit output/composition-modules/controller-study/uart2/package
python -B experiments/composition.py --audit-edit output/composition-modules/controller-study/uart2
```

[实测索引](../output/composition-modules/controller-study/summary.json) 中程序为 `80ff28c570700d7ab435c7310d78d66a07687d9e922617bf721e904f37bbded3`，341 份 JSON 的库摘要为 `c051cd92a88975a119e96bc35f632879fd0d646791f1549fce74909b48b49a45`，实验前后一致。12 次直接生成包含还原的重复输入，计 11 个不同修订。12 次生成和 7 次编辑六项全过，另拒绝 26 个反例，含无此串口、复用歧义、交换 TX/RX、重复占脚、供电越界和篡改外形。[旧混合板回归](../output/composition-modules/controller-study/regression.json) 保留双路与探针版的 M09 UNKNOWN，新冷算双路修订仍为 `8c696186…`，六项通过。含 ADC、CAN 的复合板接 RS-485 仍受[提供者绑定限制](../output/composition-modules/boundaries.json)。

同一双路 RC 请求的单次 CLI 输入为 1024 字节、348 Token。用 `--before build/rail-solver/batch.exe` 测得旧版报错 27.73 ms、输出 160 字节和 36 Token。新版简报 49.56 ms、892 字节和 315 Token。另加 detail 后输入 1038 字节、352 Token，输出 18877 字节、6877 Token，耗时 50.08 ms。Token 用 o200k_base，耗时均为单次样本。

本轮通用 Rust 入口、内核和测试 9 个文件增加 440 行、删除 30 行，按板名新增分支 0。验证与实验 3 个文件增加 206 行、删除 21 行。Windows 上 fmt、Clippy 全目标零警告、离线锁定测试 724 通过、0 失败、1 忽略。开发构建未走正式发版流程。

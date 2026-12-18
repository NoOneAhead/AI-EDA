# 两层模块的实际交付与可撤销修改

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

# 从真实反馈网络到二阶调理板

## 可用的交付包

这是继[双通道调理板](indexed-buffer.md)之后的私有开发试验。模型选定 50 × 34 mm、双层 35 µm、3.3 V 外供，保留 A 路，在 B 路增加 200 Hz 检查并将 5 kHz 的增益上限降至 −55 dB。保持 50 Ω 源阻抗、5 V 直流偏置和两路 100 kΩ 负载。板框、数值目标和元件选择均由模型决定。1800 秒、8192 MiB、8 个逻辑核、0 次人工编辑的项目预算未改。

[资料目录](../output/composition-modules/active-filter)下每份包有可编辑的 `schematic.json`、`design.json` 内的 `schematic.nets`、`board` 和 `routes`，以及 `cam/BOM.csv`、贴装、光绘、钻孔、工艺和文件清单。`receipt.json` 绑定各自修订。

|包|器件 / 端子 / 网络|线段 / 过孔|页 / CAM 文件|开路|
|---|---:|---:|---:|---:|
|[一阶父版](../output/composition-modules/active-filter/fixedBase/package)|13 / 38 / 9|93 / 10|1 / 12|0|
|[二阶自由布局](../output/composition-modules/active-filter/stageB/package)|15 / 42 / 10|131 / 12|1 / 12|0|
|[二阶保留位置](../output/composition-modules/active-filter/stageB/edit/cold)|15 / 42 / 10|113 / 10|1 / 12|0|

## 检索、判断与重组

- [Atlas K9](../output/composition-modules/active-filter/calls/K9.json) 第 4 次查询以图板共同端子为条件，22 个候选组中取前 5 个。第 5 至 10 次比较 MechatronixLab/STM32XP 的 U6 和 Fyfar/dc_load 的 U5。两者 LM324 封装均把 14 个脚分成 4 个信号单元和 1 个供电单元。前者 6、7 同网，后者分网并接驱动负载。仅采用前者的反馈关系。Atlas 私有仓库 `53e6d09` 的 [图板回读证据](https://github.com/NoOneAhead/OpenHardwareAtlas/blob/53e6d0932dd5a76a6db0b5a23ba1e2416ca91b69/docs/unit-evidence.json)保留原始图纸和器件歧义。共同引脚分组不证明型号、电气条件或许可证兼容。
- 第 11、12 次确认 `/ANALOG/AA2FB` 的 C22.1、R26.1、R24.2。源板 R24、R26 各 10 kΩ，C22、C20 各 100 nF。新板沿用已选 TLV9002IDR 和 B 路 10 kΩ / 3.4 kΩ 分压，增加 R7 从分压点接至同相端、C4 从分压点接至跟随器输出。C2 留作同相端对地电容。运放供电、实际分压、负载与源项目不同。未复制坐标或走线。
- 模型通过两个独立 stdio MCP 服务发送 `tools/call`，比较候选，决定器件与参数，提交 `hardware_project` 并按结果选择修改。记录器只传递参数、计量与分片取件。原理图、布局布线、工艺与制造输出由 AI-EDA 自研内核生成。外部程序做复算、文件比对与变异测试。调试 CLI 未计作设计调用。两服务可以单独启动。

## 实际失败与修复

1. [上轮 E24](../output/composition-modules/indexed-buffer/calls/E24.json) 第 7 次查询 4020 Ω 空结果。963 个订单记录中 6 个标称值存在一次浮点舍入偏差。首版修复在 25 项定向测试中失败 1 项，0603 的 4.02 kΩ 反序列化后为 4019.999999999999。启用浮点往返解析，再从受校验的原十进制标签恢复紧邻边界的值。查询在排序、截断前处理，严格不等式仍受测试。库文件和索引未改。[E25](../output/composition-modules/active-filter/calls/E25.json) 第 3 次同参数精查命中，响应从 63 到 150 Token。
2. 第 7 次二阶设计从零生成失败。第 8 次读取 `DIV_A` 四端子，第 9 次详细复算显示 `budget C1.1`，原始搜索耗尽 350000 次扩展，修复可用 0 次。保留原失败。对于只有一条强制表面去耦连接且可用两种策略的板，首轮留一半预算给去耦优先的求解器，早停余量共享。没有追加预算或按器件名分支。
3. [E30](../output/composition-modules/active-filter/calls/E30.json) 第 3 次重交[原声明](../output/composition-modules/active-filter/requests/stageB.json)。首轮用 175000 次，仍有三网未连，去耦优先用 21844 次接通。总计 196844 次。原调用 0.782 秒、失败简报 185 Token，本次 0.865 秒、含交付索引和电气摘要 1042 Token。第 4 次按需核对引脚、逻辑和制造条目，随后取完整包。
4. [同参变化](../output/composition-modules/active-filter/comparison.json)覆盖精查、失败重投、原布局换阻与三个封装。`roundControl` 相对上轮 `driveA` 的设计文件有 14 处浮点末位变化，因此修订改变。五组对照各 21 个文件仅 `source.json`、`design.json` 和收据变化，图纸、网络、布局布线和 12 份 CAM 各自相同。

## 独立复核、修改与拒绝

[冻结记录](../output/composition-modules/active-filter/freeze.json)中的 `fixed` 为开发程序 SHA-256 `d45d26c1efa5495bcf4d34bb96e6c127f28f26b3126f83306308155ccf612ad7`。E30、E31、E32、R8 共用它、354 份库文件和同一器件索引。E25 至 E29、R7 为修正路由前的开发程序，另列。E28 的保位候选在自由布局失败时已能生成，后来与 E32 的 21 份文件逐字节相同。

- [E32](../output/composition-modules/active-filter/calls/E32.json) 第 5 次用 4.02 kΩ 预览，200 Hz 的 −13.471 dB 超出要求 [−18, −14] dB，拒绝且父版未动。第 6、8 次以 8.06 kΩ 预览和确认。新增 C4、R7，改变 BUF_B、DIV_B、FILT_B 三网端点。13 个已有位置不变，新旧共有的 GND、SCALE_B 和 VCC 也重布。R8 从父声明和修改独立冷算，绑定同一修订及 21 份文件。第 31 次撤销，逐字节恢复父版。保位与自由布局有相同的目标声明，铜图各自复核。
- B 路标称 1.247187 V，直流区间 1.22852 至 1.26604 V。标称 50、200、5000 Hz 增益为 −12.358、−15.550、−58.260 dB。一阶原版在 5 kHz 为 −30.183 dB。独立节点方程复算 2048 个容差顶点并检查连续区间。二阶版 5 kHz 区间约为 [−60.078, −56.270] dB。
- [7 份独立审计包](../output/composition-modules/active-filter/packages.json)的 M09、M10、M11、L2、几何与 CAM 均通过，主动板各拒绝 31 个制造变异，无源板各 25 个。合计 11 次完整传输 231 份文件，重复包只留摘要。服务对独立复核保持 `UNKNOWN`。包外证据单列。
- 本地订单表的[独立核查](../output/composition-modules/active-filter/orders.json)对照原始标称字符串、索引、器件、封装、模型和数据表。核对 [Vishay 标准模式表](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=2)及[机械尺寸](https://www.vishay.com/docs/20035/dcrcwe3.pdf#page=11)，未用扩展额定值。R5 在父版约 0.467 mW。二阶版的 7 个电阻均有标准 P70 数据。R7 标称直流功率为零，只在理想同相输入无直流输入电流的模型中成立。三块无源板分别将 R2 改为 0603、1206、1210，P70 记录各由 1/2 补到 2/2。八处索引器件共拒绝 112 个封装或来源变异、56 个额定值变异。旧包回读保留 `unreported_p70`，严格验收会拒绝旧包缺项。

```powershell
$root = "output/composition-modules/active-filter"
$paths = foreach ($id in "fixedBase","stageB","roundControl","ratedp0603","ratedp1206","ratedp1210") { "$root/$id/package" }
foreach ($path in $paths) { python -B experiments/composition.py --audit $path }
python -B experiments/composition.py --audit-edit "$root/stageB"
$paths += "$root/stageB/edit/cold"
python -B experiments/module_orders.py --require-ratings @paths
```

## 实测成本与工程边界

[计量](../output/composition-modules/active-filter/cost.json)使用 `o200k_base`，分别记录紧凑 MCP 参数与解析后的结果。完整 JSON-RPC 字节、分组及会话协商另列。以下为所有尝试的实际往返时间之和，包含重复查询与失败，可能有重叠。未计模型思考、分词、编译和包外验收。无计费数据。Atlas 进程 CPU、内存缺测。

|用途|调用|输入 / 输出字节|输入 / 输出 Token|秒|
|---|---:|---:|---:|---:|
|Atlas 检索含完整对照|16|2499 / 72555|800 / 27290|7.152|
|EDA 设计、精查与修改|23|25130 / 40562|9721 / 15404|5.329|
|失败诊断含一次全量|2|2557 / 66796|999 / 26268|0.746|
|验收报告|8|1888 / 29038|828 / 11632|0.002|
|故意拒绝|2|1638 / 2996|664 / 1052|0.171|
|冷算|2|5998 / 4434|2410 / 1766|1.636|
|整包读取|247|59847 / 2567794|24451 / 956928|0.075|
|合计|300|99557 / 2784175|39873 / 1040340|15.111|

K9 第 5 至 8 次两张同参卡合计从完整 7983 降至精简 3254 输出 Token，时间从 0.841 到 0.980 秒。E25 的全量失败诊断单次占 26049 输出 Token。整包分片可以在客户端归档，未将全部内容送入模型对话。

新增逻辑在器件查询、额定值绑定和通用模块路由中，没有按板型增加分支。沿用硬件入口、层级编译、独立节点求解、图板和制造回读。未覆盖实际运放带宽、相位裕量、压摆率、有效电容、噪声、漂移、交流发热、供电和温升。下一步加入真实稳压与外部负载工况。正式 L3 仍为 6/10，保留原十题、盲题与制造缺证。没有实物、认证或正式发布。

本轮 `src` 含回归测试新增 335 行、删除 18 行，独立复核脚本新增 123 行、删除 1 行，板型专用解题代码 0 行。常规 Rust 829 项通过。另在独立目录运行冻结输入的旧路由门限试验，首次未传库路径，指明同一库后通过，两条结果去除计时与上轮一致。七包从 Git 暂存树解出独立复验，六项检查均通过。

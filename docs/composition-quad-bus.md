# 四通道 ADC 与双总线同板实验

在 [双通道加 CAN 和 RS-485 的输入](../output/composition-modules/contact-study/bus/input.json)上增加第二个已有 `sar_pair` 实例，增加 IN3、IN4 和两根片选，沿用主控、时钟、数据及两组总线接口。全程使用结构化 `hardware_project`，只改端口、供电、工艺和尺寸声明，未给定器件坐标、走线或预制网表。首次搜索与后面的布局器改动分开冻结。

## 可用文件与边界

[通过回读的输入](../output/composition-modules/quad-bus-study/standard/input.json)采用 88 × 52 mm 四层板、4.25 V 输入、共用供电、80 mA 外部负载及每层 35 µm 铜。它与最初 5 V 独立输出的需求不同。外部负载、输入范围和系统电源架构需由使用方确认。6 项回读通过适用于本次设计和制造数据，未确认实物或生产放行。

- [可编辑原理图和网表](../output/composition-modules/quad-bus-study/standard/package/schematic.json)、[板源](../output/composition-modules/quad-bus-study/standard/package/design.json)、[装配图](../output/composition-modules/quad-bus-study/standard/package/assembly.svg)、[BOM](../output/composition-modules/quad-bus-study/standard/package/cam/BOM.csv)、[CAM 清单](../output/composition-modules/quad-bus-study/standard/package/cam/manifest.json)和[回执](../output/composition-modules/quad-bus-study/standard/package/receipt.json)绑定同一修订。
- 4 颗 ADS7866IDBVR 由 SPI1 驱动，片选依次为 PA4、PB0、PB1、PA1。RS-485 的 TX、RX、DIR 分别连接 PA2、PA3、PA8。CAN 由 PA12 和 PA11 连接，声明速率 500 kbit/s。共 68 件、44 网，全连通。独立程序从声明、器件引脚、原理图、铜图及钻孔回读连接。
- AI 日常简报列出产物、风险、下一步命令和独立复核 UNKNOWN。必须另读[独立结果](../output/composition-modules/quad-bus-study/standard/audit.json)才能看到 L2、几何、CAM、M09、M10、M11 的状态。归档简报中的工具输出目录是原始实验路径，复验命令见后文。

## 冻结程序，只改声明

使用[提速实验](composition-throughput.md)候选 `8028305b` 的程序及同一份库，[摘要](../output/composition-modules/quad-bus-study/freeze.json)在每次求解后复核。4.25 V 取自已有[电源压力输入](../output/composition-modules/contact-study/pressure/input.json)，88 × 52 mm 取自原[四路加 CAN 板框](../output/composition-process/assigned/input.json)。

原始 5 V、90 × 54 mm、外层 70 µm、独立输出时，ADC4、CS2、CS4、SCLK、SDATA 五网未连通。使用只读端口诊断对所有 24 种片选排列按三端最小生成树总长度排序。重试前三个不同的分配仍然失败。90 × 60 mm 原顺序只剩 CS4 开路，四次重排均未消除开路。PA1 方向控制、其他尺寸及不同供电也保留失败记录。[20 条受阻调用](../output/composition-modules/quad-bus-study/held.json)包含两次端口诊断，均未写制造文件。另有一次详细诊断，未计入简报成本。

[厚铜声明](../output/composition-modules/quad-bus-study/heavy/input.json)和[普通铜声明](../output/composition-modules/quad-bus-study/standard/input.json)仅 `brief.copper_um` 不同。加工规则、布局和铜图随选择一起变化。两份设计电热计算均含低温、高温各四种选通路径。

| 同一程序的两份设计 | 70/35/35/70 µm | 35/35/35/35 µm |
|---|---:|---:|
| 叠层记录 |37|35|
| 线宽和间距 µm |154 / 154|150 / 150|
| 线段 / 过孔 |606 / 127|600 / 120|
| 标称网格最高温升 K |22.264|28.515|
| 最热工况两种更细网格较大值 K |24.822|28.040|
| 最小阻焊桥 µm |82|100|
| 独立 M09 |[FAIL](../output/composition-modules/quad-bus-study/heavy/independent.json)|[PASS](../output/composition-modules/quad-bus-study/standard/independent.json)|
| 其他五项独立检查 |均 PASS|均 PASS|

外层增厚的方案温升较低，但 82 µm 阻焊桥比制造审核下限少 18 µm。VREF 上还有一处封闭铜腔待查。普通铜方案没有检测到这处铜腔，最小桥宽正好等于限值，按 30 K 限值和已算样本最大值只余 1.485 K。所有温升均为条件模型计算，独立回读检查工况与几何一致性。未在这两份声明上重算全部接触网格或工艺偏差，未建立网格收敛。主控驱动、参考负载、ADC 回冲及噪声、时序、启动、总线终端、EMC 和实物证据仍待验证。

## 第四路局部修改与回滚

在普通铜方案上，用同一程序打开正式回执对应的声明。从 IN4 网络自动选择双端器件，按已有局部搜索顺序，首个可接受的移动为 AJ4 向右 100 µm。沿用 3,000 次局部搜索预算。

[回放请求](../output/composition-modules/quad-bus-study/standard/edit/replay.json)与[编辑记录](../output/composition-modules/quad-bus-study/standard/transaction.json)绑定原修订 `18c68259` 和子修订 `34ad45b6`。局部布线耗时 27.007 ms，仅改变 IN4 和 GND，保留其余 42 条网。旧 600 段中保留 598 段，新增 4 段，过孔未移动。独立冷算从原始声明重建，与预览及提交核对板源、原理图、CAM 和回执。撤销后重新取得的设计和回执都与父版一致，过期提交和错误撤销被拒绝。

[子版独立检查](../output/composition-modules/quad-bus-study/standard/edited-independent.json)六项 PASS。其八个标称工况的最高温升为 28.515 K。子版更细网格为 UNKNOWN，父版细网格证据只属于父版。

编辑验证走 MCP 本机通道，共 21 次调用、237.57 秒，请求 8,837 B / 3,195 Token，回复 145,712 B / 59,755 Token，含打开、预览、提交、取证、拒绝与撤销。预览含复核 91.89 秒，匹配提交 1.28 秒，撤销 1.76 ms。另有一次 CLI 冷算 213.87 秒，请求 2,260 B / 833 Token，回复 888 B / 373 Token。整段含回放与检查共 456.21 秒。与构建及其他开发验证重叠，未测 MCP 峰值内存或 API 费用。

## 诊断与候选选择

原始 5 V 方案的[详细记录摘录](../output/composition-modules/quad-bus-study/diagnostic.json)显示，SPI1 的六次布局只有一次进入布线，SPI2 六次都在布局阶段用尽 1,200,000 次检查额度。若网格、分散条件、器件朝向都不变，在同一位置重复超预算的搜索没有收益。现在将该次重复尝试中保留的部分布局数减半。换网格或收到新朝向信息时恢复原宽度。每轮预算、重试次数、超时判据和工艺限制保持不变。

[仅改变布局重试的程序](../output/composition-modules/quad-bus-study/beam.json)在最初板框上把未连通数从 5 降到 3，在 90 × 60 mm 板框上仍有一条开路。两份方案仍被拦截。最短树总长和更小的搜索宽度都不能保证连通。

通用布局器原先用工艺库的 80 µm 检查开窗间距，直到整板编译才处理声明中更严的阻焊桥限制。现在在展开候选前检查封装内部间距，同时用同一限制筛选器件之间的距离。启用表面工艺复核的四层组合项目，两轮定位都预留普通工艺 M09 所需的 100 µm，沿用任何更严的原约束。该值来自[独立审查的普通板判据](../experiments/carrier_window_061.py)，未改变判据或改写供应商数据。测试覆盖 82 µm 在通用工艺下可用、声明 100 µm 时需提前拒绝，以及无效规则和过小预算。

### 最终构建复验

[最终程序](../output/composition-modules/quad-bus-study/current.json)的 SHA-256 为 `0ec054128682af4f0658a53a4d416effc1ed9c41a6c230ebc026db3e6af3f2bc`。同一库。原厚铜声明在布局规则收紧后有 DEBUG_SWDIO、SCLK、SDATA 三条网开路，程序已拦截出包。两次端口重排分别剩 GND 与 SDATA 两条网、SDATA 一条网。没有可用的厚铜交付，三次受阻结果和用于排序的端口查询都保留。普通铜版通过独立复核，重新生成与再次回放局部编辑时，父子两份各 26 个文件都与最初实验逐字节相同，包含回执。[冷算比较](../output/composition-modules/quad-bus-study/comparison.json)记录原修订、子修订和回执摘要。

[两份双路回归](../output/composition-modules/quad-bus-study/dual-regression.json)直接复用前轮选中方案的 `receipt.execution` 运行 `hardware_project`。两者均保留原修订，全部 25 个直接交付条目与旧版一致，六项独立复核通过。这里未重跑叠层搜索的附加压力工况，单独的 `stack.json` 不在这 25 项内。[原六个错误输入](../output/composition-modules/quad-bus-study/current-refusals.json)也继续拒绝。通用 Rust 代码含测试 +104 / −13，实验脚本 +136 / −5，未增加板型专用分支或库数据。Rust 全量 742 项通过，1 项忽略。格式及 Clippy 检查通过。

## 调用成本

表中 Token 均为 o200k_base。实验期间多项探索、编译和回归存在重叠，时间为各次客户端经过时间之和，不能用来计算提速。严格隔离的对照见[双路搜索](composition-throughput.md)。

| 类别 | 调用 | 秒 | 请求 B / Token | 回复 B / Token |
|---|---:|---:|---:|---:|
| 初次探索受阻，含 2 次端口诊断 |20|413.79|40174 / 14454|14571 / 4471|
| 厚铜简报 |1|213.15|2006 / 725|1717 / 549|
| 普通铜简报 |1|95.15|2006 / 725|1713 / 548|
| 详细布局诊断 |1|18.20|2016 / 724|449952 / 177422|
| 缩减重复搜索宽度的两次重试 |2|84.22|4004 / 1440|1287 / 369|
| [声明反例](../output/composition-modules/quad-bus-study/refusals.json) |6|0.09|12040 / 4347|1013 / 229|

厚铜与普通铜独立回读分别耗时 15.75 和 6.90 秒，未计入日常简报。声明反例覆盖重复片选、漏选、地网错误、库版本不可用、注入走线和采集组供电冲突。拒绝结果不产生制造文件。

最终构建的四路设计及诊断共 5 次，365.07 秒，请求 10,093 B / 3,647 Token，回复 4,744 B / 1,533 Token。另有一次局部冷算回放 97.59 秒，请求 2,260 B / 833 Token，回复 888 B / 373 Token。两份双路回归分别用时 117.09 和 54.71 秒，具体开销见双路回归记录。

## 复验

沿用[构建和本地 Python 环境](composition-throughput.md)。以下命令在仓库根目录执行。首条无需重算，核对两包的全部回执条目、声明差异、母板制造数据和编辑冷算记录。再用当前构建运行两条声明与冷算时，输出到新目录，核对程序和库摘要。要重现最初的厚铜失败包，使用 `8028305b` 对应的程序。

```powershell
$lab = 'output/composition-modules/quad-bus-study'
$exe = 'target/composition/release/aieda.exe'
python -B -c "from pathlib import Path; import composition as api, module_contacts as c; print(c.verify_pair(Path('output/composition-modules/quad-bus-study'),api))"
& $exe hdi "$lab/standard/input.json" --out build/repeat-standard
python -B experiments/composition.py --audit build/repeat-standard
& $exe hdi "$lab/heavy/input.json" --out build/repeat-heavy
& $exe hdi "$lab/standard/edit/replay.json" --out build/repeat-edit
```

只有实际生成包时才能对该版运行独立审核。不同程序改变父版修订时，带旧修订的编辑请求应拒绝。实验使用原层级硬件模块、器件数据、布线、制板与独立回读流程。公开 L3 仍为 6/10，定向待复验 0，冻结题中完整修改回滚证据仍为 2 块。USB、BGA、综合板缺证和 DDR 未连通记录保留，盲题封存。本实验不计入公开题、L4、实物、认证或正式 Windows 发布。

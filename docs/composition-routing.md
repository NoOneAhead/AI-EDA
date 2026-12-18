# 四层组合电路的布线、制造与温升复验

[公开验收](validation-071.md)维持 L3 6/10，待正式复验 0，完整修改及回滚证据 2 块。L1、L2 各 9/10，L4 为 0/10，未分级 0。原合同 UNKNOWN 6、FAIL 3、UNSUPPORTED 1。本文为[四路双总线实验](composition-quad-bus.md)的开发复验，不碰盲题或历史计分。USB 定位柱配合、BGA 工艺公差、综合板叠层和混装证据仍缺，DDR 未连通。板厂放行、实物、认证和电气合格均无结论。

**最新结果**见[原始 5 V 声明的再复验](#原始-5-v-声明的再复验)。以下两轮记录保留了修复前的失败。

## 同一程序的六次结构声明

[程序 B 和库的 SHA-256](../output/composition-modules/routing-study/freeze.json)锁定 Windows 开发构建和 344 个库文件。沿用 `hardware_project`，两组均为 MCU、ADC、RS-485、CAN 和 80 mA 外部负载。4.25 V 为 88 × 52 mm 共用供电，5 V 为原始 90 × 54 mm 独立输出。每组内只增减第二个采集模块和对应片选。首两项只改 `brief.copper_um`。70 µm 表示外层 70、内层 35，35 µm 表示四层均 35。每轮最多用 8 个逻辑核、8192 MiB、1800 秒和零手工修线。两种铜厚的工艺、摆放和走线一起变化，温升差只适用于这两套成品设计。

| 设计与独立复核 | 铜 µm | 修订 | 件 / 网 | 线段 / 过孔 | 标称 / 较细网格最高 K | M09 |
|---|---:|---|---:|---:|---:|---|
| [4.25 V 四路](../output/composition-modules/routing-study/heavy/audit.json) |70|3221d6f5|68 / 44|641 / 129|22.038 / 24.626|PASS|
| [4.25 V 四路](../output/composition-modules/routing-study/standard/audit.json) |35|08ec9e2c|68 / 44|603 / 115|24.490 / 27.248|PASS|
| [4.25 V 双路](../output/composition-modules/routing-study/dual/audit.json) |70|17e2bb2e|54 / 36|434 / 93|26.300 / 26.323|PASS|
| [双路交换片选](../output/composition-modules/routing-study/dual_remap/audit.json) |70|1a1bf4ee|54 / 36|436 / 93|26.304 / 26.365|PASS|
| [5 V 双路](../output/composition-modules/routing-study/dual5/audit.json) |70|a51d4454|58 / 37|465 / 106|24.066 / 27.947|PASS|
| [5 V 四路](../output/composition-modules/routing-study/quad5/audit.json) |70|d8181d2c|72 / 45|675 / 131|28.358 / 32.149|UNKNOWN|

六份母板同修订的独立 L2、几何、CAM、M10、M11 均通过。4.25 V 厚铜板最小阻焊桥 100 µm，无工艺余量。其[可编辑原理图](../output/composition-modules/routing-study/heavy/package/schematic.json)、[板源及网表](../output/composition-modules/routing-study/heavy/package/design.json)、[装配](../output/composition-modules/routing-study/heavy/package/assembly.svg)、[BOM](../output/composition-modules/routing-study/heavy/package/cam/BOM.csv)、[制造清单](../output/composition-modules/routing-study/heavy/package/cam/manifest.json)由[回执](../output/composition-modules/routing-study/heavy/package/receipt.json)绑定。另有[双路板](../output/composition-modules/routing-study/dual/package/receipt.json)和[原始 5 V 四路板](../output/composition-modules/routing-study/quad5/package/receipt.json)。日常简报中的独立复核仍为 UNKNOWN，简报之外的审核见对应 audit.json 和 independent.json。

### 断点与算法

1. [基线](../output/composition-modules/quad-bus-study/current.json)的 shared88_52/try1 在 SDATA 首段用完该网 32,000 次展开，后面三段额度为零。先前只保留首个同开路数的交换。现以剩余开路网络包含的引脚总数排序，平局保留原顺序。仍只处理一到两条普通信号网，冻结其余铜图，保留 96 次局部试验和每次 350,000 次展开的限额。首个候选剩 SCLK 五端，实际选择剩 CS1 三端，再局部重算两网完成连通。局部试验从 61 次、3,103,062 展开降到 40 次、1,998,481 展开。[程序 A](../output/composition-modules/routing-study/before/freeze.json)仅含这项算法变化。A 与 B 的两块四路 4.25 V 板和 5 V 双路板分别逐条目及回执相同。
2. 程序 A 的[双路](../output/composition-modules/routing-study/before/dual/independent.json)和[交换片选](../output/composition-modules/routing-study/before/dual_remap/independent.json)各有 64 µm 同网铜缝。程序 B 在已有单段偏移失败后，复用相邻走线、固定端点和折线路径搜索，只动局部转角，仍共享 384 次试算。两份独立 M09 均从 UNKNOWN 变成 PASS。
3. 程序 A 的[原始 5 V 四路声明](../output/composition-modules/routing-study/before/quad5/build.json)剩 5 网开路，[交换片选](../output/composition-modules/routing-study/before/quad5_remap/build.json)剩 4 网。程序 B 将首次布局超预算后的分散重试也纳入候选缩减。原始声明第 2 次放置保留 2 个候选，150 µm 步距，13 次局部交换后全通。独立审核发现复位线上约 158 µm² 的封闭空腔，M09 为 UNKNOWN。温升在 360 µm 网格超过 30 K，明确 FAIL。以上均未改器件坐标、指定路径或加入按板名选择的逻辑。

### 电热与编辑证据

从 CAM 和钻孔重建薄板导热网络，沿用内核提供的焦耳热分布，独立求解温度场。未重算电气损耗。除交换片选外的五板复算了标称最热工况的两张细网格中温升较高的一张。[外层 70](../output/composition-modules/routing-study/heavy/reference.json)和[全 35](../output/composition-modules/routing-study/standard/reference.json)的 250 µm 网格独立峰值为 24.626 和 27.248 K。[5 V 四路](../output/composition-modules/routing-study/quad5/reference.json)的 360 µm 网格为 32.149 K，加密铜覆盖率积分后为 32.512 K。没有证明网格收敛，也未排除其他工况、负载或工艺偏差更差。供电、主控驱动、基准、ADC 噪声和回冲、总线终端、时序、启动及 EMC 仍需单独核实。

| 同一程序内的编辑 | 原修订 → 子修订 | 保留网 / 原线段 | 局部 ms | 冷算秒 | 子版 M09 / M10 / M11 |
|---|---|---:|---:|---:|---|
| [A 四路厚铜](../output/composition-modules/routing-study/before/heavy/transaction.json) |3221d6f5 → 943afe70|42 / 639|8.026|146.340|PASS / PASS / PASS|
| [B 原始 5 V](../output/composition-modules/routing-study/quad5/transaction.json) |d8181d2c → d4faf40c|43 / 673|16.679|206.122|UNKNOWN / PASS / PASS|

由 IN4 查找可移器件并预演，AJ4 沿 x 平移 100 µm，仅 IN4 和 GND 改变，各保留除 2 段之外的所有旧走线、新增 4 段，过孔未移动。冷算复现子版，撤销恢复母版。子版没有继承母版的热网格判定。每次构建另测[六项拒绝反例](../output/composition-modules/routing-study/rejected.json)，涵盖片选冲突、遗漏、地网、库版本、注入走线和供电冲突，均不写包。

## 调用成本与复验

同一份 4.25 V 四路厚铜声明每次简报输入 2,006 B / 725 Token。旧程序单次 69.948 秒、输出 534 B / 143 Token，提前在开路处返回。A 用 70.142 秒、输出 1,714 B / 546 Token，完成全链路。B 在并发验证中为 185.654 秒、输出 1,716 B / 546 Token。成本按本机 o200k_base 记录，部分任务有重叠，不从并发时长推断性能。另一次旧程序详细断点复现耗时 59.668 秒，输入 2,020 B / 729 Token，输出 898,444 B / 350,546 Token。

| 批次 | 次数 | 累计秒 | 输入 B / Token | 输出 B / Token |
|---|---:|---:|---:|---:|
| A 工程简报含两次失败 |7|480.719|13,343 / 4,783|10,189 / 3,243|
| B 工程简报 |6|884.254|11,341 / 4,063|10,724 / 3,452|
| A / B 各自反例 |各 6|0.371 / 0.365|各 12,040 / 4,347|各 1,013 / 229|
| A 编辑 MCP 验收 |21|161.673|8,837 / 3,215|147,229 / 60,552|
| B 编辑 MCP 验收 |21|226.814|8,829 / 3,251|150,050 / 62,164|
| A 编辑冷算 CLI |1|146.340|2,260 / 835|888 / 363|
| B 编辑冷算 CLI |1|206.122|2,256 / 834|888 / 355|
| B 热复算专用焦耳热图 |5|277.856|521,014 / 207,145|16,057,851 / 9,476,611|

B 的独立工程审核共 35.270 秒，热网络独立求解另计 143.554 秒，详细焦耳热图只在本地验收时读取，不返回日常简报。硬件造价未测。预算、累计用时及详细输入输出均按实验区分。两轮复用了层级 IR、器件库、原有局部搜索、表面检查和审计器。A 与 B 合计通用 Rust 含测试 +204 / −33，忽略纯缩进后 +180 / −9，实验脚本 +97 / −3。专用板型分支 0。

在仓库根目录使用[现有 Python 和构建环境](composition-throughput.md)。归档简报保留运行时输出路径。第一条命令按归档文件验证声明差异、交换次序、预算、同修订独立检查和编辑回放。后续命令用当前构建在新目录重算，须记录实际可执行文件和库摘要。

```powershell
python -B -c "from pathlib import Path; import composition as api, module_contacts as c; p=Path('output/composition-modules/routing-study'); print([c.verify_routing(t,api)==api.read(t/'proof.json') for t in (p/'before',p)])"
$exe = 'target/composition/release/aieda.exe'
$lab = 'output/composition-modules/routing-study'
& $exe hdi "$lab/quad5/input.json" --out build/route-quad-repeat
python -B experiments/composition.py --audit build/route-quad-repeat
& $exe hdi "$lab/dual/input.json" --out build/route-dual-repeat
python -B experiments/composition.py --audit build/route-dual-repeat
```

重算之前保留原修订。更换程序后父版改变时应重新开启编辑事务。沿用 `module_contacts.project_try`、`composition.transaction` 和 `module_heat.crosscheck`，按报告中各版的网格设置复验。先通过 `cargo fmt --all --check` 和 Clippy 全目标检查，B 完整 Rust 测试通过 745 项、忽略 1 项。开发实验保持在功能分支，不创建正式版本或 Windows 安装包。

## 原始 5 V 声明的再复验

[程序 C](../output/composition-modules/routing-study/recovery/freeze.json)沿用相同的 344 份库 JSON。保持 5 V、独立输出、80 mA、90 × 54 mm、70/35/35/70 µm 和原片选不变。使用[同一输入](../output/composition-modules/routing-study/recovery/quad5/input.json)，器件、位置、原理图和 8 个供电工况均不变。新母版 **4467300b** 有 72 件、45 网、678 段走线、132 个过孔。旧母版 d8181d2c 的 M09 缺证和温升 FAIL 保留。

- 交付物含[可编辑原理图](../output/composition-modules/routing-study/recovery/quad5/package/schematic.json)、[板源与网表](../output/composition-modules/routing-study/recovery/quad5/package/design.json)、[装配图](../output/composition-modules/routing-study/recovery/quad5/package/assembly.svg)、[BOM](../output/composition-modules/routing-study/recovery/quad5/package/cam/BOM.csv)、[CAM 清单](../output/composition-modules/routing-study/recovery/quad5/package/cam/manifest.json)和[回执](../output/composition-modules/routing-study/recovery/quad5/package/receipt.json)。[日常简报](../output/composition-modules/routing-study/recovery/quad5/build.json)给出 review_only、风险、工况与下一步。独立结果单独读取。
- [独立审核](../output/composition-modules/routing-study/recovery/quad5/independent.json)的 L2、几何、CAM、M09、M10、M11 均通过。复位线的圆形过孔焊盘与走线直边相交，斜线圆头围出狭窄空腔。新算法在圆与直边的交点附近寻找种子，复用已有带访问上限的连通域检查和局部偏移。旋转、镜像、封闭与开放反例进入单元测试。该检查仍可能漏检，保留独立回读。线宽、铜距、板边和阻焊桥的声明余量均为零，焊环余量 2 µm。
- [温升修复记录](../output/composition-modules/routing-study/recovery/quad5/package/source.json)保留改铜前已插入探点的失败网格。标称 28.358 K，360 µm 网格 32.149 K。现在已收敛的细网格超限也会触发原有散热搜索，复用最多 3 次试验。失败时保留旧板和失败证据。采用前须重新插入探点并核对全部标称工况，再核对最热工况的两个细网格。若最热工况改变，还要重试原超温工况。
- 本例首次试验即被采用。探点前，在 U1 接地端增加一个过孔后，热点从 32.149 降至 31.345 K，仍超限。随后加宽 VIN 11 段、VCC 5 段、GND 4 段，保留 1,600 µm 的声明上限。插入探点后标称最热 24.515 K。该工况 [300 µm](../output/composition-modules/routing-study/recovery/quad5/reference.json) 和 [360 µm](../output/composition-modules/routing-study/recovery/quad5/other_grid.json) 的独立热解为 25.697 和 25.204 K。热点位置一致，铜覆盖率积分加密后分别为 25.677 和 25.057 K。采用相同发热输入，未独立验证电气损耗或证明网格收敛。
- [三份同程序回归](../output/composition-modules/routing-study/recovery/controls.json)重算 5 V 双路、4.25 V 双路和 4.25 V 四路厚铜板，分别与 B 的母版 a51d4454、17e2bb2e、3221d6f5 逐文件和回执字节一致。四块板均完成独立回读。[六个错误声明](../output/composition-modules/routing-study/recovery/rejected.json)全部被拒绝，另测缺失网格、替换铜图摘要、错误工况、伪造峰值、删除原始失败、错误标称值和修改复算结果。

### 新母版验证与开销

[完整 16 次重算](../output/composition-modules/routing-study/recovery/quad5/corners.json)覆盖两个供电角点、四种选通和两种网格，全部满足模型限值。最高温升 25.697 K，距 30 K 限值 4.303 K。16 次为原生冷算，独立热解只覆盖上述最热通道的两张网格。未对其他边界条件、接触模型或实际装配建立温升上界。

[AJ4 局部事务](../output/composition-modules/routing-study/recovery/quad5/transaction.json)按 IN4 选择，沿 x 平移 100 µm，16.162 ms 完成几何修改，得到子版 85479d5f。仅 IN4 和 GND 改变，保留 43 网和 676 段旧走线，新增 4 段，过孔未移动。独立进程冷算 249.132 秒，重放一致，撤销恢复母版设计和回执。[子版独立回读](../output/composition-modules/routing-study/recovery/quad5/edited-independent.json)的 M09、M10、M11 通过。母版的全部热网格结论不移给子版。

| C 数据 | 次数 | 累计秒 | 输入 B / Token | 输出 B / Token |
|---|---:|---:|---:|---:|
| 原始 5 V 四路简报 |1|166.402|2,002 / 720|1,999 / 653|
| 三份对照板简报 |3|392.324|5,557 / 1,986|5,428 / 1,737|
| 拒绝声明 |6|0.505|12,040 / 4,347|1,013 / 229|
| 工况全量复算 |16|358.326|1,891,744 / 754,016|87,737 / 33,582|
| 独立热解所需焦耳热图 |2|56.776|236,506 / 94,264|4,737,015 / 2,793,478|
| 编辑 MCP 验收 |21|269.564|8,829 / 3,231|150,515 / 62,451|
| 子版冷算 CLI |1|249.132|2,256 / 832|888 / 357|

同一 5 V 四路输入由 B 的 64.471 秒、输出 609 Token 增至 C 的 166.402 秒、653 Token。C 增加了整套散热候选计算、探点和全部工况复核，两次都有其他作业重叠。独立母版审核另计 4.364 秒。程序 C 通用 Rust 含测试 +182 / −5，复验脚本 +146，板型特例 0。复用原表面检查、热修复、网格计算、同版回读与编辑事务。格式检查及 Clippy 全目标通过，Rust 747 项通过、忽略 1 项。

复验[完整证据](../output/composition-modules/routing-study/recovery/proof.json)时，第一条命令检查归档中的制造回读、旧失败、两张热图、16 项输入摘要、拒绝记录和编辑谱系。其余命令分别冷算母版和子版。使用与程序 C 不同的可执行文件时先记录摘要并核对父版修订。

```powershell
python -B -c "from pathlib import Path; import composition as api, module_contacts as c; r=Path('output/composition-modules/routing-study/recovery'); assert c.verify_cooling(r,api)==api.read(r/'proof.json')"
$exe = 'target/composition/release/aieda.exe'
$case = 'output/composition-modules/routing-study/recovery/quad5'
& $exe hdi "$case/input.json" --out build/repeat-cooling
python -B experiments/composition.py --audit build/repeat-cooling
& $exe hdi "$case/edit/replay.json" --out build/repeat-cooling-edit
```

## 后续研发顺序

[总线实验与后续计划](bus-routing.md)记录了第 11 题的配长调整、分层取舍和开路复核。

1. 对公开 USB 板先按真实插座包络、允许板厚、阻焊桥和压合资料共同筛选。现有无柱选项有 0.80 mm 板厚限制，旧器件记录也未通过当前阻焊窗口。新增有来源的兼容选项后，在同一修订复核两种插向、装配及测试可达性，保留原电热失败。不能补齐资料时维持 UNKNOWN。
2. BGA 先核对可追溯的内层残铜要求、孔位、孔镀层和阻焊套准。综合板并行补齐八层压合及混装配合。只在同一最终修订通过独立制造与设计复核后计入 L3。
3. DDR 单独验证拥塞下的成对走线、引出与配长。普通信号的局部交换继续排除锁定网和耦合线。保留原 110 网分母以及未连通、未量测项。
4. 优先减少冷算中重复的几何和工况构建。用相同声明、相同并发度和同一台机器比较时间、内存、输入输出和一致性。完整 Windows 门槛、正式十题和发布记录另计。

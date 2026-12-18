# 四层组合电路的布线、制造与温升复验

[公开验收](validation-071.md)维持 L3 6/10，待正式复验 0，完整修改及回滚证据 2 块。L1、L2 各 9/10，L4 为 0/10，未分级 0。原合同 UNKNOWN 6、FAIL 3、UNSUPPORTED 1。本文为[四路双总线实验](composition-quad-bus.md)的开发复验，不碰盲题或历史计分。USB 定位柱配合、BGA 工艺公差、综合板叠层和混装证据仍缺，DDR 未连通。板厂放行、实物、认证和电气合格均无结论。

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

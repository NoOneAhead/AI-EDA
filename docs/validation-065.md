# v0.65.0 离线复验与接口成本

公开十题中，5 题正式达到 L3。八层 BGA 与六层三相首次独立达到 L2。上版达到 L3 的 5 项均保留，USB 仍为 L2，未分级由 4 题降至 2 题。下一版有 1 个独立开发修订达到定向 L3，需在同一版重新验收。这里的制图和制造数据成绩均不表示投产、实测、电气或协议合格。

## 同一修订逐题结果

[冻结需求](../examples/acceptance/public.json) · [分级口径](acceptance-stages-060.md) · [完整合同](acceptance-v1.md) · [分母与状态](../output/v0.65.0/current_public.json) · [重建说明](project-065.md)

|原题与证据|L1 设计|L2 连通|L3 制造数据|L4 整板离线|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.65.0/project65/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.65.0/project65/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.65.0/project65/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|[4 多路 DC-DC](../output/v0.65.0/project65/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.65.0/project65/peers/5/contract.json)|PASS|PASS|UNKNOWN|UNSUPPORTED|UNSUPPORTED|
|[6 CAN 与 RS-485](../output/v0.65.0/project65/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[9 高密度 BGA 数字](../output/v0.65.0/project65/peers/9/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|11 高速存储|未分级|未分级|未分级|未分级|FAIL|
|[12 三相功率](../output/v0.65.0/project65/peers/12/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|15 高密度综合|未分级|未分级|未分级|未分级|FAIL|
|累计通过|8/10|8/10|5/10|0/10|0/10|

原题初始简报与本轮整板判断分别保留。第 12 题的整板状态为 UNKNOWN，原先简报的 FAIL 和条件试验失败没有被抹去。当前完整合同共有 2 项 FAIL、6 项 UNKNOWN、2 项 UNSUPPORTED。5 道独立封存题保持封存。

## 发布门槛的两次拦截

首轮候选在 Windows 运行 2,970.739 秒后退出 1。第 4 题的重开反例用库里有真实来源的电阻替换电感，再同步更新来源摘要。内核拒绝了请求，却返回缺失电感值的模型错误。工程重开要求先报告器件与连接不匹配。调整顺序后先检查支路所需物理量，仍按原规则验证数值。

[首轮失败与同一输入重放](../output/v0.65.0/independent/rejection.json)保留失败程序摘要、错误类别、原始反例和修复后的结果。两份独立 Windows 构建均复验 30 项。16 项保留上游阻断，14 项拒绝，只有 3 项伪造匹配摘要的拒绝类别发生变化。原验证脚本未改，完整发布门槛从新目录重跑。

[第二轮环境变化](../output/v0.65.0/independent/runtime-drift.json)记录另一次拒绝。Windows 运行 3,795.458 秒后，应用及验收输入摘要未变，系统 Python 期间多出三个无关分发包。去掉这三项做诊断即可复现原依赖摘要，但只用于定位原因。最终在[独立验证环境](../output/v0.65.0/independent/python.json)重跑全部 Windows 验收，保留本轮已验证的 Rust 程序和测试日志，逐文件核对。两个中止批次均未用于正式分级。隔离重跑与第二轮逐项对照，8 个工程首次冷启动的 [203 个交付文件](../output/v0.65.0/independent/isolated-replay.json)逐字节一致，各项 M 状态也一致。

## 八层 BGA 与六层三相板

两个工程都由原始需求自动构建。首次路由、几何变更和未解决项分别见[开发记录](../output/v0.65.0/independent/development.json)。下表使用正式 Windows 包中的最终修订，程序、板键、铜图、封装、原理图、探点与制造文件分别绑定。所有工艺裕量以 µm 计。反例各列独立，可能针对同一缺陷，不作累计通过率。

|工程|元件 / 网络 / 端子 / NC|走线过孔 / 电源探点|原理图页 / CAM 文件|来源 / ERC 反例|制造内置 / 附加反例|工程 / 重开反例|
|---|---|---|---|---|---|---|
|[9](../output/v0.65.0/project65/peers/9)|38 / 38 / 246 / 84|162 / 5|4 / 18|72 / 16|24 / 31|20 / 5|
|[12](../output/v0.65.0/project65/peers/12)|96 / 58 / 332 / 13|284 / 4|6 / 16|26 / 16|22 / 33|20 / 5|

### 第 9 题

[最终铜版 613bc711](../output/v0.65.0/project65/peers/9/manufacturing.json)使用 144 球控制器。引擎按球距、阻焊开窗、异网铜净距、成品孔和孔环筛选贯孔。采用 240 / 200 / 420 的刀径、成品孔和盘径，线宽 120，净距 140。弯折接入沿用同一次探测预算，保留直线失败。开发中同网开缝从 2 处降到 0，封闭空隙由 1 处降到 0。套准和线宽上偏叠加的局部余量从 −17.8 变为 +2.2。

仍缺五类板厂证据。分别涉及 1 oz 内层线宽与间距、内层剩铜比例、阻焊桥与盖孔、孔壁与位置偏差、含孔焊盘规则是否涵盖普通导通孔。按后者作额外筛查时，42 对孔盘落入风险区。线宽下偏时差 4，不能据名义图形合格推断加工良率。

### 第 12 题

[最终铜版 016aaf4a](../output/v0.65.0/project65/peers/12/manufacturing.json)保留两条原来没有顶层直连的供电支路记录。算法只补缺口，复用 850 µm 已有铜段。以前的 12 项钢网压力失败、8 条同网开缝、2 处封闭空隙及探点附近孔距不足均保留在开发记录中。新钢网按器件图纸与工艺参数重建，单边损失 10、钢片厚 110 时的最小开口面积比约为 0.664。板上修复完成后重新解析铜层、钻孔和测试端口。同一铜版早期回放还发现了搜索计时混入设计内容的错误，现将运行时间与设计身份分开。

M09 缺少与该六层板一致的压合资料。[电路工况](../output/v0.65.0/project65/peers/12/electrical.json)中有 33 项条件试验，12 项 FAIL、6 项 UNKNOWN、15 项条件通过。保护动作阈值约 5.255 至 6.546 A，与 ±6 A 测量范围重叠，欠压恢复角点仍存在约 −0.092 V 裕量。保留原始硬件简报失败。制造数据的独立核对不能消除这些故障。

### 工艺压力反例

两题的名义工艺窗口都没有获得 PASS。额外压力下的负值全部列出，原始约束、厂商资料适用条件和假设压力见各题 M09。压力数据没有用来改写原题的门槛。

- 第 9 题的负裕量为 `retained_tool_ring_um` -83.211、`retained_bore_ring_um` -63.711、`finished_um` -76.000、`drill_foreign_um` -18.211、`pad_with_hole_different_net_um` -120.000、`plated_bore_um` -75.000、`low_trace_um` -4.000、`compensated_tool_ring_um` -41.400。
- 第 12 题的负裕量为 `retained_tool_ring_um` -43.211、`retained_bore_ring_um` -23.711、`finished_um` -26.000。

## 复用范围

两类新板都用同一编辑工程、回执、CLI、MCP、原理图绘制、探点、制造文件、独立回读和分级路径。按相对 v0.64.0 的 Rust 文件归属计，本次涉及 22 个文件。BGA 和三相的拓扑、料号来源及装配约束各有 2 个板族文件。其余 18 个文件覆盖通用装配、封装与钢网、局部走线、探点、物理模型、器件支路校验及整板交付。文件归属不证明每个函数都已在不同板上复用。

对上版已有的 6 个整板工程，按相对路径和文件摘要对比首次冷启动包。

- 第 1 题逐文件相同。
- 第 2 题逐文件相同。
- 第 3 题逐文件相同。
- 第 4 题逐文件相同。
- 第 5 题逐文件相同。
- 第 6 题逐文件相同。

## 两次独立冷启动

|题号|修订前八位|两次墙钟 s|两次进程峰值 B|每次文件数|
|---|---|---:|---:|---:|
|[1](../output/v0.65.0/project65/peers/1/cold/cold.json)|`ea355ca9`|4.874 / 4.707|25,210,880 / 24,842,240|22|
|[2](../output/v0.65.0/project65/cold/cold.json)|`85b73d59`|337.534 / 231.574|139,112,448 / 144,433,152|25|
|[3](../output/v0.65.0/project65/peers/3/cold/cold.json)|`b7c339cf`|1.880 / 1.961|51,712,000 / 51,580,928|24|
|[4](../output/v0.65.0/project65/peers/4/cold/cold.json)|`ad04948d`|0.260 / 0.256|18,579,456 / 18,313,216|24|
|[5](../output/v0.65.0/project65/peers/5/cold/cold.json)|`e2d924ec`|35.687 / 36.313|65,130,496 / 65,622,016|24|
|[6](../output/v0.65.0/project65/peers/6/cold/cold.json)|`ff205d64`|41.170 / 39.086|100,220,928 / 100,306,944|24|
|[9](../output/v0.65.0/project65/peers/9/cold/cold.json)|`613bc711`|7.767 / 7.608|111,820,800 / 112,046,080|30|
|[12](../output/v0.65.0/project65/peers/12/cold/cold.json)|`016aaf4a`|0.803 / 0.799|50,630,656 / 50,462,720|30|

## 默认与详细调用

原有硬件简报 MCP 共 10 次，请求和响应分别为 4316 / 12604 B、1447 / 4148 Token。总耗时 74.80174 秒。下表单列各项整板操作的累计值。Token 采用 o200k_base。

|题号|操作|调用次数|请求/响应 B|输入/输出 Token|耗时 s|
|---|---|---:|---:|---:|---:|
|1|默认整板 CLI|1|908 / 824|312 / 310|4.44987|
|1|详细验收 CLI|2|1844 / 11430|632 / 4770|9.58120|
|1|默认整板 MCP|1|1020 / 1264|345 / 455|4.88066|
|1|读取回执与 BOM|2|683 / 7768|276 / 3382|0.00037|
|1|错误读取被拒|1|320 / 278|129 / 70|0.00011|
|1|修改审计 MCP|25|7499 / 306252|2687 / 127459|5.65586|
|1|修改冷算 CLI|1|1175 / 654|429 / 247|4.81930|
|2|默认整板 CLI|1|920 / 1518|302 / 473|139.08816|
|2|详细验收 CLI|2|1868 / 430330|612 / 161500|569.10857|
|2|默认整板 MCP|1|1032 / 2020|335 / 618|139.56295|
|2|读取回执与 BOM|8|2763 / 284930|1056 / 116893|0.00236|
|2|错误读取被拒|1|320 / 278|123 / 70|0.00010|
|2|修改审计 MCP|29|8677 / 1278029|3096 / 498096|234.12750|
|2|修改冷算 CLI|1|1188 / 651|419 / 262|232.90454|
|3|默认整板 CLI|1|837 / 810|279 / 298|1.85676|
|3|详细验收 CLI|2|1702 / 12676|566 / 5052|3.84119|
|3|默认整板 MCP|1|949 / 1250|312 / 448|1.67609|
|3|读取回执与 BOM|2|683 / 9018|286 / 3898|0.00044|
|3|错误读取被拒|1|320 / 278|134 / 70|0.00011|
|4|默认整板 CLI|1|869 / 990|289 / 331|0.29293|
|4|详细验收 CLI|2|1766 / 13034|586 / 5266|0.51600|
|4|默认整板 MCP|1|981 / 1443|322 / 478|0.24222|
|4|读取回执与 BOM|2|683 / 8636|264 / 3727|0.00048|
|4|错误读取被拒|1|320 / 278|123 / 70|0.00012|
|5|默认整板 CLI|1|846 / 754|283 / 289|29.99545|
|5|详细验收 CLI|2|1720 / 22648|574 / 8646|72.00039|
|5|默认整板 MCP|1|958 / 1189|316 / 431|28.81178|
|5|读取回执与 BOM|2|683 / 14332|274 / 6007|0.00030|
|5|错误读取被拒|1|320 / 278|128 / 70|0.00014|
|6|默认整板 CLI|1|861 / 1120|282 / 370|26.29632|
|6|详细验收 CLI|2|1750 / 43160|572 / 16498|80.25586|
|6|默认整板 MCP|1|973 / 1583|315 / 524|25.32659|
|6|读取回执与 BOM|2|683 / 27672|276 / 11468|0.00043|
|6|错误读取被拒|1|320 / 278|129 / 70|0.00017|
|9|默认整板 CLI|1|879 / 1042|290 / 362|7.33305|
|9|详细验收 CLI|2|1786 / 13270|588 / 5460|15.37485|
|9|默认整板 MCP|1|991 / 1500|323 / 508|6.93780|
|9|读取回执与 BOM|2|683 / 9067|260 / 4023|0.00033|
|9|错误读取被拒|1|320 / 278|121 / 70|0.00011|
|12|默认整板 CLI|1|915 / 1083|302 / 368|0.82487|
|12|详细验收 CLI|2|1858 / 14828|612 / 6096|1.60186|
|12|默认整板 MCP|1|1027 / 1544|335 / 521|0.75213|
|12|读取回执与 BOM|2|683 / 11398|276 / 5225|0.00027|
|12|错误读取被拒|1|320 / 278|129 / 70|0.00011|

- 第 1 题默认 CLI 每次的响应字节较详细调用均值减少 85.58%，输出 Token 减少 87.00%。上版同题默认 CLI 的响应为 824 B、310 Token，耗时 4.37248 秒。
- 第 2 题默认 CLI 每次的响应字节较详细调用均值减少 99.29%，输出 Token 减少 99.41%。上版同题默认 CLI 的响应为 1518 B、473 Token，耗时 152.26123 秒。
- 第 3 题默认 CLI 每次的响应字节较详细调用均值减少 87.22%，输出 Token 减少 88.20%。上版同题默认 CLI 的响应为 810 B、298 Token，耗时 1.68693 秒。
- 第 4 题默认 CLI 每次的响应字节较详细调用均值减少 84.81%，输出 Token 减少 87.43%。上版同题默认 CLI 的响应为 990 B、331 Token，耗时 0.23779 秒。
- 第 5 题默认 CLI 每次的响应字节较详细调用均值减少 93.34%，输出 Token 减少 93.31%。上版同题默认 CLI 的响应为 754 B、289 Token，耗时 28.69097 秒。
- 第 6 题默认 CLI 每次的响应字节较详细调用均值减少 94.81%，输出 Token 减少 95.51%。上版同题默认 CLI 的响应为 1120 B、370 Token，耗时 23.65045 秒。
- 第 9 题默认 CLI 每次的响应字节较详细调用均值减少 84.30%，输出 Token 减少 86.74%。上版未测同题整板调用。
- 第 12 题默认 CLI 每次的响应字节较详细调用均值减少 85.39%，输出 Token 减少 87.93%。上版未测同题整板调用。

## 发布验证用时

[分组运行](../output/v0.65.0/release_schedule.json)从开始到最后一组结束共 2911.882 秒，上轮为 2947.399 秒。相对上轮缩短 1.21%。本轮新增第 9、12 题，两轮工作量不相同。两档 35 板均为 6,220/6,220 网连通。[完整证据清单](../output/v0.65.0/validation.json)独立绑定各工程和探针反例。

[verify 整体测量](../output/v0.65.0/independent/peak.json)包括以上各组、最终交叉复核及环境和证据摘要，耗时 3433.275 秒。约每秒采样一次，同时在场进程最多 36 个，工作集总和峰值 4,024,729,600 B，主机可用内存最低 12,672,675,840 B。采样可能遗漏瞬时峰值，也可能重复计入共享页。该数字与按单次工程单独测量的预算分列。编译、另行复核、归档和便携包验证另计。仅完整验收已超过 30 分钟，未达到 15 至 30 分钟迭代目标。

|验证组|相对开始 s|用时 s|逻辑核范围|
|---|---:|---:|---|
|primary|0.021|2911.840|0–7|
|history|0.021|947.470|8–15|
|features|0.021|1199.092|8–15|
|delivery|0.022|913.545|8–15|
|matrices|947.491|1022.571|8–15|
|precision|947.491|796.413|8–15|
|ports|1199.114|58.185|8–15|
|legacy_field|1257.299|512.745|8–15|
|peers|1970.064|568.385|8–15|

## 同机对照与代价

两档预算各以相同 35 板跑 3 轮，每板每轮一对调用。210 对几何摘要一致。下表用每轮 35 板总和的中位数，内存列取单次最大值。本轮对照期间还运行了低优先级的开发作业。两档冷调用都略慢，不能据此宣称布线整体加速。见[原始计时](../output/v0.65.0/paired.json)。

|预算|整组搜索 ms 旧 → 新|整组冷调用 ms 旧 → 新|工作集峰值 B 旧 → 新|
|---:|---:|---:|---:|
|1200|779.584 → 797.707|1348.447 → 1377.338|28,033,024 → 27,975,680|
|20000|1336.452 → 1337.642|1911.222 → 1912.770|28,086,272 → 28,041,216|

[稀疏矩阵复用](../output/v0.65.0/independent/factors.json)只覆盖历史 MCU 的 500 µm 两次相邻电源复核。限两个完全相同的 CSC 矩阵，逐次重建右端项并核对残差。三次对照的总 CPU 时间从 2.1875 降至 1.5625 秒，每次分解由 8 降至 6，进程峰值由 133.06 增至 158.29 MiB，最大残差 7.10×10⁻¹² A。Rust 供电复核在同一板和走线的批量工况内复用热算子，每次重置温度和热源。两种复用都不跨工程或修订。

[三相负对照](../output/v0.65.0/independent/replay.json)将证据冲突的判定提前，保留 20 个拒绝结果。开发样本的 6 次复核中制造文件解码由 4 次降到 1 次，58.688 秒降到 22.326 秒。正常工程仍要独立回读，12.784 秒变为 13.271 秒。多处同时篡改时最先报告的错误可能改变。两项小试都有并发负载，不能外推为全程改善。

发布程序 24,244,224 B，增加 169,472 B。SHA-256 为 `af0c34a96f839bcd5ef6e20a9054a29a4ec53a265350efa79c469e3de4d63646`。独立目录核对 1,149 份输入后再编译，[差异](../output/v0.65.0/rebuild.json)为 COFF 时间戳、三处调试时间戳和 PDB GUID 内的 24 字节。尚未实现逐字节相同的 Windows 构建。

锁定依赖离线运行格式、静态和 Clippy 检查。Debug 和 Release 各 16 组、607 项通过，`reference_legacy_replay` 均通过。两种构建中默认忽略的 `legacy_gate_ablation` 另行各运行一次，逐项保留开路和失败，两者与上版结果除搜索计时外一致。

## 首轮候选的跨平台复算

本节只比较修正第 4 题拒绝分类前的候选。第 9、12 题来自首轮中断后的单独预检。该批 Windows 程序摘要为 `91693b7d`。后续固定主机连接超时，修订版未取得同程序的 ARM64 复核。这些数据不用于正式验收。

[ARM64 批次](../output/v0.65.0/independent/prior-compiler.json)在 CANNLab CPU 上执行。编译快照 `fa46b58f`，ThinLTO，32 个代码生成单元，20 个编译作业限额，编译 126.626 秒，CPU 合计 542.341 秒。工程程序摘要 `c2049aee`。一次独立作业内八个进程各用 3 核，总分配不超过 24 核。本批墙钟 166.695 秒，CPU 合计 253.431 秒，平均只用约 1.52 核，长题拖慢了整批结束。第 4、6、9、12 题保留上游阻断，批程序以 2 退出。

[独立比较](../output/v0.65.0/independent/prior-platform.json)逐条核实八题输入和 195 项交付。Windows 与 ARM64 的修订、design.json 和制造文件一致。表中回执另列，保留浮点差异。只用 Windows 冷启动和独立复核结果分级。

|题号|一致条目|回执一致|不同文件及字段数量和最大绝对差|
|---|---:|---|---|
|1|20/21|否|source.json 共 5 处，9.99e-16|
|2|24/24|是|无|
|3|23/23|是|无|
|4|23/23|是|无|
|5|21/23|否|review.json 共 109 处，9.95e-14、source.json 共 654 处，3.05e-10|
|6|23/23|是|无|
|9|29/29|是|无|
|12|29/29|是|无|

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。正式复跑使用隔离的 CPython 3.13.3 虚拟环境，关闭系统和用户级 site-packages，核对[分发包版本](../output/v0.65.0/independent/python.json)，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_064`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:AIEDA_RELEASE_RUN = 'rerun'
$env:AIEDA_SPLIT_RELEASE = '1'
$env:AIEDA_TOTAL_WORKERS = '5'
$env:AIEDA_MATRIX_WORKERS = '3'
$run = "build/s65$env:AIEDA_RELEASE_RUN"
New-Item -ItemType Directory -Path $run | Out-Null
$env:CHECK29 = "$run/replay"
$env:ENDPOINTS30_OUT = "$run/results"
$env:CHECK31 = "$run/results"
$env:COPPER31_OUT = "$run/results/rc.json"
cargo fmt --all --check
cargo check --locked --offline
cargo clippy --offline --locked --all-targets -- -D warnings
cargo build --offline --locked --release
Copy-Item -LiteralPath target/release/aieda.exe -Destination "$run/latest.exe"
$env:AIEDA_EXE = (Resolve-Path "$run/latest.exe").Path
$env:AIEDA_PACKAGE_EXE = $env:AIEDA_EXE
cargo test --offline --locked *> "$run/test.log"
cargo test --offline --locked --release *> "$run/release.log"
$harness = Get-Content "$run/release.log" | Where-Object { $_ -like '*Running unittests src*main.rs *' } | Select-Object -First 1
if ($harness -notmatch '\((.+?\.exe)\)') { throw 'missing test executable' }
$test = (Resolve-Path -LiteralPath $Matches[1]).Path
New-Item -ItemType Directory -Path "$run/ablation/build/s29" | Out-Null
Copy-Item -LiteralPath build/s29/ablation-input.json -Destination "$run/ablation/build/s29/"
Push-Location "$run/ablation"
try {
    & $test --ignored --exact hdi::route::flow::tests::legacy_gate_ablation *> ../ablation.log
    Copy-Item -LiteralPath build/s29/ablation-result.json -Destination ../ablation.json
} finally { Pop-Location }
python -B experiments/test_deliver.py
python -B experiments/test_release_schedule.py
python -B experiments/test_usb_signal.py
python -B experiments/test_interface_erc_062.py
python -B experiments/test_acceptance_stages.py
python -B experiments/test_process.py
python -B experiments/test_portable_fast.py
python -B experiments/test_transfer_factors.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/paired_045.py --before $env:AIEDA_064 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project65" --detail
python -B experiments/acceptance_stages.py output/v0.65.0/project65 --detail
```

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。上版首次预检曾因宿主对另一站点的 Git 参数而拒绝，保留该记录。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

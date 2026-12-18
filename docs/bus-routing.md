# 总线几何实验与后续研发

截至本次开发分支复验，[公开成绩](validation-071.md)保持 L3 正式 6/10，定向通过待复验 0。L1、L2 各 9/10，L4 为 0/10。原合同 3 FAIL、6 UNKNOWN、1 UNSUPPORTED。两块公开板有完整修改及回滚记录。本实验继续使用[第 11 题原始请求](../output/bus-study/layers/input.json)，保留全部 110 网和 90 对约束。板子仍有开路，未交付工程包，继续 FAIL。

## 从同一份需求到不同铜版

|档案|板 / 铜摘要前八位|严格 / 物理连通|配长通过 / 超差 / 未测|展开|过孔|投影中断段 / 远地孔 / 信号未用孔壁 µm|
|---|---|---|---|---:|---:|---|
|[起点](../output/bus-study/base/stdout.json)|104fe455 / 4a135e7f|80 / 87|66 / 6 / 18|1,215,452|435|842 / 219 / 207,185|
|[共同配长](../output/bus-study/timing.json)|104fe455 / 4be113c0|87 / 87|72 / 0 / 18|1,215,473|435|842 / 219 / 209,393|
|[重新分层](../output/bus-study/layers.json)|f2b8bd69 / 7c4a4e20|97 / 97|90 / 0 / 0|790,419|455|904 / 236 / 225,752|
|[控制线排序](../output/bus-study/mesh.json)|f2b8bd69 / b388e74d|98 / 98|90 / 0 / 0|811,561|457|909 / 237 / 227,934|
|[延后直连](../output/bus-study/defer.json)|f2b8bd69 / 499830a7|99 / 99|90 / 0 / 0|763,702|459|914 / 239 / 228,412|
|[保护引出孔并缩短](../output/bus-study/guard.json)|f2b8bd69 / 8e4f8668|99 / 99|90 / 0 / 0|766,568|459|916 / 239 / 228,412|
|[重选两端引出](../output/bus-study/exit.json)|f2b8bd69 / be77e618|100 / 100|90 / 0 / 0|760,749|461|922 / 241 / 229,202|
|[重接供电支线](../output/bus-study/branch.json)|f2b8bd69 / 33ecb9bc|101 / 101|90 / 0 / 0|764,634|466|932 / 242 / 232,366|
|[供电优先换孔](../output/bus-study/relay.json)|f2b8bd69 / d8c14b7e|101 / 101|90 / 0 / 0|767,792|466|934 / 242 / 232,366|
|[重接非平面供电树](../output/bus-study/tree.json)|f2b8bd69 / 03ae1a2e|102 / 102|90 / 0 / 0|767,531|471|953 / 245 / 235,532|
|[同网补线](../output/bus-study/taplink.json)|f2b8bd69 / b0d89897|102 / 102|90 / 0 / 0|767,714|471|954 / 245 / 235,532|
|[联合调整引出](../output/bus-study/swap.json)|f2b8bd69 / 48acc250|103 / 103|90 / 0 / 0|768,203|475|965 / 248 / 239,174|
|[检查同层出口](../output/bus-study/guarded.json)|f2b8bd69 / 48acc250|103 / 103|90 / 0 / 0|738,187|475|965 / 248 / 239,174|

**原地平面方案。** [通用配长](../src/hdi/route/endpoints/bus/timing/relief.rs)按已测邻居求允许长度区间，复用整段换层和补长。只调整普通二端信号，允许把冲突的单条非配长信号绕行拉直。排除电源、参考、时钟差分、特殊孔及变宽线作为让路者。候选须通过整板几何、连通和未舍入的配对检查，保持之前已合格的网与约束。失败尝试仍记账。

本例拉直 WE_N，DQ7 在两现有贯孔间由 L3 转至 L6，长度从 30,850.357 降至 28,642.357 µm，再补 1,380 µm，落在 29,615 至 30,430 µm 的整数搜索区间。DQ7 用 20 步，WE_N 用 1 步。DQ7 未用孔壁由 478 增至 2,686 µm。原铜与新铜都保留，19 个负控覆盖修订、孔壁、接触层、计费和配长记录。

**新分层方案。** [层分配](../src/hdi/route/endpoints/bus/layers.rs)在自动生成的板上检查内层信号层数量与需配长的差分组数。当两者恰好相等且有额外地层时，优先给控制线留出内层。保持紧邻外表面的两层地、所有声明的差分参考层和供电层。已有锁定信息或探针时不改变地层。只接入完整工程综合，显式 `solve` 和原 `ddr_controller` 的层表保持原义。

本次 L5 从 GND 改为信号，L2、L7 保持 GND，L4 保持 VDDR。重新编译板并完成一次有预算约束的全板求解。需求、网表、引脚、摆放、介质、铜厚、线宽 110 µm、间距 104 µm、贯孔工具 / 成孔 / 盘径 254 / 214 / 460 µm 均保持。内层参考改变，需独立看待板修订。90 对已测最大长度差 628 µm，几何上限 635 µm。

- 新连通 A13、A4、A5、BA1、BOOT6、DQ10、DQ5、POR_N、RAS_N、RESET_N、VTP、ZQ。A8 和 WE_N 在本次重布后开路。
- 剩余 A0、A10、A12、A2、A3、A6、A7、A8、BA0、BA2、CKE、CS_N、WE_N。总预算 1,500,000，单网 30,000。A0、BA0 和 WE_N 已耗尽各自额度。
- [独立复核](../experiments/ddr_witness.py)重建中心线、过孔使用层和残桩，检查 97 网、2,093 段、455 孔的名义几何、回流投影、配长和预算。20 个负控包含层图、假回流结论、隐藏开路和预算变更。原 v0.68、v0.69 见证另行回放，分别拒绝 17 和 27 项。
- 回流投影包含自身反焊盘，远地孔按 1.5 mm 半径统计。新分层相对起点多 62 个中断段、17 个远地孔和 18.567 mm 未用孔壁。以上没有证明 25 ps 飞行时间、阻抗或实际回流质量。400.008 MHz 角点超过 400 MHz，控制器及存储器角点阻断保留。无完整电源、测试、CAM、实物及认证证据。

## 同板保留已接通网络

[第三次修改](../src/hdi/route/endpoints/bus/mesh.rs)复用通道冲突图、跨层主干和让路后的恢复算法。自动顺序要求启用了总线域调整、配长与差分网已经通过、没有用户声明的优先级。先按两端焊盘的曼哈顿距离从短到长分配固定通道。再用两个阵列焊盘距各自器件中心的最大切比雪夫距离给主干排序，较远者优先。排除电源、参考、配长、差分、非阵列、同一器件及固定孔端点。保持原板规则、总预算和单网预算。排序仅改变搜索先后，不保证所有板都受益。

- [同板复算](../output/bus-study/mesh.json)在初次分配时从 17 条候选中保留 4 条，原来为 3 条。最终增加 A2，未丢失已接通网络，原有网络中有 29 条重布，其中包括 VDDR、A18、CAP_VDD_SRAM_MPU。全部配长网和差分网的铜保持原样。A2 的恢复先尝试让 CAS_N 绕行，未成功，再调整 VDDR 并恢复供电。该组尝试连同失败消耗 22,233 步。
- 独立程序复核 98 网、2,119 段、457 孔，并从原焊盘坐标重建 24 个排序值。拒绝 20 项反例，包括删除失败开销、篡改网域、伪造通道、漏报开路和虚报回流。旧版 v0.68、v0.69、v0.71 分别复现 17、27、27 项拒绝。
- A0、A10、A12、A3、A6、A7、A8、BA0、BA2、CKE、CS_N、WE_N 仍开路。相对上一步，回流投影多 5 个中断段、1 个远地孔，信号未用孔壁多 2.182 mm。相对起点，严格连通净增 18 网，物理连通净增 11 网。所有原有电气和交付阻断保留。

[同一程序修改和恢复](../output/bus-study/priority.json)只在显式 `solve` 请求中修改 `board.rules.priority`。等优先级让旧的搜索顺序生效。显式规则改变板摘要，即使路线相同，带板摘要的铜修订仍不同。移除规则后，板、铜、开路和展开步数逐项复现当前完整工程。

|优先级|严格连通|相比分层版新增 / 丢失|投影中断 / 远地孔 / 信号未用孔壁 µm|展开|
|---|---:|---|---|---:|
|24 网显式等优先级|97|无 / 无|904 / 236 / 225,752|790,419|
|仅显式按半径排序|98|A0、A3 / RAS_N|916 / 238 / 229,996|802,731|
|移除显式规则，恢复自动两步排序|98|A2 / 无|909 / 237 / 227,934|811,561|

[五个独立变更](../output/bus-study/deck-screen.json)各改一项几何输入，两种介质组合分别保持 97、98 网，间距改为 100、110 µm 分别保持 96、95 网。这四组都有原已接通网络丢失，后两组仍缺必需网。440 µm 孔盘组的配长有失败，回退到原排序，76 网和原铜摘要均未变。这些结果限定了收益范围。不能把本例的净增外推至其他板。

[开发试算](../output/bus-study/ordering-screen.json)记录原程序的 52 次优先级对照、5 次其他叠层或工艺对照、9 次开关试验（其中 6 次因违反控制层依赖被拒绝）。单独构建的试验程序另做 54 次排序和 20 次跨参数筛查。试验开关仅用于选择研究方向，未并入内核。此档案只有结果摘要，未完整采集的耗时和 Token 留空。可复算的结论以正式源码生成的开发程序、原输入和独立复核为准。

## 先联合恢复，后试普通直连

[阶段开销](../output/bus-study/tail-cost.json)可由 98 网方案最终账本、每次让路扣费和[末轮之前的显式求解](../output/bus-study/mesh-tail-checkpoint.json)交叉验证。进入联合恢复时已展开 628,531 步。BA0、BA1、MPU、WE_N 已耗尽各自的 30,000 步，A0 仅余 3,979 步。联合恢复花了 175,712 步，其中接回 A4、A2、RAS_N 的三组尝试合计 37,929 步，其余 137,783 步未接通。最后换孔 7,318 步也未增加连通。单独把上限改为 804,243 时，所有之前轮次和最终铜仍匹配，逐网差额恰好等于末轮的换孔扣费。把开销挪到别网、删除先前尝试均会被拒绝。

[九个预算截点与隔离试验](../output/bus-study/reserve-screen.json)显示，简单降低板上限有时会改变更早的搜索顺序。隔离程序在完整预算、不改变算法时复现了原板的铜、诊断、几何、所有逐网扣费，因而可以观察每一步消耗。下表为累计值。BA0 与 WE_N 在第三轮重布时耗尽，A0 在联合恢复时耗尽。

|截至阶段|整板|A0|BA0|WE_N|
|---|---:|---:|---:|---:|
|首次分配|295,958|1,037|761|1,131|
|首次主干|398,665|16,540|16,369|19,408|
|普通直连|488,097|24,044|23,956|25,747|
|重启主干|569,433|24,559|28,336|28,969|
|第三轮重布|617,566|25,870|30,000|30,000|
|联合恢复之前|628,531|26,021|30,000|30,000|
|全部结束|811,561|30,000|30,000|30,000|

隔离程序另做了 12 组定额预留及 7 组跳过阶段的试验，只有跳过普通直连的对照达到了 99 网。该程序未发布。九个预算截点合计 32.741 秒，输入 1,231,803 字节 / 466,857 Token，输出 6,132,611 字节 / 2,289,710 Token。确认末轮之前账目的额外一次复算为 6.130 秒，输入 136,867 字节 / 51,873 Token，输出 691,065 字节 / 258,055 Token。隔离程序含基线共 20 次，输入 2,737,360 字节、输出 13,776,328 字节、额外诊断 235,068 字节，各次耗时之和 113.051 秒，未测 Token。并发试验的耗时相加不代表实际经过时间。

**[内核修改](../src/hdi/route/endpoints/bus.rs)** 保留直连兜底。只有所有开路都支持跨阵列联合恢复且该功能已启用时，才把普通直连推迟到联合恢复后。原板、引脚、配长、总预算、单网额度和初次分配均不变。首次主干后剩 15 网，原先的普通直连花 89,432 步，一条也没接回。本次联合恢复及换孔先行，最后再花 35,356 步试普通直连，所有失败照常扣费。整板比 98 网方案少展开 47,859 步。

**[同修订几何复核](../output/bus-study/defer.json)** 保住已有 98 网，接回 CKE。旧网中只有 RAS_N 和 VDDR 改铜。复用原有孔位转移复核，验证转移前后孔位归属、实际使用孔壁、逐网消耗、2,118 段、459 孔与全部配长铜，拒绝 26 个反例。RAS_N 从 25.618 mm 增长至 46.595 mm，CKE 为 50.653 mm，这两者不在 90 对配长约束里。VDDR 仍有 31 个孔，线段从 120 变为 112。相对 98 网方案多 5 个回流投影中断段、2 个远地孔、478 µm 信号残桩。没有实测飞行时间、供电完整性或回流证据。

**[剩余阻断](../output/bus-study/defer-reach.json)** 相对起点，严格连通增加 19 网，物理连通增加 12 网，实际接回 14 网同时失去 A8、WE_N。仍开路 A0、A10、A12、A3、A6、A7、A8、BA0、BA2、CS_N、WE_N。22 个端子在相同的表面引出模板下最多匹配 7 个不同孔心。固定其余铜仅 WE_N 存在乐观通路。整板余 736,298 步，A0、BA0、WE_N 各余 0 步。保留原时钟角点和制造阻断，`written=false`。

## 缩短绕行并保留其他网络的引出机会

[局部搜索](../src/hdi/route/endpoints/bus/domains/augment/transfer.rs)复用已有的阵列网格和逐网计费。换孔已经通过整板检查后，在新信号和让路信号上各找一个绕出孔间范围最远的区段。要求该层没有网端引脚，恰有两个接触孔，端点度数为一、其余顶点度数为二。沿用同一层和同一对孔，只尝试缩短这个区段。默认窗口每侧延伸 12 格，局部窗口按原绕行距离加一格计算，最多 48 格。长度必须下降，过孔和层间连接保持不变，整板复验的开路集合必须相同。拒绝时恢复原铜，保留搜索扣费。

**实际拒绝的候选。** [未保护共享孔位](../output/bus-study/detour-rejection.json)时，RAS_N 变为 38.046 mm，CKE 变为 42.075 mm。99 网和 90 对配长都保持。独立复核发现 CKE 的新线使 A3、BA0、CS_N 各失去同一个孔心选项，可同时匹配的不同孔心由 7 减至 6。新见证以 `lost fallback site` 拒绝[该铜修订](../output/bus-study/trim/stdout.json)。保留输入、详细输出及冷算、对照成本，未将该次试验程序作为交付物。

**候选孔位保护。** 从仍开路的普通跨阵列网络端点出发，沿两轴各取正负半个和一个半阵列节距。至少两个不同网络争用的孔心进入候选，优先试争用网络多的孔位。每次探测计入被缩短网络的额度。临时孔只在局部搜索期间限制走线，未写入 PCB 或计为连通。独立复核逐端子枚举 44 种引出模板，检查既有孔心选项是否全部保留。检查结果仅适用于这些模板、名义几何和本次板修订。

**[保留引出机会的版本](../output/bus-study/guard.json)** 扫描 87 个共享孔心候选，临时保护其中 6 个。缩短前后 22 个端子的既有可用孔位逐一保留，最多匹配 7 个不同孔心。只改变 CKE 的 L6 孔间段和 RAS_N 的 L8 孔间段。459 个孔、所有引出线、接触层与其他网络保持原样。原有 99 网仍连通，90 对仍满足几何配长。2,142 段均按名义几何复核。

|信号|缩短前 mm|缩短后 mm|减少 mm|投影覆盖长度变化 µm|局部展开|
|---|---:|---:|---:|---:|---:|
|CKE|50.653|42.338|8.315|+22.809|1,598|
|RAS_N|46.595|38.046|8.549|+22.809|1,399|

合计缩短 16.864 mm。相对未保护孔位的候选，CKE 额外绕行 0.263 mm。相对延后直连版，局部搜索多花 2,997 步，后续兜底少用 131 步，净增加 2,866 步。投影长度按每条线段与非地孔的反焊盘投影相交区间求并集，再逐段求和，包括信号自身过孔。中断段多 2 个，投影覆盖总长度多 45.617 µm。远地孔和未用孔壁保持原值。RAS_N 仍长于换孔前，保留信号完整性风险。无飞行时间实测或回流合格结论。

[本次剩余开路](../output/bus-study/guard-reach.json)和延后直连版相同。全板剩余 733,432 步。固定其余铜时只有 WE_N 有乐观通路，A0、BA0、WE_N 的单网余额均为 0。单独移除 A2 或 CKE 时各有 5 个乐观候选。该筛查未恢复被移除的网络，不能计入连通成绩。

## 选择与成本

[同一程序的控制层对照](../output/bus-study/controls.json)将实际求解请求单独送回 `solve`，旧层表和新层表都复现各自完整工程的铜摘要、展开数和开路表。下列五次属于开发复验。日常完整工程只调用一次。

|地层|控制层|严格 / 物理|已测 / 超差|未连通的电源或参考网|
|---|---:|---|---|---:|
|2、5、7|8|87 / 87|72 / 0|0|
|2、7|3|79 / 89|90 / 41|2|
|2、7|5|97 / 97|90 / 0|0|
|2、7|6|96 / 96|81 / 0|0|
|2、7|8|91 / 91|90 / 0|1|

[其他开发对照](../output/bus-study/exploration.json)保留了未采用的叠层、线距、孔盘、预算和间距。另一种非对称介质组合得到 98 网，但投影中断 920 段、远地孔 243 个、信号残桩 255.836 mm，且改变了层厚。本轮保留对称介质。改变两阵列间距 2.4 至 5.2 mm 的 10 个对照均未同时改善严格连通、必需网与配长覆盖。直接降低单网总额度也未获得净增。以上试算没有完整工程验收，缺测成本留空。

|同机 Windows 单次调用|请求字节 / Token|响应字节 / Token|秒|
|---|---|---|---:|
|[起点简报](../output/bus-study/base-compact/cost.json)|919 / 298|1,799 / 609|7.460|
|[共同配长简报](../output/bus-study/timing-compact/cost.json)|919 / 298|1,781 / 597|6.808|
|[分层简报](../output/bus-study/layers-compact/cost.json)|919 / 298|1,984 / 652|4.731|
|[排序简报](../output/bus-study/mesh-compact/cost.json)|919 / 298|1,984 / 651|5.677|
|[延后直连简报](../output/bus-study/defer-compact/cost.json)|919 / 298|1,984 / 650|4.999|
|[保护孔位简报](../output/bus-study/guard-compact/cost.json)|919 / 298|1,984 / 649|5.061|
|[重选引出简报](../output/bus-study/exit-compact/cost.json)|919 / 298|1,986 / 649|5.549|
|[支线重接简报](../output/bus-study/branch-compact/cost.json)|919 / 298|1,984 / 657|5.691|
|[供电换孔简报](../output/bus-study/relay-compact/cost.json)|919 / 298|1,985 / 653|11.216|
|[起点详细](../output/bus-study/base/cost.json)|933 / 302|884,027 / 333,134|7.577|
|[共同配长详细](../output/bus-study/timing/cost.json)|933 / 302|883,830 / 333,037|8.142|
|[分层详细](../output/bus-study/layers/cost.json)|933 / 302|892,540 / 336,169|5.171|
|[分层详细复算](../output/bus-study/layers-repeat/cost.json)|933 / 302|892,540 / 336,169|4.834|
|[排序详细](../output/bus-study/mesh/cost.json)|933 / 302|896,067 / 337,580|5.944|
|[排序详细复算](../output/bus-study/mesh-repeat/cost.json)|933 / 302|896,067 / 337,580|5.795|
|[延后直连详细](../output/bus-study/defer/cost.json)|933 / 302|896,606 / 337,783|5.282|
|[延后直连复算](../output/bus-study/defer-repeat/cost.json)|933 / 302|896,606 / 337,783|5.041|
|[保护孔位详细](../output/bus-study/guard/cost.json)|933 / 302|897,965 / 338,365|5.240|
|[保护孔位复算](../output/bus-study/guard-repeat/cost.json)|933 / 302|897,965 / 338,365|5.083|
|[重选引出详细](../output/bus-study/exit/cost.json)|933 / 302|901,411 / 339,734|5.945|
|[重选引出复算](../output/bus-study/exit-repeat/cost.json)|933 / 302|901,411 / 339,734|5.675|
|[支线重接详细](../output/bus-study/branch/cost.json)|933 / 302|909,299 / 342,649|6.236|
|[支线重接复算](../output/bus-study/branch-repeat/cost.json)|933 / 302|909,299 / 342,649|5.925|
|[供电换孔详细](../output/bus-study/relay/cost.json)|933 / 302|910,075 / 342,870|11.609|
|[供电换孔复算](../output/bus-study/relay-repeat/cost.json)|933 / 302|910,075 / 342,870|11.200|

配长和分层程序均用不同目录连续做两次详细冷算，只允许最外层耗时变化。简报额外输出层用途和回流压力，增加 43 个输出 Token。完整程序 SHA-256 见每行成本文件的 `engine`。耗时为单次观测，未估计稳态加速比。五次额外显式求解合计 26.340 秒，输入 684,350 字节、259,375 Token，输出 3,381,280 字节、1,261,964 Token。[跨板回归](../output/bus-study/composition.json)用同一程序重建四路 ADC 加双总线板，26 份交付文件及回执逐字节一致。

本次排序程序 SHA-256 为 `eaa8a46efae2126b121bc573b693dfba8c98a096e375df189cf6333c60ba0c17`。相比上一步日常响应字节持平，少 1 个 Token，单次耗时增加 0.946 秒。[同一程序跨板复验](../output/bus-study/mesh-composition.json)重建四路 ADC、CAN、RS485 两层板，26 份文件与回执均逐字节一致。单次 101.683 秒，输入 2,002 字节 / 720 Token，输出 1,999 字节 / 652 Token。

|新程序额外显式验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---|---|---:|
|[控制层复验](../output/bus-study/mesh-controls.json)|5|684,350 / 259,375|3,386,350 / 1,264,048|29.536|
|[优先级修改与恢复](../output/bus-study/priority.json)|3|411,086 / 155,890|2,071,821 / 773,629|18.534|
|[几何单项变更](../output/bus-study/deck-screen.json)|5|684,338 / 259,370|3,370,192 / 1,257,262|24.324|

延后直连程序 SHA-256 为 `eb0ad50436df30f8c98329c99f361f24d20b7d345230dc1cb11d3c5497cabe4e`。相对排序版，日常响应字节持平，少 1 个 Token，单次耗时减少 0.678 秒。以下验证另计。

|延后直连程序额外验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---|---|---:|
|[控制层复验](../output/bus-study/defer-controls.json)|5|684,350 / 259,375|3,386,901 / 1,264,256|31.177|
|[优先级修改与恢复](../output/bus-study/defer-priority.json)|3|411,086 / 155,890|2,072,372 / 773,837|21.626|
|[几何单项变更](../output/bus-study/defer-screen.json)|5|684,338 / 259,370|3,370,569 / 1,257,411|34.439|
|[四路 ADC 双总线板](../output/bus-study/defer-composition.json)|1|2,002 / 720|2,000 / 653|106.075|

三次显式求解复现等优先级 97 网、仅按半径 98 网、移除规则 99 网。五个单项工艺或叠层变更的铜摘要与排序版均相同。其中一组启用延后直连，展开数增加 998，其余四组未启用。几何变更表中的 `before` 指分层版，两个程序的比较取各表的 `after`。四路 ADC 双总线板的 26 份交付文件与回执均未改变。

**保护孔位程序** SHA-256 为 `2b0506d5ac7e27f8e78b4e11ff583cdac66c9193100d052475ca000a3ddbda65`。对同一请求，简报单次 5.061 秒，输入 919 字节 / 298 Token，输出 1,984 字节 / 649 Token。相对起点多 185 个输出字节、40 个输出 Token，单次用时少 2.399 秒。详细冷算两次，除最外层耗时外一致。简报的铜摘要与详细一致。保护孔位的方案拒绝 27 个变异，另行复验未保护孔位的真实退步。各次耗时受同机负载影响，不据此估算稳态性能。

|保护孔位程序额外验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---|---|---:|
|[控制层复验](../output/bus-study/guard-controls.json)|5|684,350 / 259,375|3,388,260 / 1,264,839|31.269|
|[显式优先级与撤销](../output/bus-study/guard-priority.json)|3|411,086 / 155,890|2,073,731 / 774,420|20.190|
|[几何单项变更](../output/bus-study/guard-screen.json)|5|684,338 / 259,370|3,370,569 / 1,257,411|33.270|
|[四路 ADC 双总线板](../output/bus-study/guard-composition.json)|1|2,002 / 720|2,000 / 652|107.987|

撤销显式优先级后恢复当前的铜摘要、开路表和展开数。五项几何试验的铜与搜索展开数均保持延后直连版的值。四路 ADC 双总线板的 26 份交付文件和回执再次逐字节相同。

## 保留额度后重选两端引出

[两端重选](../src/hdi/route/endpoints/bus/relaunch.rs)在原主干阶段之后记下已耗用至少一半额度的开路跨阵列网。在自动排序及延后直连已生效时，暂留单网预算的三分之一，最多留到剩余额度。其他网仍受同一整板上限约束。让路恢复结束后释放额度，先在实际铜上保护共享孔位，再用原表面引出搜索和控制层网格重选两端。网格向外扩展两倍端点半径，仍受原 48 格限制。连通、几何和飞线长度检查全部通过才写入候选，失败后仍计搜索成本。

[同板复核](../output/bus-study/exit.json)保留原有 99 网的全部路线。A0、BA0、WE_N 各暂留 10,000 步。前两网在重选时用去 111、137 步，均未通过。WE_N 花费 2,912 步，其中共享孔探测 87 步、表面两端 360 和 590 步、孔间主干 1,875 步。L1 共 11.960 mm，L5 共 31.814 mm，跨层 2.374 mm，总长 46.148 mm。独立校验 2,176 条线段和 461 个孔，拒绝 28 个反例。相对上一步，整板净少 5,819 步。投影中断多 6 段，新增网反焊盘投影覆盖 1.611 mm，远地孔多 2 个，未用孔壁多 790 µm。保留电气风险。

[限额及修改回放](../output/bus-study/exit-priority.json)仅改整板上限。718,483 步时与上一步 99 网铜逐项相同，718,484 步时与完整 100 网铜逐项相同。两次重选前的阶段记录摘要相同，首次出现差异的位置是 WE_N 主干搜索。更早截断可能改变其他搜索顺序，这组复验只说明相邻两次的结果。恢复默认优先级后复现完整修订。

[剩余端点](../output/bus-study/exit-reach.json)在 44 种引出模板下可同时匹配的孔心仍是 7 个，6 个受保护孔心都还可钻。BA2 的 U2.M3 失去朝一个共享孔心的表面引出选项，仍有其他孔心可选。这里记录新增连接的取舍。前一步仅缩短线段时仍要求逐端点保留所有选项。A0、A10、A12、A6、A7、A8、A3、BA0、BA2、CS_N 仍开路，固定其他铜时独立区域图未找到任何通路。不据此推断所有重布方案均不可行。

**重选程序** SHA-256 为 `4103e3fe540ed710e68a9ca8f7f3524848fb483d9784d989bc345de9675672b2`。同输入简报多 2 字节，Token 数持平，单次多 0.488 秒。两次详细冷算的铜修订、账本、网表和诊断一致。另一组介质由 97 网增至 98 网，其他四组无新增也无丢失。保留 440 µm 孔盘组的配长失败。四路 ADC 加 CAN 和 RS485 的两层板重算后 26 份文件和回执逐字节一致。

|重选程序额外验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---|---|---:|
|[控制层复验](../output/bus-study/exit-controls.json)|5|684,350 / 259,375|3,391,718 / 1,266,213|30.083|
|[优先级修改与恢复](../output/bus-study/exit-priority.json)|3|411,086 / 155,890|2,077,189 / 775,794|21.378|
|[相邻限额回放](../output/bus-study/exit-priority.json)|2|273,734 / 103,746|1,391,665 / 519,902|11.044|
|[几何单项变更](../output/bus-study/exit-screen.json)|5|684,338 / 259,370|3,373,671 / 1,258,665|28.408|
|[两层组合板](../output/bus-study/exit-composition.json)|1|2,002 / 720|1,999 / 652|111.985|

## 保留实孔重排供电支线

[支线调整](../src/hdi/route/endpoints/bus/domains/augment/branches.rs)只在允许电源平面让路、剩余开路全是普通阵列对时执行。每次在临时板上保留一个平面的所有实孔，暂时移开该平面的支线。先分别检查两端的引出，再做多层主干搜索。利用原有平面剪枝、支线恢复和整板复验，只接受新信号连通且所有旧网络仍连通的候选。撤销失败尝试时保留搜索开销。

[第一次支线重接](../output/bus-study/branch.json)接通 A3，临时失去原引出的 U1.G5 和三个去耦焊盘全部接回。VDDR 原有 31 个孔保留，另增 1 个孔。原始 100 网中仅 VDDR 改线。独立复核发现两个去耦焊盘到电源孔的表层路径变长。[最终方案](../output/bus-study/relay.json)增加一次候选比较。临时把距新增供电孔最近的信号孔位留给供电，允许信号重选引出和中继孔。两网孔数都不得增加，供电线段及两网合计线段长度都必须降低。这一排序用逐段取整的线长，交叉验证另算去重后的中心线并逐焊盘求最短路径。

|同板比较|100 网|初次重接 101 网|换孔后 101 网|
|---|---:|---:|---:|
|CD13.1 到电源孔 mm|3.131|6.994|4.263|
|CD14.1 到电源孔 mm|4.731|5.628|3.463|
|VDDR 67 个焊盘中的最长表层接孔距离 mm|4.731|6.994|4.566|
|VDDR 去重表层中心线 mm|88.961|90.658|88.092|
|A3 含孔壁长度 mm|开路|45.303|46.069|
|投影中断段 / 远地孔|922 / 241|932 / 242|934 / 242|

最终 VDDR 有 65 个焊盘接孔距离保持不变。CD13.1 比 100 网方案增加 1.131 mm，信号也有代价。相对 100 网，A3 多用 4 个孔，新增未用孔壁 3.164 mm，反焊盘投影覆盖 A3 共 3.267 mm。最远接孔距离和去重总长均低于 100 网方案，仍缺去耦环路、阻抗、回流、电源压降和温升实证。独立复核 2,225 条线段、466 个孔、90 对配长，拒绝 30 项变异。

**[限额回放与撤销](../output/bus-study/relay-priority.json)** 只改整板上限。重接前每轮记录相同，两个搜索各在相邻限额下改变结果。网格将当时可用额度的三分之一分给本次搜索，未实际花掉的额度仍可用于其他尝试。

|整板上限|实际展开|严格连通|铜摘要|结果|
|---:|---:|---:|---|---|
|770,104|767,624|100|be77e618|撤销未接通的候选，恢复全部原铜|
|770,105|766,679|101|33ecb9bc|重接成功，换孔失败，保留第一次重接|
|773,285|767,739|101|33ecb9bc|换孔多层主干搜索差 1 步，第一次重接不受影响|
|773,286|767,792|101|d8c14b7e|与完整预算相同|

完整支线搜索共 7,043 步。第一次重接使用信号 3,107 和电源 79 步，第二次信号 3,106 和电源 52 步，其他尝试合计 699 步。按网络汇总每次失败和成功扣费，逐项核对 100 网账本与新账本的差额。初次重接在较低限额下完整复现，保留[原始独立程序试验](../output/bus-study/branch/stdout.json)和[几何单项变更](../output/bus-study/branch-screen.json)。

## 101 网铜版剩余九网的引出与让路

[区域复核](../output/bus-study/relay-reach.json)保留 A0、A10、A12、A6、A7、A8、BA0、BA2、CS_N 开路。固定其余铜时，未发现剩余信号的端到端通路。18 个端点最多同时匹配 5 个孔心。A3 使用此前 BA0 和 BA2 共享的一个孔心，另一端使两个引出选项失效，剩余端点的不同孔心容量由 7 降为 5。

[逐一让路](../output/bus-study/relay-donor.json)从铜中分别移走 61 条已连普通信号，保持所有焊盘。55 条未释放端到端通路。其余 6 条分别能为某些开路信号让路。对新信号和被移走的信号分别连接其各自的所有焊盘，逐个删去必经的可钻区域检查断连。普通贯孔受孔距、焊盘间距、平面反焊盘与残铜约束，中心间隔最低 754 µm。如果两网都必经同一可钻区域且该区域外框对角线小于这个值，该区域无法同时容纳这两个孔心。

|暂移信号|出现通路的开路网|两者都必经且只能容纳一孔的区域外框对角线 µm|
|---|---|---|
|A2|A0|472.80、19.98|
|CKE|A0|19.98|
|A3|BA0、BA2|各 19.98、17.87|
|RESET_N|CS_N|13.22|
|RTC_POR_N|BA0|19.98|
|WAKE_N|A6|19.98|

七组让路关系在此模型内均冲突。模型采用名义几何、离散圆弧近似和可钻区域图，未排除其他铜形中的解，也没有验证多网同时释放。供电、地及配长信号不在这 61 条普通信号之内。独立程序另行保留 V18、MPU、GND 和 VDDR 的试移结果。

## 换孔程序复验与成本

换孔程序 SHA-256 为 `e6dfbf9a2765b08111ec088c589207a6e23427ebbe0a01e8c8460d26f5ece50d`。完整冷算两次仅外层耗时不同，简报与同修订详细结果相符。单次简报耗时曾升至 11.216 秒，另做[同机串行对照](../output/bus-study/relay-cost.json)，以保护孔位、重选引出、换孔、换孔、重选引出、保护孔位的顺序对同一输入分别冷算。每次均为 1 次调用，输入 919 字节 / 298 Token。各程序两次均值依次为 4.957、5.042、5.347 秒，输出分别为 1,984 / 649、1,986 / 649、1,984 / 653 字节 / Token。同一程序的简报只允许耗时字段不同。并行负载、单次启动与实际执行环境会影响耗时，样本不足以给出稳定吞吐量。

|换孔程序额外验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---|---|---:|
|[控制层复验](../output/bus-study/relay-controls.json)|5|684,350 / 259,375|3,400,395 / 1,269,354|47.161|
|[优先级修改与恢复](../output/bus-study/relay-priority.json)|3|411,086 / 155,890|2,085,868 / 778,935|34.116|
|[限额与候选回放](../output/bus-study/relay-priority.json)|4|547,468 / 207,492|2,818,335 / 1,052,578|53.588|
|[几何单项变更](../output/bus-study/relay-screen.json)|5|684,338 / 259,370|3,382,119 / 1,261,620|71.387|
|[两层组合板](../output/bus-study/relay-composition.json)|1|2,002 / 720|2,000 / 652|228.469|

同一程序重建四路 ADC、CAN、RS485 两层组合板，26 个交付文件与回执逐字节相同。另一组介质相对重选程序由 98 网增至 99 网，相对保护孔位程序由 97 网增至 99 网。其余四项无新增或丢失，间距试验仍缺必需网，440 µm 孔盘组仍有配长失败。未更改正式题库、实物层级或发布基线。

## 从实际供电树重接阵列端点

在 101 网铜版上[逐条移走供电与参考网](../output/bus-study/relay-trees.json)，排除整面电源和配长网。区域图中，14 条候选里只有 MPU、V18 可为 BA0 或 A6 放出通道。这是选搜索方向的预筛，未证明可同时接回。隔离快照让 A6 或 BA0 使用 MPU 的原过孔后，U1.A2 与其余 16 个 MPU 端子分离。另一次在快照上重新分配搜索预算后，V18 两条支线均能接回，显式线段总长增加约 45 mm。以上快照只用于定位，排除在正式预算和冷算结果之外。

[供电树搜索](../src/hdi/route/endpoints/bus/domains/junction.rs)复用已有供电分类、阵列半径、贯孔与[多层网格](../src/hdi/route/endpoints/bus/cluster.rs)。先找同一表面接点伸出的多条支线，每条支线经只有两条连接的中间孔进入内层，沿该层延伸至远端贯孔。排除变宽铜、特殊孔、支线中途分叉、配长线与整面供电。只对普通跨阵列开路端子，在半节距对角范围内尝试转让过孔。保留远端孔和其余树干，在临时铜版上从较远信号端向让孔处搜索，要求实际用到释放孔。随后从各远端孔背面向保留的树干孔集合搜索，半节距再四分，每段至多展开 7,500 步。所有步骤仍计入原单网及整板额度。只有整板几何通过、目标接通且无新增开路才提交。

保留同一份输入上的两次失败。

|策略|严格连通|展开|复查结果|
|---|---:|---:|---|
|[首次尝试后释放额度](../output/bus-study/early/stdout.json)|101|765,122|后续交换耗尽 V18 预算，铜与上一版相同|
|[全程预留](../output/bus-study/held/stdout.json)|100|742,652|主干选择排除了暂无余量的阻挡网，接通 A6，同时丢失 CKE、RAS_N，拒绝|

**先恢复主干排序，再检查跨条件回归。** [按阶段预留](../output/bus-study/junction.json)在早期孔位替换和后期信号交换时分别识别供电接点，最多保留单网限额的三分之一，中间的主干排序使用正常余量。同一声明首次在原预算内达到 102 网。[优先级及回滚](../output/bus-study/junction-priority.json)和[两层组合板](../output/bus-study/junction-composition.json)通过。但[控制层](../output/bus-study/junction-controls.json)改为 L6 时仍有一条配长网未完成，严格连通从 96 降到 95，丢失 A5、A13、WE_N。[间距](../output/bus-study/junction-screen.json)改为 100 µm 时 A18 供电树尚未完成，严格连通仍为 96，失去 A0、A4、RAS_N，换得 A3、CAS_N、WE_N。保留对照并修正早期预留条件。

**保护配长与必需供电。** 只在自动控制线排序、参与本阶段的供电树已接通且受保护网络全通时，才允许早期孔位替换预留额度。后续信号交换前从实际铜重新判断，并在这一轮搜索后归还。保持结构化入口、工艺、器件、板修订、30,000 步单网额度与 1,500,000 步整板上限。未增加中文分支、指定位置或走线。

[最终冷算](../output/bus-study/tree/stdout.json)相对 101 网只改 V18，增加 A6。前期释放 9,998 步，A12 失败扣 8 步，A6 新增 2,344 步，V18 两次接回各用 1,227、6,158 步，整板净少 261 步。A6 累计 12,695 步，V18 累计 27,385 步。两次详细冷算与一次简报同修订。开路为 A0、A10、A12、A7、A8、BA0、BA2、CS_N。未写出制造包。

[独立检查](../output/bus-study/tree.json)核对供电树实际换孔、支线端点、铜形摘要、所有原网、失败扣费和 90 对配长。A6 含导通孔壁长 38.943 mm，未用孔壁 3.164 mm，新增 4 个信号孔。V18 去掉 2 个孔、新增 3 个。合并同层重合线段后 V18 中心线从 116.710 增到 134.801 mm。沿同层铜线和实际层间距离计算全部 18 个端子的 153 对最短路径，120 对不变、5 对变短、28 对变长。CD57.1 到 CD95.1 由 25.633 增至 80.888 mm，全树最长端子路径由 74.330 增至 80.888 mm。需复核去耦、压降、回流、温升和阻抗，线长计算不证明电气合格。

[相邻限额](../output/bus-study/tree-priority.json)把整板预算降至 767,530 步时，最后支线缺一步，保留完整 101 网铜版及失败账本。767,531 步时恢复 102 网铜版。优先级调整和恢复均按同板声明单独复算。验收程序拒绝 31 个反例，覆盖漏记 A12 失败、错报供电孔及接点、伪造支线长度和预留账本。

[剩余八网](../output/bus-study/tree-donor.json)共 16 个端点，44 种引出模式下最多为 5 个端点同时分配不同孔心。固定其余铜时可达性模型无新增通路。逐条去掉 62 条普通信号和 16 条电源、地或参考网，均保留焊盘。普通信号有 53 条未释放通路，9 条释放 10 组信号通道，其中 7 组面临同一必经区域只能容纳一孔的冲突。A0 与 A2、A8 与 A4、A12 与 BA1 尚未排除，BA1 已用完 30,000 步。另有 GND、MPU、REF_DDR 释放通路，尚未验证同时接回。模型不证明可布通或无解。

## 供电树回归与成本

最终程序 SHA-256 为 `6a736d7a8dc49a3d5bbb277794a78f98078e1d671cc92aed4db428f9cda65c2c`。两次详细冷算各 1 次调用，输入 933 字节 / 302 Token，输出 914,957 字节 / 344,767 Token，分别耗时 6.027、5.654 秒，只有最外层耗时不同。默认简报单次 5.661 秒。显式等权、半径权重、撤回修改分别连通 97、98、102 网。

[控制层复验](../output/bus-study/tree-controls.json)的原地层方案与 L3、L5、L6、L8 信号层方案依次接通 87、79、102、96、92 网。除 L5 获得 A6 外，其余铜版与 101 网程序一致，L6 退化已消除。[五项几何对照](../output/bus-study/tree-screen.json)依次连通 99、98、96、95、76 网，铜版全部与 101 网程序一致。第一项介质组合的展开从 744,959 增至 751,540，未获得新连接。另有两组间距仍缺必需网，440 µm 孔盘组仍有 76 对配长超差。[两层组合板](../output/bus-study/tree-composition.json)使用相同程序重建四路 ADC、CAN 和 RS485 设计，26 份交付文件及回执逐字节一致。

|额外验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---:|---:|---:|
|控制层|5|684,350 / 259,375|3,405,288 / 1,271,257|46.148|
|优先级修改和恢复|3|411,086 / 155,890|2,090,755 / 780,838|16.460|
|相邻限额|2|273,734 / 103,746|1,417,131 / 529,347|13.114|
|单项几何变更|5|684,338 / 259,370|3,383,520 / 1,262,119|35.610|
|两层组合板|1|2,002 / 720|1,990 / 650|141.606|

[同机串行](../output/bus-study/tree-cost.json)按 99、101、102、102、101、99 网程序顺序复算相同简报。每次 1 个调用，输入 919 字节 / 298 Token，输出均为 1,984 字节。三份程序两次平均分别耗时 5.203、5.553、5.371 秒，输出分别为 649、653、650 Token。与起点相比，平均多 0.167 秒和 1 个 Token。各两次样本只用于结算本次成本。

## 恢复供电绕行的比较

把[供电树交换](../src/hdi/route/endpoints/bus/domains/junction.rs)实际接回的两个不同孔作为候选端点，逐个尝试所有允许的非平面层。[内核](../src/hdi/route/endpoints/bus/domains/junction/link.rs)保留原导体和孔，不动其他网。复用[端口模型](../src/hdi/physics/rail/ports.rs)的节点组装和电流求解。适用范围为 2 至 64 端子的非平面供电网，筛选要求全网最差端子对电阻下降，任何一对都不能恶化超过 1 nΩ。同分先比较总电阻，再比较增加的段长。最终须通过整板复核。

V18 有 18 个端子。内核每次计算用 1 次组装和 17 次单位电流求解，利用互易性得到 153 对端子电阻。[独立检查](../output/bus-study/taplink.json)重新合并相交和重合的线段，用孔壁截面和各层中心距建图，直接求解每对端子的单位电流。四份图最大节点电流残差为 4.04 × 10⁻¹² A。这是 20 °C 等温铜的局部模型，未含封装、接触电阻、回流、负载、电压容限或温升。

|候选|网格展开|最差 / 平均电阻 mΩ|新增回流投影中断段|
|---|---:|---|---:|
|原铜|0|629.59 / 232.26|0|
|第 1 层|13|无通路|—|
|第 3 层|35|465.78 / 179.73|1|
|第 5 层|3|无通路|—|
|第 6 层|30|467.20 / 180.38|2|
|第 8 层|30|467.39 / 180.85|2|

第 3 层增加 8.194 mm，V18 合并后的走线长 142.996 mm。145 对电阻下降，32 对最短路径缩短。CD57.1 到 CD95.1 从 80.888 缩到 55.899 mm，最长路径改为 CD95.1 到 UP.3 的 64.089 mm，最差电阻改在 CD95.1 到 RP13.2。第 6 层对原最远两端可缩到 53.340 mm，本轮优先全网最差电阻。独立投影检查发现获选层只多覆盖本网络一个接入孔的反焊盘。未用孔壁、远地孔和原开路端子的可用孔心保持。回流质量仍待验证。

在[相邻上限实验](../output/bus-study/taplink-priority.json)中，767,531 步完整复现原铜。设为 767,684 步时第 3 层只展开 34 个状态，后续层仍计费，最终 767,636 步，保留原铜。上限多 1 步时第 3 层展开 35 个状态，最终 767,645 步，铜版与全预算一致。实际扣费小于上限是因为单层网格只使用预留电阻计算后余额的三分之一。全预算新增 111 个网格状态和 72 单位端口计算，全部计入 V18。29 个负控覆盖预算、孔位、铜版、层候选、端口数值及虚报通过。

[原开路复查](../output/bus-study/taplink-donor.json)仍有 3 对普通信号需要同时布通验证。A0 与 A2 都能在临时移走 A2 后找到各自的通路。按原两端栅格单独搜索 A0 后再恢复 A2，预研未能同时保留两条线。这促使下一步把两次独立搜索改成联合分配引出孔并保留远端已有线路。

## 同时接回两条跨阵列信号

[联合搜索](../src/hdi/route/endpoints/bus/domains/swap.rs)处理两个阵列端子争用同一对角过孔的情形。让路的普通信号须有两个标准贯孔和一层内层主干，排除供电、参考、配长、差分、探针、特殊孔和变宽线。按主干方向镜像原引出孔，把出口沿主干回移四分之一节距。先逐孔检查横向通道，再用已有预算网格绕过移位孔、恢复原主干、接回新信号远端。所有候选共用原单网及整板限额。两条网的中心路径和整板均验证通过才写回。内核没有板名、网名、固定坐标或走线路径。

[独立记录](../output/bus-study/swap.json)确认增加 A0，仅调整原有 A2。沿用供电补线、板定义、825 个引脚、所有必需网与原配长铜。A2 保留 13 段远端表层铜，换掉引出孔并移动出口 200 µm，中心路径保持 22.291 mm。按 800 µm 节距的十六分之一探测横向过孔，前 34 处均被已有铜阻挡，第 35 处可用。A0 经过第 1、3、5、6 层，路径 21.540 mm，其中孔壁 2.686 mm。A0 用 462 步，A2 用 24 步，另有 3 次孔位冲突各用 1 步。剩余整板预算 731,797 步，单网上限保持 30,000 步。独立重建 2,305 段、475 孔，31 个反例均被拒绝。

**回退和抗特例检查。** [限额、平移与改名](../output/bus-study/swap-priority.json)均使用同一个可执行文件，显式求解与工程冷算分账。

- 上限 768,526 步时第 6 层展开 162 个状态，继续在第 8 层尝试 25 步，实际用 768,227 步。A0 没有写入，A2 和其他铜全部退回 `b0d89897`。上限 768,527 步时第 6 层展开 163 个状态，实际用 768,203 步，完整恢复 `48acc250`。
- 把 173 个器件平移 (+800, −800) µm，反向平移后 103 网全部逐段一致。平移 (+137, −83) µm 时只有 BOOT6 走线不同，少 9 步，投影少 1 段。把参与交换的两网改名后，忽略名称，全板铜一致。三项均 103 网连通、90 对配长通过。这些是同板扰动，未增加独立板型数。
- [控制层复算](../output/bus-study/swap-controls.json)依次连通 87、79、103、96、92 网，只有第 5 层方案改变。[两组介质、两组间距和一组孔盘](../output/bus-study/swap-screen.json)依次连通 99、98、96、95、76 网，与前两份程序的五张对照铜版逐一一致。第一组多扣 4 步。两组间距的必需网和 440 µm 孔盘的 76 项配长失败仍保留。
- [供电版](../output/bus-study/taplink-composition.json)和[联合版](../output/bus-study/swap-composition.json)各用本版程序重建两层 MCU、四路 ADC、CAN、RS485 模块组合。26 个交付文件和回执均与原包逐字节一致。此项仅验证交付回归。

**代价和下一处瓶颈。** 比补线版多 4 孔、11 个投影中断段、3 个远地孔及 3.642 mm 未用孔壁。A10、A12、A7、A8、BA0、BA2、CS_N 仍开路。在两个版本中只看这七网，按每端 44 种引出方式可同时分配不同孔心的端子数从 5 降为 2。六个端子各失去一个孔心，其中三个端子失去最后一个。14 端中 11 端没有现成引出孔。此项是固定铜上的局部指标，保留前版便于比较其他方案。

[单网移除复查](../output/bus-study/swap-donor.json)覆盖 63 条普通网和 16 条供电、地与参考网。只允许一条普通网让路时，A3、RESET_N、RTC_POR_N 共释放 4 组通道，都与原网争用只能容纳一个孔的必经区域。单独移去 GND 或 MPU 可以使 BA0 在区域图中可达，尚未恢复两网各自的供电连接。GND 余 10 步，MPU 余 0 步。

[两条普通网联合移除](../output/bus-study/swap-joint.json)从 63 条普通网的 1,953 种配对出发，保留所有焊盘、配长、供电与参考铜。先计算每个候选引出段和孔位的全部阻挡者，按两端都能单独引出的条件筛选。即使只需一条网让路，也把它与其他普通网联合移动的情形逐一纳入。193 对通过初筛，对应 258 组目标和让路信号。每组检查目标及两网的全部端子。独立检查从存档的孔区与导体区域相邻关系重建图，逐网复核割点及两处同时移除时的连通性。

|剩余信号|适用的两网组合|争用一处单孔区域|三网争用两处单孔区域|
|---|---:|---:|---:|
|A10|3|3|0|
|A12|4|4|0|
|A7|0|0|0|
|A8|4|4|0|
|BA0|123|121|2|
|BA2|62|61|1|
|CS_N|62|60|2|
|合计|258|253|5|

判据基于两个不同普通贯孔的最小孔心距 754 µm。区域包围盒的对角线严格小于该间距时，区域至多容纳一个孔。若删掉两个这样的区域后，三条网各自至少有一对端子不通，则至少需要三个不同孔，两个区域最多容纳两个。仅做单区域检查会漏掉最后 5 例。A7 在引出初筛即无法通过。独立离线计算耗时 65.240 秒，使用四个工作进程，无新增引擎调用。结果限于这份铜图、44 种单端引出和近似区域图。不能由此断言连续几何无解、其他工艺无解或三网调整无解。

## 地和供电能否接回

[供电复查](../output/bus-study/swap-support.json)沿用 103 网原铜，不改变求解预算。重新移开 16 条地、供电和参考网各自的铜，保留焊盘，与[单网释放档案](../output/bus-study/swap-donor.json)逐项比较。只有 GND 和 MPU 能给开路信号提供通道，目标都是 BA0。

- **MPU** 共有 17 个端子。BA0 和 MPU 各自在移除对方的区域图中可达，但都必须经过同一个孔区。该区包围盒约 9.945 × 0.020 µm，不能容纳两个孔心距至少 754 µm 的贯孔。单独增加 MPU 预算不能消除这项冲突。
- **GND** 先移开地线与地孔，允许所有可钻孔区接地。BA0 的 U1.C4 有两条可用引出方式，终点都是同一处。每次只放入其中一条短线及其过孔，再从所有可用孔区反查 226 个地端子。两次都只有 U1.B4 失去回到地层的通道。对这个端子重算 44 种引出，只有临时释放 A3 这一组最小普通网调整能提供孔心。A3 自身能否接回仍需共同求解。
- **开销** 原求解中未获采纳的联合搜索向 GND 扣了 25,393 步，其中 A12、BA2、A3、CKE 四次尝试均缺 U1.B4，合计 25,228 步。这是可以尝试提前筛掉的开销上界，尚未节省任何一步。独立供电复查用时 22.627 秒，无新增引擎调用。全量双网与供电合跑用时 80.927 秒，双网结果相同。

区域模型采用名义几何、近似多边形和有限引出。地层复查允许原网借用所有地焊盘并假设所有候选孔可直接接入整面地。通过可达性要求后仍需实际铜、配对回流、DRC、端子中心路径和完整制造回读。

## 两阶段程序和实际成本

[供电程序](../output/bus-study/taplink/cost.json)对应 `111fe471`，SHA-256 为 `575a4d590662c41faffbe61eccb09e9631a85aea904f7ac450d98ce39dc5a199`。[联合程序](../output/bus-study/swap/cost.json)为 `6fed37a2da23348ae0ba10519ff0bafb458841c5576195956cca2b6b4340309d`。各自冻结后详细冷算两次，仅外层耗时不同，默认简报的修订、连通与失败相符，均未写出 DDR 工程包。

|工程请求|调用数|每次输入字节 / Token|每次输出字节 / Token|各次秒|
|---|---:|---:|---:|---|
|[补线详细](../output/bus-study/taplink.json)|2|933 / 302|916,673 / 345,478|6.090、5.946|
|[联合详细](../output/bus-study/swap.json)|2|933 / 302|921,323 / 347,250|7.491、7.171|
|[补线简报](../output/bus-study/taplink-compact/cost.json)|1|919 / 298|1,984 / 650|5.939|
|[联合简报](../output/bus-study/swap-compact/cost.json)|1|919 / 298|1,985 / 651|8.771|

[同机串行简报](../output/bus-study/swap-cost.json)按原版、补线、联合、联合、补线、原版对称复算，三者各两次平均耗时 6.009、6.393、6.692 秒。联合版与原版相比每次仍为一次调用，同输入多 1 字节、1 Token、平均多 0.683 秒。样本少，未推断稳定速度。保留[两版对照](../output/bus-study/taplink-cost.json)。

|额外验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---:|---:|---:|
|[补线控制层](../output/bus-study/taplink-controls.json)|5|684,350 / 259,375|3,407,000 / 1,271,968|36.310|
|[补线优先级与恢复](../output/bus-study/taplink-priority.json)|3|411,086 / 155,890|2,092,471 / 781,549|17.775|
|补线限额|3|410,601 / 155,619|2,133,785 / 797,198|16.138|
|[补线工艺对照](../output/bus-study/taplink-screen.json)|5|684,338 / 259,370|3,383,520 / 1,262,119|28.766|
|补线两层组合|1|2,002 / 720|1,993 / 651|114.928|
|联合控制层|5|684,350 / 259,375|3,411,668 / 1,273,744|58.543|
|联合优先级与恢复|3|411,086 / 155,890|2,097,131 / 783,325|24.053|
|联合限额|2|273,734 / 103,746|1,430,917 / 534,760|18.892|
|联合工艺对照|5|684,338 / 259,370|3,384,694 / 1,262,551|38.475|
|平移及改名|3|410,624 / 155,626|2,151,490 / 804,087|17.963|
|联合两层组合|1|2,002 / 720|1,990 / 650|157.735|

## 在补孔结束后检查同层出口

[冻结程序](../output/bus-study/guarded/cost.json) SHA-256 为 `fb1be3184add4272c14d5809deeee80012c7da67eb1df13dd120c18b02502a90`。保留上次 [103 网铜版](../output/bus-study/swap/stdout.json)的全部走线、孔位、90 对配长与风险项。两次详细冷算都为 738,187 步。原来 768,203 步，少用 30,016 步，约 3.91%。单网 30,000、整板 1,500,000 步不变。仍缺 A10、A12、A7、A8、BA0、BA2、CS_N，仍未生成交付包。

[内核](../src/hdi/route/endpoints/bus/domains/augment/enclosure.rs)在桥接、供电补孔均已尝试，且只余一个表面阵列端子要接回时检查。格边两端必须都严格侵入同一个异网凸障碍的线宽与间距禁区，才判整条边封闭。合法的相切点保持开放。只要接触到已有端点或查完 128 格仍不能证明封闭，就继续原同层搜索。逐格计费，保留未接回记录，后续改铜仍可重新尝试。

用旧源码的独立调试副本在同层搜索前导出[中间铜图](../output/bus-study/enclose-scenes.json)，复用最终铜图中相同的线网。新程序逐次输出完整候选铜图摘要。独立脚本重建当时的候选并核对摘要，用向内收缩的障碍多边形检查焊盘所属的连续自由区域是否封闭、有无目标，再另算格数核账。证明范围仅覆盖固定铜图、当前表层与原有接点。五次都封闭，28 项负控均拒绝，见[复核结果](../output/bus-study/guarded.json)。

|尝试 / 需接回|原回接步数|补孔结束前已用|新检查格数|新总计|
|---|---:|---:|---:|---:|
|A12 / GND|5,205|209|13|222|
|BA2 / GND|5,927|211|14|225|
|A3 / GND|7,152|1,144|20|1,164|
|CKE / GND|6,944|266|36|302|
|CKE / VDDR|6,933|196|29|225|

五次少用 30,023 步。可参与搜索的线网增加后，RAS_N 多用 7 步。GND 的剩余额度从 10 增至 23,325，VDDR 从 18,979 增至 25,687。CKE 后续换孔仍成功。对[旧分层的初版试验](../output/bus-study/guarded-rejection.json)，87 网总数虽相同，接回 A2 却失去 WE_N，风险也上升。已限定在差分和配长相关网络全部通过时才启用，旧分层完整恢复原铜及 1,215,473 步。

[相邻限额和坐标对照](../output/bus-study/guarded-priority.json)中，738,510 步上限下，末次交换失败，实际用 738,211 步，恢复 102 网原铜。738,511 步上限成功，实际用 738,187 步。上限影响搜索时给各层的额度。两次平移与一次改名都保住 103 网。等优先级、显式半径、恢复自动分配分别为 97、98、103 网。[分层复验](../output/bus-study/guarded-controls.json)为 87、79、103、96、92 网。[单字段修改](../output/bus-study/guarded-screen.json)为 99、98、96、95、76 网。上述十次都与上版逐项同铜。[四通道采集、CAN 和 RS485 两层组合回归](../output/bus-study/guarded-composition.json)的收据及 26 个文件逐字节相同。

[对称顺序冷算](../output/bus-study/guarded-cost.json)中，新旧默认简报均为每次 1 调用，输入 919 字节 / 298 Token，输出 1,985 字节 / 651 Token。各两次均值为旧 5.229 秒、新 5.232 秒，未测出耗时改善。详细验收每次输入 933 字节 / 302 Token，输出从 921,323 字节 / 347,250 Token 增至 922,089 字节 / 347,592 Token，两次耗时 6.174、5.637 秒。各组控制另记在原始文件。复用现有端点、平面回接、预算、整板验证和独立多边形检查。相对 `17c3bfa0`，通用 Rust 含测试 +174/−44 行，板型专用代码 0 行，独立复核与控制 +149/−10 行。格式、离线全目标 Clippy 通过，Rust 758 通过、0 失败、1 忽略。

## 从仓库复验

使用已有验收环境，工作目录为仓库根。供电端口复核还用到 NumPy、SciPy 的稀疏直接求解。[完整输入](../output/bus-study/swap/input.json)和[默认简报输入](../output/bus-study/swap-compact/input.json)分别调用 `hardware_project`。详细结果仍应有 `written=false`。复验目录须是新目录。冷算工具按原输入限制为 8 个逻辑处理器、8 GiB、1,800 秒、零人工改板。

```powershell
$env:PYTHONUTF8 = "1"
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
$env:CARGO_PROFILE_RELEASE_LTO = "false"
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS = "64"
$env:CARGO_PROFILE_RELEASE_INCREMENTAL = "true"
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL = "2"
cargo build --locked --offline --release --jobs 4 --target-dir target/composition
$study = "output/bus-study"
$exe = "target/composition/release/aieda.exe"
python -B experiments/test_ddr_witness.py "$study/base" "$study/timing" --repeat "$study/timing-repeat" --compact "$study/timing-compact"
python -B experiments/test_ddr_witness.py "$study/timing" "$study/layers" --repeat "$study/layers-repeat" --compact "$study/layers-compact"
python -B experiments/test_ddr_witness.py "$study/layers" "$study/mesh" --repeat "$study/mesh-repeat" --compact "$study/mesh-compact"
python -B experiments/test_ddr_witness.py "$study/mesh" "$study/defer" --repeat "$study/defer-repeat" --compact "$study/defer-compact"
python -B experiments/test_ddr_witness.py "$study/defer" "$study/guard" --repeat "$study/guard-repeat" --compact "$study/guard-compact"
python -B experiments/test_ddr_witness.py "$study/guard" "$study/exit" --repeat "$study/exit-repeat" --compact "$study/exit-compact"
python -B experiments/test_ddr_witness.py "$study/exit" "$study/branch" --repeat "$study/branch-repeat" --compact "$study/branch-compact"
python -B experiments/test_ddr_witness.py "$study/exit" "$study/relay" --repeat "$study/relay-repeat" --compact "$study/relay-compact"
python -B experiments/test_ddr_witness.py "$study/relay" "$study/junction" --repeat "$study/junction-repeat" --compact "$study/junction-compact"
python -B experiments/test_ddr_witness.py "$study/relay" "$study/tree" --repeat "$study/tree-repeat" --compact "$study/tree-compact"
python -B experiments/test_ddr_witness.py "$study/tree" "$study/taplink" --repeat "$study/taplink-repeat" --compact "$study/taplink-compact"
python -B experiments/test_ddr_witness.py "$study/taplink" "$study/swap" --repeat "$study/swap-repeat" --compact "$study/swap-compact"
python -B experiments/test_ddr_witness.py "$study/swap" "$study/guarded" --repeat "$study/guarded-repeat" --compact "$study/guarded-compact" --sweep $exe
python -B experiments/test_ddr_witness.py "$study/timing" "$study/guarded" --sweep $exe
python -B experiments/ddr_reach_050.py --input "$study/layers/stdout.json" --out build/bus-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N
python -B experiments/ddr_reach_050.py --input "$study/mesh/stdout.json" --out build/bus-mesh-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N A2
python -B experiments/ddr_reach_050.py --input "$study/defer/stdout.json" --out build/bus-defer-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N A2 CKE
python -B experiments/ddr_reach_050.py --input "$study/guard/stdout.json" --out build/bus-guard-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N A2 CKE
python -B experiments/ddr_reach_050.py --input "$study/exit/stdout.json" --out build/bus-exit-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N A2 CKE
python -B experiments/ddr_reach_050.py --input "$study/relay/stdout.json" --out build/bus-relay-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N A2 CKE
python -B experiments/ddr_reach_050.py --input "$study/relay/stdout.json" --out build/bus-donor.json --release-each V18 MPU GND VDDR --donor-cuts
python -B experiments/ddr_reach_050.py --input "$study/relay/stdout.json" --out build/bus-relay-trees.json --release-each A18 CAP_VBB_MPU CAP_VDD_RTC CAP_VDD_SRAM_CORE CAP_VDD_SRAM_MPU CORE INT_LDO LDO2 MPU REF_DDR SYS V18 V33 VIN
python -B experiments/ddr_reach_050.py --input "$study/tree/stdout.json" --out build/bus-tree-donor.json --release-each A18 CAP_VBB_MPU CAP_VDD_RTC CAP_VDD_SRAM_CORE CAP_VDD_SRAM_MPU CORE GND INT_LDO LDO2 MPU REF_DDR SYS V18 V33 VDDR VIN --donor-cuts
python -B experiments/ddr_reach_050.py --input "$study/taplink/stdout.json" --out build/bus-taplink-donor.json --release-each A18 CAP_VBB_MPU CAP_VDD_RTC CAP_VDD_SRAM_CORE CAP_VDD_SRAM_MPU CORE GND INT_LDO LDO2 MPU REF_DDR SYS V18 V33 VDDR VIN --donor-cuts
python -B experiments/ddr_reach_050.py --input "$study/swap/stdout.json" --out build/bus-swap-donor.json --release-each A18 CAP_VBB_MPU CAP_VDD_RTC CAP_VDD_SRAM_CORE CAP_VDD_SRAM_MPU CORE GND INT_LDO LDO2 MPU REF_DDR SYS V18 V33 VDDR VIN --donor-cuts
python -B experiments/ddr_reach_050.py --input "$study/swap/stdout.json" --out build/bus-swap-joint.json --joint-cuts
python -B experiments/ddr_reach_050.py --input "$study/swap/stdout.json" --out build/bus-swap-support.json --support-cuts
python -B -m unittest test_ddr_witness.DonorCuts -v
```

```powershell
@'
from pathlib import Path
from common_024 import read
from cold_052 import cold
from test_ddr_witness import recovery_budget, reject, replay_board_edits, w
exe = Path("target/composition/release/aieda.exe").resolve()
d = Path("output/bus-study")
previous = read(d/"mesh/stdout.json")["design"]["solution"]
checkpoint = read(d/"mesh-tail-checkpoint.json")["result"]
assert recovery_budget(previous, checkpoint) == read(d/"tail-cost.json")["ledger"]
earlier, rejected = [read(d/name/"stdout.json") for name in ("defer", "trim")]
reject("unprotected_reduction", "lost fallback site", lambda: w.compare(earlier, rejected), {})
for label in ("initial", "repeat", "compact"):
    case = "swap-compact" if label == "compact" else "swap"
    cold(exe, read(d/case/"input.json"), Path("build/bus-replay")/label)
actual = replay_board_edits(d/"swap", d/"swap-screen.json", exe)
assert [r["after"] for r in actual["rows"]] == [r["after"] for r in read(d/"guarded-screen.json")["rows"]]
assert read("build/bus-swap-joint.json") == read(d/"swap-joint.json")
assert read("build/bus-swap-support.json") == read(d/"swap-support.json")
'@ | python -B -
python -B experiments/test_ddr_witness.py "$study/swap" build/bus-replay/initial --repeat build/bus-replay/repeat --compact build/bus-replay/compact
```

从 `66641f15` 至本轮分层方案，通用总线路由及测试 +340/−2 行，DDR 接入及测试 +66/−31 行，独立复核与反例 +552/−22 行。复用结构化板图、总线搜索、计量、简报、冷算与铜几何检查。没有加入新板型入口、题目关键词、预填坐标或固定走线路径。

相对 `e2e7697f`，排序调整与单元测试的通用 Rust 代码 +99/−2 行，板型专用代码 0 行，独立验证与控制试验 +205/−9 行。`cargo fmt --all --check`、离线 Clippy 全目标无警告，Rust 全量 750 通过、0 失败、1 忽略。复用同一见证入口，显式求解输入相同时验证优先级修改和恢复，层表不同时验证控制层。

相对 `d0ab091a`，延后直连的通用 Rust 代码 +21/−1 行，板型专用代码 0 行，阶段账本、复核及反例 +178/−3 行。复用 `recover::after` 和 `ddr_aperture_052.details`。全量 Rust 仍为 750 通过、0 失败、1 忽略。保留各版原始输出。前一程序的 804,243 步复算和两项账本负控可在 `d0ab091a` 程序上配合当前验证脚本，用 `layers` 对 `mesh` 运行 `--sweep`。上面命令在新程序上回读已保存的账本截点。

相对 `3537cc88`，共享孔保护和孔间段缩短的通用 Rust 代码 +193/−8 行，板型专用代码 0 行，独立验证与反例 +163/−3 行。复用已有网格、整板复核和端点可达性检查，新增投影区间长度与逐端子孔心选项检查。Rust 750 通过、0 失败、1 忽略。

相对 `fd501018`，重选两端引出的通用 Rust 代码含测试 +242/−95 行，板型专用代码 0 行，独立复核及反例 +138/−6 行。Rust 751 通过、0 失败、1 忽略。复演排序、延后直连、保护孔位三个版本的独立检查，分别拒绝 20、26、27 项。

相对 `61dd2cd9`，通用总线内核 +225/−0 行，板型专用代码 0 行，独立复核、可达性分析与反例 +381/−16 行。Rust 751 通过、0 失败、1 忽略，另有 3 个区域图测试通过。重选版的两次相邻限额控制可在 `61dd2cd9` 的程序上用 `guard` 对 `exit` 回放，`5cfe6677` 的四次控制使用 `exit` 对 `relay`。

相对 `5cfe6677`，通用 Rust 代码含测试 +438/−11 行，板型专用代码 0 行，独立验证与反例 +282/−11 行。复用原有候选搜索、按网计量、冷算脚本、独立铜图与单变量试验数据。没有扩展板型。Rust 全量 753 通过、0 失败、1 忽略，格式、离线全目标 Clippy 及 4 项独立区域图测试通过。原始失败、冷算与复验档案都保留。

相对 `5a83e9ab`，通用 Rust 内核和测试 +588/−27 行，其中供电改动 +261/−27 行，联合引出 +327/−0 行。板型专用 Rust 代码 0 行。独立复核、区域分析及反例第一阶段 +737/−32 行，供电复查另加 +139/−2 行。复用原入口、供电图、通孔工艺、逐网计量、网格搜索、整板验证和既有验收脚本。Rust 两阶段全量分别 755、756 通过，均 0 失败、1 忽略，格式和离线 Clippy 全目标通过。独立区域图测试 9 项通过。可用 `5a83e9ab` 的程序回放 `relay` 对 `tree` 的限额，用 `111fe471` 的程序回放 `tree` 对 `taplink` 的限额，均在当前验证脚本中附加 `--sweep`。

## 下一阶段的可执行计划

1. **提前保护关键地端子，联合分配引出孔。** 从 A3、BA0 与 U1.B4 的冲突开始，在原有候选选择阶段保留供电回接通道。先验证引出与回接，再花预算搜索长主干。对未保留备选孔和保留备选孔两种顺序做冻结对照，记录实际节省、误拒以及能否增加连通。对 102 网和 103 网两份原铜分别评估，避免假定最新铜适合所有后续修改。维持单网 30,000 步、整板 1,500,000 步、零人工改板，至少保住 103 网和 90 对配长。失败全计费并恢复原铜。
2. **独立回流与电气。** 优先比较保留 L5 地与增加信号层时的回流、孔壁和未测区域。连通后再做阻抗、时钟角点、飞行时间、电源与测试接入，保留明确失败。只有全板连通、完整交付及同修订独立回读才能进入相应级别复验。
3. **同步推进制造证据。** [USB 图纸与阻断](project-067.md)复核仍缺全深度定位配合，另一无柱器件要求 0.80 mm 板且阻焊桥只余 50 µm，未满足 100 µm 要求。第 9 题需同工艺的残铜、孔位、镀层及阻焊套准。第 15 题需八层叠层和混装配合。按器件、板厚和工艺联合选择，有来源再复算。保留 USB 温升和综合板模拟误差失败。
4. **组合设计回归。** 用现有模块声明覆盖通道数、接口改变、局部编辑和回滚，保持默认简报与详细验证分账。维持[原分级规则](acceptance-stages-060.md)、正式 Windows 门槛及盲题封存。

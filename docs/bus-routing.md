# 总线几何实验与后续研发

截至本次开发分支复验，[公开成绩](validation-071.md)保持 L3 正式 6/10，定向通过待复验 0。L1、L2 各 9/10，L4 为 0/10。原合同 3 FAIL、6 UNKNOWN、1 UNSUPPORTED。两块公开板有完整修改及回滚记录。本实验继续使用[第 11 题原始请求](../output/bus-study/layers/input.json)，保留全部 110 网和 90 对约束。板子仍有开路，未交付工程包，继续 FAIL。

## 从同一份需求到不同铜版

|档案|板 / 铜摘要前八位|严格 / 物理连通|配长通过 / 超差 / 未测|展开|过孔|投影中断段 / 远地孔 / 信号未用孔壁 µm|
|---|---|---|---|---:|---:|---|
|[起点](../output/bus-study/base/stdout.json)|104fe455 / 4a135e7f|80 / 87|66 / 6 / 18|1,215,452|435|842 / 219 / 207,185|
|[共同配长](../output/bus-study/timing.json)|104fe455 / 4be113c0|87 / 87|72 / 0 / 18|1,215,473|435|842 / 219 / 209,393|
|[重新分层](../output/bus-study/layers.json)|f2b8bd69 / 7c4a4e20|97 / 97|90 / 0 / 0|790,419|455|904 / 236 / 225,752|
|[控制线排序](../output/bus-study/mesh.json)|f2b8bd69 / b388e74d|98 / 98|90 / 0 / 0|811,561|457|909 / 237 / 227,934|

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
|[起点详细](../output/bus-study/base/cost.json)|933 / 302|884,027 / 333,134|7.577|
|[共同配长详细](../output/bus-study/timing/cost.json)|933 / 302|883,830 / 333,037|8.142|
|[分层详细](../output/bus-study/layers/cost.json)|933 / 302|892,540 / 336,169|5.171|
|[分层详细复算](../output/bus-study/layers-repeat/cost.json)|933 / 302|892,540 / 336,169|4.834|
|[排序详细](../output/bus-study/mesh/cost.json)|933 / 302|896,067 / 337,580|5.944|
|[排序详细复算](../output/bus-study/mesh-repeat/cost.json)|933 / 302|896,067 / 337,580|5.795|

配长和分层程序均用不同目录连续做两次详细冷算，只允许最外层耗时变化。简报额外输出层用途和回流压力，增加 43 个输出 Token。完整程序 SHA-256 见每行成本文件的 `engine`。耗时为单次观测，未估计稳态加速比。五次额外显式求解合计 26.340 秒，输入 684,350 字节、259,375 Token，输出 3,381,280 字节、1,261,964 Token。[跨板回归](../output/bus-study/composition.json)用同一程序重建四路 ADC 加双总线板，26 份交付文件及回执逐字节一致。

本次排序程序 SHA-256 为 `eaa8a46efae2126b121bc573b693dfba8c98a096e375df189cf6333c60ba0c17`。相比上一步日常响应字节持平，少 1 个 Token，单次耗时增加 0.946 秒。[同一程序跨板复验](../output/bus-study/mesh-composition.json)重建四路 ADC、CAN、RS485 两层板，26 份文件与回执均逐字节一致。单次 101.683 秒，输入 2,002 字节 / 720 Token，输出 1,999 字节 / 652 Token。

|新程序额外显式验证|调用数|输入字节 / Token|输出字节 / Token|秒|
|---|---:|---|---|---:|
|[控制层复验](../output/bus-study/mesh-controls.json)|5|684,350 / 259,375|3,386,350 / 1,264,048|29.536|
|[优先级修改与恢复](../output/bus-study/priority.json)|3|411,086 / 155,890|2,071,821 / 773,629|18.534|
|[几何单项变更](../output/bus-study/deck-screen.json)|5|684,338 / 259,370|3,370,192 / 1,257,262|24.324|

## 从仓库复验

使用已有验收环境，工作目录为仓库根。[完整输入](../output/bus-study/layers/input.json)和[默认简报输入](../output/bus-study/layers-compact/input.json)分别调用 `hardware_project`。详细结果仍应有 `written=false`。复验目录须是新目录。冷算工具按原输入限制为 8 个逻辑处理器、8 GiB、1,800 秒、零人工改板。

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
python -B experiments/test_ddr_witness.py "$study/layers" "$study/mesh" --repeat "$study/mesh-repeat" --compact "$study/mesh-compact" --sweep $exe
python -B experiments/test_ddr_witness.py "$study/timing" "$study/mesh" --sweep $exe
python -B experiments/ddr_reach_050.py --input "$study/layers/stdout.json" --out build/bus-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N
python -B experiments/ddr_reach_050.py --input "$study/mesh/stdout.json" --out build/bus-mesh-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N A2
```

```powershell
@'
from pathlib import Path
from common_024 import read
from cold_052 import cold
exe = Path("target/composition/release/aieda.exe").resolve()
d = Path("output/bus-study")
for label in ("initial", "repeat", "compact"):
    case = "mesh-compact" if label == "compact" else "mesh"
    cold(exe, read(d/case/"input.json"), Path("build/bus-replay")/label)
'@ | python -B -
python -B experiments/test_ddr_witness.py "$study/layers" build/bus-replay/initial --repeat build/bus-replay/repeat --compact build/bus-replay/compact
```

从 `66641f15` 至本轮分层方案，通用总线路由及测试 +340/−2 行，DDR 接入及测试 +66/−31 行，独立复核与反例 +552/−22 行。复用结构化板图、总线搜索、计量、简报、冷算与铜几何检查。没有加入新板型入口、题目关键词、预填坐标或固定走线路径。

相对 `e2e7697f`，排序调整与单元测试的通用 Rust 代码 +99/−2 行，板型专用代码 0 行，独立验证与控制试验 +205/−9 行。`cargo fmt --all --check`、离线 Clippy 全目标无警告，Rust 全量 750 通过、0 失败、1 忽略。复用同一见证入口，显式求解输入相同时验证优先级修改和恢复，层表不同时验证控制层。

## 下一阶段的可执行计划

1. **先争取接回开路，守住 90 对和全部必需网。** [独立几何筛查](../output/bus-study/reach.json)在每端 44 种表面引出模式下，26 个端子最多匹配 9 个不同孔心。允许连续通道后，保留其他网络时只有 WE_N 得到乐观通路，单网剩余 0 步。整板尚余 709,581 步。已完成首次通道分配与主干排序试验。临时撤掉 A13 或 RAS_N 时各有 6 个乐观候选，包含 WE_N。试验须同时恢复受影响网络，逐网扣费、整板复算，旧网丢失和回流变化单列。撤铜只用于定位瓶颈。新的[98 网筛查](../output/bus-study/mesh-reach.json)显示，24 个开路端子在同一模板下最多匹配 7 个孔心。WE_N 仍是唯一有乐观通路的网络，A0、BA0、WE_N 单网余额均为 0，全板余 688,439 步。下一步先按阶段拆分这三网的消耗，在原额度内保留末段引出与恢复预算。再尝试联合调整共用通道的普通信号及其供电孔，要求保住 98 网与全部 90 对，同时复核回流和供电铜差异。
2. **独立回流与电气。** 优先比较保留 L5 地与增加信号层时的回流、孔壁和未测区域。连通后再做阻抗、时钟角点、飞行时间、电源与测试接入，保留明确失败。只有全板连通、完整交付及同修订独立回读才能进入相应级别复验。
3. **同步推进制造证据。** [USB 图纸与阻断](project-067.md)复核仍缺全深度定位配合，另一无柱器件要求 0.80 mm 板且阻焊桥只余 50 µm，未满足 100 µm 要求。第 9 题需同工艺的残铜、孔位、镀层及阻焊套准。第 15 题需八层叠层和混装配合。按器件、板厚和工艺联合选择，有来源再复算。保留 USB 温升和综合板模拟误差失败。
4. **组合设计回归。** 用现有模块声明覆盖通道数、接口改变、局部编辑和回滚，保持默认简报与详细验证分账。维持[原分级规则](acceptance-stages-060.md)、正式 Windows 门槛及盲题封存。

# 总线几何实验与后续研发

截至本次开发分支复验，[公开成绩](validation-071.md)保持 L3 正式 6/10，定向通过待复验 0。L1、L2 各 9/10，L4 为 0/10。原合同 3 FAIL、6 UNKNOWN、1 UNSUPPORTED。两块公开板有完整修改及回滚记录。本实验继续使用[第 11 题原始请求](../output/bus-study/layers/input.json)，保留全部 110 网和 90 对约束。板子仍有开路，未交付工程包，继续 FAIL。

## 从同一份需求到不同铜版

|档案|板 / 铜摘要前八位|严格 / 物理连通|配长通过 / 超差 / 未测|展开|过孔|投影中断段 / 远地孔 / 信号未用孔壁 µm|
|---|---|---|---|---:|---:|---|
|[起点](../output/bus-study/base/stdout.json)|104fe455 / 4a135e7f|80 / 87|66 / 6 / 18|1,215,452|435|842 / 219 / 207,185|
|[共同配长](../output/bus-study/timing.json)|104fe455 / 4be113c0|87 / 87|72 / 0 / 18|1,215,473|435|842 / 219 / 209,393|
|[重新分层](../output/bus-study/layers.json)|f2b8bd69 / 7c4a4e20|97 / 97|90 / 0 / 0|790,419|455|904 / 236 / 225,752|

**原地平面方案。** [通用配长](../src/hdi/route/endpoints/bus/timing/relief.rs)按已测邻居求允许长度区间，复用整段换层和补长。只调整普通二端信号，允许把冲突的单条非配长信号绕行拉直。排除电源、参考、时钟差分、特殊孔及变宽线作为让路者。候选须通过整板几何、连通和未舍入的配对检查，保持之前已合格的网与约束。失败尝试仍记账。

本例拉直 WE_N，DQ7 在两现有贯孔间由 L3 转至 L6，长度从 30,850.357 降至 28,642.357 µm，再补 1,380 µm，落在 29,615 至 30,430 µm 的整数搜索区间。DQ7 用 20 步，WE_N 用 1 步。DQ7 未用孔壁由 478 增至 2,686 µm。原铜与新铜都保留，19 个负控覆盖修订、孔壁、接触层、计费和配长记录。

**新分层方案。** [层分配](../src/hdi/route/endpoints/bus/layers.rs)在自动生成的板上检查内层信号层数量与需配长的差分组数。当两者恰好相等且有额外地层时，优先给控制线留出内层。保持紧邻外表面的两层地、所有声明的差分参考层和供电层。已有锁定信息或探针时不改变地层。只接入完整工程综合，显式 `solve` 和原 `ddr_controller` 的层表保持原义。

本次 L5 从 GND 改为信号，L2、L7 保持 GND，L4 保持 VDDR。重新编译板并完成一次有预算约束的全板求解。需求、网表、引脚、摆放、介质、铜厚、线宽 110 µm、间距 104 µm、贯孔工具 / 成孔 / 盘径 254 / 214 / 460 µm 均保持。内层参考改变，需独立看待板修订。90 对已测最大长度差 628 µm，几何上限 635 µm。

- 新连通 A13、A4、A5、BA1、BOOT6、DQ10、DQ5、POR_N、RAS_N、RESET_N、VTP、ZQ。A8 和 WE_N 在本次重布后开路。
- 剩余 A0、A10、A12、A2、A3、A6、A7、A8、BA0、BA2、CKE、CS_N、WE_N。总预算 1,500,000，单网 30,000。A0、BA0 和 WE_N 已耗尽各自额度。
- [独立复核](../experiments/ddr_witness.py)重建中心线、过孔使用层和残桩，检查 97 网、2,093 段、455 孔的名义几何、回流投影、配长和预算。20 个负控包含层图、假回流结论、隐藏开路和预算变更。原 v0.68、v0.69 见证另行回放，分别拒绝 17 和 27 项。
- 回流投影包含自身反焊盘，远地孔按 1.5 mm 半径统计。新分层相对起点多 62 个中断段、17 个远地孔和 18.567 mm 未用孔壁。以上没有证明 25 ps 飞行时间、阻抗或实际回流质量。400.008 MHz 角点超过 400 MHz，控制器及存储器角点阻断保留。无完整电源、测试、CAM、实物及认证证据。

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
|[起点详细](../output/bus-study/base/cost.json)|933 / 302|884,027 / 333,134|7.577|
|[共同配长详细](../output/bus-study/timing/cost.json)|933 / 302|883,830 / 333,037|8.142|
|[分层详细](../output/bus-study/layers/cost.json)|933 / 302|892,540 / 336,169|5.171|
|[分层详细复算](../output/bus-study/layers-repeat/cost.json)|933 / 302|892,540 / 336,169|4.834|

两个新程序均用不同目录连续做两次详细冷算，只允许最外层耗时变化。简报额外输出层用途和回流压力，增加 43 个输出 Token。完整程序 SHA-256 见每行成本文件的 `engine`。耗时为单次观测，未估计稳态加速比。五次额外显式求解合计 26.340 秒，输入 684,350 字节、259,375 Token，输出 3,381,280 字节、1,261,964 Token。[跨板回归](../output/bus-study/composition.json)用同一程序重建四路 ADC 加双总线板，26 份交付文件及回执逐字节一致。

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
python -B experiments/test_ddr_witness.py "$study/timing" "$study/layers" --repeat "$study/layers-repeat" --compact "$study/layers-compact" --sweep $exe
python -B experiments/ddr_reach_050.py --input "$study/layers/stdout.json" --out build/bus-reach.json --release-each V18 MPU GND VDDR WAKE_N A4 A13 RAS_N RESET_N
```

```powershell
@'
from pathlib import Path
from common_024 import read
from cold_052 import cold
exe = Path("target/composition/release/aieda.exe").resolve()
d = Path("output/bus-study")
for label in ("initial", "repeat", "compact"):
    case = "layers-compact" if label == "compact" else "layers"
    cold(exe, read(d/case/"input.json"), Path("build/bus-replay")/label)
'@ | python -B -
python -B experiments/test_ddr_witness.py "$study/timing" build/bus-replay/initial --repeat build/bus-replay/repeat --compact build/bus-replay/compact
```

从 `66641f15` 至本轮分层方案，通用总线路由及测试 +340/−2 行，DDR 接入及测试 +66/−31 行，独立复核与反例 +552/−22 行。复用结构化板图、总线搜索、计量、简报、冷算与铜几何检查。没有加入新板型入口、题目关键词、预填坐标或固定走线路径。

## 下一阶段的可执行计划

1. **先争取接回开路，守住 90 对和全部必需网。** [独立几何筛查](../output/bus-study/reach.json)在每端 44 种表面引出模式下，26 个端子最多匹配 9 个不同孔心。允许连续通道后，保留其他网络时只有 WE_N 得到乐观通路，单网剩余 0 步。整板尚余 709,581 步。优先在首次布线前根据端点争用预留孔位与搜索预算。临时撤掉 A13 或 RAS_N 时各有 6 个乐观候选，包含 WE_N。试验须同时恢复受影响网络，逐网扣费、整板复算，旧网丢失和回流变化单列。撤铜只是定位瓶颈，不能当作已连通。
2. **独立回流与电气。** 优先比较保留 L5 地与增加信号层时的回流、孔壁和未测区域。连通后再做阻抗、时钟角点、飞行时间、电源与测试接入，保留明确失败。只有全板连通、完整交付及同修订独立回读才能进入相应级别复验。
3. **同步推进制造证据。** [USB 图纸与阻断](project-067.md)复核仍缺全深度定位配合，另一无柱器件要求 0.80 mm 板且阻焊桥只余 50 µm，未满足 100 µm 要求。第 9 题需同工艺的残铜、孔位、镀层及阻焊套准。第 15 题需八层叠层和混装配合。按器件、板厚和工艺联合选择，有来源再复算。保留 USB 温升和综合板模拟误差失败。
4. **组合设计回归。** 用现有模块声明覆盖通道数、接口改变、局部编辑和回滚，保持默认简报与详细验证分账。维持[原分级规则](acceptance-stages-060.md)、正式 Windows 门槛及盲题封存。

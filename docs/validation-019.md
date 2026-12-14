# 0.19 数值验收与性能复现

本次评估区分线性方程求解误差、网格差异、等效模型假设以及实物预测误差。软件可以核实前两项。接触电阻、介电频散、实际叠层及去耦参数尚无本板实测，不能给出绝对预测误差界。详见[模型与边界](architecture-019.md)、[四组工程](boards-019.md)、[结果清单](../output/v0.19.0/inventory.json)。

## 固定判据与未通过项

[冻结输入](../examples/em19/oracles.json)由独立脚本生成，种子 190018，SHA-256 为 `92465227630e0275fd55bf65bdeb27e9d02126b16f2fec03ade30ed5bca4d538`。保存输入、预期、误差及工程门限。重复执行生成器先比对文件字节。保留[完整逐例结果](../output/v0.19.0/cases.json)及[汇总](../output/v0.19.0/verification.json)。固定组通过 **248/260**。

|用例|通过/总数|预期依据|
|---|---:|---|
|均匀传输线|48/48|均匀线多次反射与传播|
|端接|32/32|阻抗变换|
|开路残桩|20/20|支路导纳|
|Touchstone|24/36|预置复数及端口位置|
|共享电源|28/28|公共支路与独立支路|
|旁路电容|32/32|等效复阻抗|
|平面电容|24/24|平行板解析|
|IBIS|24/24|构造的模型、工况和已知单位|
|异常输入|16/16|拒绝错误格式与顺序|

通过组中 232 项含数值。每项取最坏的 `abs(观测−预期)/(atol + rtol × abs(预期))`，1 为接受门限。中位 1.38×10⁻⁸，P95 5.30×10⁻⁷，最大 1.07×10⁻⁴。剩余 16 项为错误阻断。解析简例和语法测试无法代表复杂互连精度。

**12 项失败均为 `touchstone-113` 至 `touchstone-124`。** 初版预期把 S2P 第二个复数当成 S12。常规双端口排列为 S11、S21、S12、S22，详见 [Touchstone 2.0 的 Two-Port Data Order 定义](https://ibis.org/touchstone_ver2.0/touchstone_ver2_0.pdf)。保留原始判据与失败清单。另用 scikit-rf 2.3.0 读取相同文件并复查原生写出的文件，[36/36 一致](../output/v0.19.0/order.json)，最大复数绝对差 1.11×10⁻¹⁶。发布检查允许这组已定位的历史差异，其他失败阻断发布。独立读写、补充计算和回归均单列，不回填冻结分数。

## 独立交叉验证

- [32 组级联](../output/v0.19.0/cascade.json)全部通过。与 scikit-rf 对照，S、Z、Y 各元素最大绝对差分别约 1.64×10⁻¹³、1.29×10⁻¹¹ Ω、1.61×10⁻¹³ S。
- [34 组时域与模式对照](../output/v0.19.0/time_checks.json)全部通过。16 组阻抗阶跃误差最大约 0.000320，门限 0.001。18 组匹配延迟线混模变换误差低于 10⁻¹⁰。
- [截面独立双线性四边形有限元](../output/v0.19.0/galerkin.json)与原生有限体积法比较。1000 × 400 µm，均匀 εr = 3.8，上下接地，两个 140 µm 导体位于 y = 200 µm。20、10、5 µm 网格的 C、L 矩阵元素最大相对差约 6.066%、2.825%、1.364%。以 6% 为限，**粗档失败，合计 2/3**。应复核弱耦合小元素及边界离散，未覆盖三维过孔过渡。
- 用 SciPy 稀疏直接法求解引擎导出的 2 mm 档算子，[原始 A](../output/v0.19.0/scipy.json)与[候选 E](../output/v0.19.0/independent.json)端口压降最大相对差分别约 2.31×10⁻¹¹、2.65×10⁻¹¹。共享几何离散与接触模型，独立性限于代数求解。另以外部解析器回读 A–E 的制造文件及 35 处目标铜段。原始中断跟踪、阻抗与新位置核对分别保存，见[逐项追踪](../output/v0.19.0/cluster/tracking.json)。
- 按 [IBIS 7.2](https://ibis.org/ver7.2/ver7_2.pdf) 的受限子集读取 [TI SN74LVC1G17](https://www.ti.com/product/SN74LVC1G17) 的 [SCEM299](https://www.ti.com/lit/zip/scem299)。`LVC1G17_DCK` 的 4 脚输出和 2 脚输入，3.3 V 模型各取 typ、min、max，[六个绑定](../output/v0.19.0/vendor.json)均能读取。保留未覆盖的 Cref、Rref、Vmeas、Vref 等。仅验证解析与绑定，未证明非线性收发器的时域行为。原厂文件未打包。
- Rust 调试与优化构建各通过 184 项，包含原有 173 项。历史定向组按原分母分别为 154/154、198/198、238/238。独立覆盖不足的多干扰源相位、去耦实际装配寄生、回流阻抗与 EMC 辐射风险保留工程假设。没有实物或认证结果。

## 同一物理端口的网格差异

[主板 A](../output/v0.19.0/cluster/A/pi.json)的 5 V 工况，四路各 0.137058 A，铜温度 40 °C，孔壁 20 µm，接触直径 300 µm。以等势接触盘固定边界，逐端口比较联合供电与回流压降。局部细分后网格尺寸不均。下表的 h 是请求的尺寸参数。

|h µm|未知量|最差压降 mV|各端口相邻档最大变化|
|---:|---:|---:|---:|
|2400|217979|2.18228|首档|
|1600|239436|2.18608|0.17704%|
|1000|313020|2.18928|0.18013%|
|650|502346|2.19615|0.44002%|

最差端口稳定在 `N1_U2.1`。五方案均满足连续两次各端口变化 < 1% 及守恒条件。A 最细档电流残差约 9.56×10⁻¹² A，电流平衡差约 6.33×10⁻¹¹ A，功率差约 4.95×10⁻¹⁶ W。最后一次变化增大，不能推出单调收敛或真值误差小于 1%。0.18 中心点注流得到约 2.512 mV，边界模型已变，不能将差异当成优化收益。角点峰值与面积平均单列。E 相对 A 的压降差与网格变化量同量级，排序可信度有限。


## 运行成本

[原始逐次数据](../output/v0.19.0/bench.json)来自同机 Windows 11 26300，Intel64 Family 6 Model 151，16 个逻辑线程。MCP 使用同一进程，首次调用保留。CLI 包含新进程与板源求解。P50 为中位数，P95 为向上取整的样本分位，小样本中与最慢一次相同。没有删异常值。后台测试和系统负载可能影响耗时。

|任务|次数|P50 ms|P95 和最大 ms|最大输出 B|
|---|---:|---:|---:|---:|
|F405 单截面|7|2.692|12.108|1210|
|六线宽反求|7|5.774|23.763|1454|
|三导体截面|7|23.469|28.053|1015|
|USB 双路径|7|7.013|31.772|1712|
|129 点 S 参数|7|3.218|6.851|988|
|含时域|7|4.389|9.360|1350|
|双端口 PDN|7|3.389|4.740|998|
|F405 回流|7|12.995|13.319|1456|
|F405 全板 IR 详情|7|12.841|19.750|269332|
|4 路板两个重布分支及物理复验|3|150.822|151.052|475|
|0.18 原网格 CLI|2|28883.930|29340.318|142772|
|0.19 同条件原网格 CLI|2|27754.294|28765.460|142772|
|0.19 三角元 1000 µm|3|15348.784|16665.898|1749|
|0.19 三角元自动停止|2|35040.303|35861.361|1959|

- 单截面命中 6/7。MCP 物理测试进程峰值约 50.96 MiB，增量搜索进程约 26.59 MiB。全板 IR 含几何详情，未逐条求出全部发送和接收端组合。完整主板的每组端到端耗时另见工程表，未做重复分位估计。
- 原网格两版均为 653133 个未知量、3265195 个非零元、2536 次迭代，峰值约 284.16 和 285.37 MiB。复测环境中的 0.18 数字与历史 22.7 s 有差别，本次按同机复测值比较。
- 三角元 1000 µm 档为 313020 个未知量、2048630 个非零元、1789 次迭代。单档峰值约 146.29 MiB，自动模式三档约 147.36 MiB。自动模式给出逐档差异，工程报告另强制执行第四档。两种离散和端口条件不同。新可执行文件 8527872 B，原版 7834624 B，增加 693248 B。

## 复现步骤

只运行软件时解压便携包，按[命令示例](protocol-019.md)操作即可。以下为从源码重做完整开发验证的流程。使用 Windows x64、PowerShell 7、Rust 和 Python 3.13。独立对照环境需安装 NumPy、SciPy、scikit-rf 2.3.0、Shapely 2、psutil、trimesh、Gerbonara、Playwright 和本机 Edge。这些工具都不进入计算运行时。

从历史便携包提取 0.17 与 0.18 的 `dist/aieda.exe`，分别放入 `build/pcb18/base.exe` 与 `build/em19/base.exe`。需要全量复核时按原厂许可将上文 TI 原始压缩包保存为 `build/em19/scem299.zip`。本次内部 .ibs 的 SHA-256 为 `8527b05e1cfdb3507e36ebcd046f7354700294847aa33ca81577882b3314548a`。缺少文件会记录为缺失并且无法通过最终绑定复验。

请在干净源码目录运行。输出放在临时工作区，保留发行时快照。部分工程导出需要空目标目录。命令采用仓库根目录为当前路径。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
New-Item -Type Directory -Force build/em19/final | Out-Null
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets --no-fail-fast *> build/em19/debug.log
cargo test --locked --release --all-targets --no-fail-fast *> build/em19/rf_test.log
cargo build --locked --release
$env:AIEDA_LIBRARY = (Resolve-Path library).Path
$env:AIEDA_EXE = (Resolve-Path target/release/aieda.exe).Path
$env:AIEDA_PREVIOUS = (Resolve-Path build/pcb18/base.exe).Path
$env:AIEDA_OUT = 'build/em19/final/archive16'
$env:AIEDA_FAMILY_OUT = 'build/em19/final/archive17'
$env:AIEDA_PCB_WORK = 'build/em19/final/reg18'
$env:AIEDA_PCB_OUT = 'build/em19/final/results18'
$env:AIEDA_EM_OUT = 'build/em19/replay'
$env:PYTHONPATH = 'experiments;build/gerberparser'
foreach ($s in 'engineer_016','verify_016','regression_016','engineer_017','verify_017','cases_017','increment_017','eco_017','propagate_017','hardware_018','cases_018') {
    python -u "experiments/$s.py"
}
foreach ($s in 'freeze','cases','reference','coupons','systems','boards','mechanical','extra','independent','bench','report','offline','verify') {
    python -u "experiments/${s}_019.py"
}
```

`AIEDA_EM_WORK` 默认 `build/em19`，`AIEDA_EM_REG` 默认其下的 `final`。开发复算保留新二进制哈希和实际耗时。官方 `python experiments/package_windows.py` 要求当前二进制与 `output/v0.19.0/inventory.json` 及证据清单匹配，检查 x64 架构后先解压回放，再写入正式 ZIP。只重编译或把新二进制放进旧证据包无法通过。

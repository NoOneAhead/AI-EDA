# v0.66.0 公开十题复验与接口成本

**正式 L3 从 5/10 增至 6/10。** 第 12 题跨过制造数据门槛，原有 5 题保留，没有新增定向通过待复验。第 15 题达到 L2。第 11 题两次在预算内明确拒绝，未分级由 2 降至 0。原合同与 L4 均为 0/10。下一项是第 5 题四层全速 USB，重点是同时满足叠层、插座与双向差分路径。未进行生产、上电、实测或认证。

## 逐题结果

[冻结需求](../examples/acceptance/public.json) · [分级规则](acceptance-stages-060.md) · [原合同](acceptance-v1.md) · [公开分母](../output/v0.66.0/current_public.json) · [重建命令](project-066.md)

|公开需求|L1|L2|L3|L4|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.66.0/project66/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.66.0/project66/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.66.0/project66/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|[4 多路 DC-DC](../output/v0.66.0/project66/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.66.0/project66/peers/5/contract.json)|PASS|PASS|UNKNOWN|UNSUPPORTED|UNSUPPORTED|
|[6 CAN 与 RS-485](../output/v0.66.0/project66/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[9 高密度 BGA 数字](../output/v0.66.0/project66/peers/9/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[11 高速存储](../output/v0.66.0/project66/peers/11/contract.json)|FAIL|FAIL|FAIL|FAIL|FAIL|
|[12 三相功率](../output/v0.66.0/project66/peers/12/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[15 高密度综合](../output/v0.66.0/project66/peers/15/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|累计通过|9/10|9/10|6/10|0/10|0/10|

第 1、2、3、4、5、6、9 题和上版的最终修订相同，重新生成和复核。第 3、5 题的修改重放仍有未支持项。原条件、历史超限和未证实的额定继续保留。包括第 1 题旧修订的约 38.15 K 温升，不把历史值移植到新修订。第 5 题缺可追溯的薄板压合叠层。第 9 题内层线距、铜量、阻焊、孔位、镀层与孔盘规则尚缺联合证据。

### 第 12 题 · 六层三相 · `bae3cfeb`

前一版缺少登记叠层。本轮自动选择[可追溯的六层铜厚与压合数据](../library/laminate/heavy.json)，从已有接地孔长出连通网格，去除浮铜，修复开口窄缝、封闭空腔和对称层失衡。[初始铜复核](../output/v0.66.0/independent/phase-origin.json)补查初始路由统计，防止连同回执重签后绕过核对。[结构反例](../output/v0.66.0/independent/phase-controls.json)保留独立开发期的 34 项拒绝。

[正式制造数据](../output/v0.66.0/project66/peers/12/manufacturing.json)的最窄线和最小异网间隙分别比公共下限多 4 µm。对这份叠层所声明的制程要求，两者及板边余量下限都是 0 µm，浮点差量约 1.14×10⁻¹³ µm，小于记录的舍入界。对称层最大残铜差为 2.5723 个百分点。BUS、GND、V33、VDRV 各有探测记录。

**有装配压力反例。** JPWR、JM 以 900 µm 方针和 1300 µm 标称成孔复核，直径余量只有 27.208 µm。成孔减少 76 µm 时，即使孔针中心重合仍差 48.792 µm。额外孔位偏移按每轴 50 µm 探查。原题没有指定这些极限组合，M10 的名义装配通过不能保证该压力工况可装，更不能替代板厂和连接器厂的公差确认。

[电气核对](../output/v0.66.0/project66/peers/12/electrical.json)中故障筛查有 12 项 FAIL、6 项 UNKNOWN、15 项 PASS。留存原始模型修订。上游条件与应用额定没有闭合，工程重开仍阻断制造放行。

[同版反例](../output/v0.66.0/project66/peers/12/negative.json)涵盖 20 项证据拒绝、46 项制造反例与 5 项重开检查。修订范围为 96 件、332 脚、58 网，保留 13 个 NC。

### 第 15 题 · 八层综合 · `65108b76`

正面 98 件、背面 33 件，551 脚、67 网，148 个 NC。两次冷启动均生成同一修订。独立检查同板网络、CAM、探针、供电及去耦。M09 缺绑定叠层，第 4、5 层残铜相差 96.63 个百分点。M10 缺混合引脚配合证据，M11 仍依赖装配条件。M06 未校正 ADC 满量程误差约 1.965%，超过 1% 限制。L3 不确定，L4 明确失败。

[重签反例](../output/v0.66.0/independent/controller-origin.json)保留修复前后对照。增加先前铜版、旁路历史、实际供电干线与装配的一致性复核。[同版负控](../output/v0.66.0/project66/peers/15/negative.json)有 22 项证据拒绝和 37 项制造拒绝。

### 第 11 题 · 高速存储

未生成可交付修订。两次冷启动均返回 `geometry_blocked`，合同六组未通过。物理连通 85/110，严格连通 76/110，72 项长度检查中 32 项失败，18 项未测。时钟、延迟、阻抗、供电、接入和制造证据仍缺。保留[另一种层选择](../output/v0.66.0/independent/layer-comparison.json)的物理连通 90/110 与严格连通 72/110。切换后严格连通增加 4，物理连通减少 5。不能把两个候选合计。

## Windows 独立冷启动

两次原题重建均限制为 8 个逻辑核、1,800 秒、8,192 MiB，人工修改 0 次。预算内的拒绝保持失败。

|公开需求|冷启动秒 初次 / 重复|CPU 秒 初次 / 重复|工作集峰值 MiB 初次 / 重复|
|---:|---:|---:|---:|
|1|4.914 / 4.858|4.859 / 4.828|33.059 / 32.383|
|2|345.799 / 257.643|337.953 / 253.016|132.559 / 137.363|
|3|1.724 / 1.773|1.719 / 1.750|45.277 / 45.504|
|4|0.276 / 0.289|0.281 / 0.281|14.441 / 14.465|
|5|41.862 / 35.940|41.438 / 35.484|70.758 / 70.738|
|6|41.823 / 34.500|41.469 / 34.125|104.453 / 103.914|
|9|7.959 / 7.477|7.875 / 7.422|106.078 / 106.121|
|11|6.522 / 6.521|6.484 / 6.500|27.125 / 27.203|
|12|1.514 / 1.523|1.484 / 1.516|59.719 / 60.078|
|15|26.491 / 26.434|26.047 / 26.250|72.691 / 72.184|

## 日常和验收成本

[逐次证据索引](../output/v0.66.0/validation.json)采用 o200k_base。下表每格依次为调用次数、请求/响应字节、输入/输出 Token 和累计秒数。详情包括两次独立冷启动。第 11 题没有可重开的工程，MCP 缺测。缺测不按零成本估算。两版覆盖不同，合计不能直接用于计算提速。

|公开需求|CLI 简报|MCP 整板简报|CLI 详情|
|---|---|---|---|
|1|1 · 908/824 · 312/310 · 4.314|1 · 1020/1264 · 345/455 · 4.405|2 · 1844/11430 · 632/4770 · 9.772|
|2|1 · 920/1518 · 302/473 · 153.757|1 · 1032/2020 · 335/618 · 148.152|2 · 1868/430330 · 612/161500 · 603.442|
|3|1 · 837/810 · 279/298 · 1.803|1 · 949/1250 · 312/448 · 1.840|2 · 1702/12676 · 566/5052 · 3.496|
|4|1 · 869/990 · 289/331 · 0.250|1 · 981/1443 · 322/478 · 0.247|2 · 1766/13034 · 586/5266 · 0.565|
|5|1 · 846/754 · 283/289 · 32.488|1 · 958/1189 · 316/431 · 30.149|2 · 1720/22648 · 574/8646 · 77.802|
|6|1 · 861/1120 · 282/370 · 25.044|1 · 973/1583 · 315/524 · 22.918|2 · 1750/43160 · 572/16498 · 76.322|
|9|1 · 879/1042 · 290/362 · 8.023|1 · 991/1500 · 323/508 · 8.380|2 · 1786/13270 · 588/5460 · 15.436|
|11|1 · 919/2428 · 298/943 · 6.739|缺测|2 · 1866/1755532 · 604/661370 · 13.043|
|12|1 · 915/1084 · 302/354 · 1.496|1 · 1027/1546 · 335/506 · 1.508|2 · 1858/14830 · 612/6010 · 3.037|
|15|1 · 923/1572 · 310/543 · 26.850|1 · 1035/2071 · 343/703 · 24.886|2 · 1874/20538 · 628/8220 · 52.926|
|本轮合计|10 · 8877/12142 · 2947/4273 · 260.765|9 · 8966/13866 · 2946/4671 · 242.484|20 · 18034/2337448 · 5974/882792 · 855.840|
|上轮合计|8 · 7035/8141 · 2339/2801 · 210.137|8 · 7931/11793 · 2603/3983 · 208.190|16 · 14294/561376 · 4742/213288 · 752.280|

两版共同覆盖的 8 题默认 CLI 响应合计 8141 → 8142 B、2801 → 2787 Token，累计耗时 210.137 → 227.176 秒。本版按单次均值，CLI 简报比 CLI 详情少传的响应字节和 Token 比例，第 12 题为 85.38%、88.22%，第 15 题为 84.69%、86.79%，第 11 题为 99.72%、99.71%。简报仍需自主搜索。另计需求解析 MCP 10 次，输入/输出 4316/12604 B、1447/4148 Token，共 76.092 秒。

## 通用能力与专用改动

复用 `hardware_project` 的中文需求解析、器件库、原理图、布线、探点、制造包与独立复核。三相、八层综合和高速存储各有拓扑约束。几何检查、铜平衡和装配证据不按题号选择。原题不含坐标补丁。冻结输入、六组合同和时间、内存、八逻辑核与零人工修改的预算不变。保留 5 道封存题，仅执行完整性和隔离自检。

[差异清单](../output/v0.66.0/independent/change-scope.json)以 v0.65.0 为基线，包含格式和测试，不含归档与说明。Rust 通用部分 28 文件 +2761/−38，其他调用方 2 文件 +5/−16。三相 2 文件 +12/−1，双面综合 4 文件 +366/−12，高速存储 3 文件 +323/−6。版本和数据 4 文件 +99/−2。验证与编排 28 文件 +4267/−157。独立证据检查仍是主要维护成本。

## 复现性与计算成本

Windows 程序 24,583,680 B，增加 339,456 B，SHA-256 为 `6ea70feb647939497b37a588ed2f19b6d9280d90901e7a931ab85704bb13910a`。在另一目录核实 1165 项输入后从零编译，[二进制对照](../output/v0.66.0/rebuild.json)仅 COFF 时间戳、三处调试时间戳和 PDB GUID 内共 20 字节不同。尚未逐字节复现。

锁定依赖离线通过格式、静态、Clippy 检查。Debug 和 Release 各 16 组 635 项通过，含 `reference_legacy_replay`。默认忽略的 `legacy_gate_ablation` 另行在两种构建各执行一次。板厂制程回归最初因缺少显式条目中断，修正为分别测试 ML 和 ML23，并验证缺失或不存在的制程被拒绝。保留三相铜网与八层双面控制器的原错误和修复前后样本。

[配对计时](../output/v0.66.0/paired.json)对前后两版各跑 35 板、两档、三轮，210 对几何摘要相同。列出每轮整组总和的中位数及单次最大工作集。低预算略慢，高预算略快，未得出普遍加速结论。

|预算|整组搜索 ms 旧 → 新|整组冷调用 ms 旧 → 新|工作集峰值 B 旧 → 新|
|---:|---:|---:|---:|
|1200|760.427 → 776.750|1300.971 → 1320.899|28,028,928 → 28,069,888|
|20000|1311.792 → 1296.083|1884.332 → 1854.287|28,004,352 → 28,078,080|

[七板几何对照](../output/v0.66.0/independent/geometry-observations.json)比较独立 Python 复核的逐对象与向量化实现。阻焊、距离测量及适用的几何检查摘要逐一相同。一次观测合计由 32.981 秒降到 8.074 秒。有并行负载，只反映这些函数。CANNLab 固定主机连接超时，未取得本版 ARM64 批次，未用跨平台结果补齐 Windows 成绩。

[独立压力组](../output/v0.66.0/validation.json)分预算汇总。此处的 35 板回归不能替代公开工程。

|每网预算|整板|连通网|展开|长度 µm|过孔|搜索 ms|采样峰值 B|
|---:|---:|---:|---:|---:|---:|---:|---:|
|1200|35/35|6220/6220|1851716|39773102|6236|1545.610|39,403,520|
|20000|35/35|6220/6220|2665069|39516822|6248|2626.846|39,399,424|

[正式验收](../output/v0.66.0/independent/peak.json)用时 3604.850 秒，前版 3433.275 秒。[调度阶段](../output/v0.66.0/release_schedule.json) 3000.574 秒，主板组 3000.528 秒，其他板组 795.103 秒，部分时间重叠。采样进程树工作集和峰值 3,949,006,848 B，可重复计共享页。单题预算由独立记录判定。耗时不含打包与回下载，未达到 15 至 30 分钟的迭代目标。

## 归档完整性

首次从归档重跑历史 MCU 合同时，旧清单缺少 `carrier48/package/receipt.json` 等输入。依据本次完整验收的文件摘要补存 61 份同版历史输入，共 1,327,348 B，包括原包、工况、分支和冷算资料。与 [contract.json](../output/v0.66.0/contract.json) 逐项对照通过。历史 MCU 合同用于回归，公开十题以 `project66` 的本次重建为准。分级详情与门槛内记录相同，归档前后字节一致。另在归档三相包上重新签入 34 个错误，全部被拒绝。

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。正式复跑使用隔离的 CPython 3.13.3 虚拟环境，关闭系统和用户级 site-packages，核对[分发包版本](../output/v0.66.0/independent/python.json)，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_065`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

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
$run = "build/s66$env:AIEDA_RELEASE_RUN"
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
python -B experiments/test_port_fit.py
python -B experiments/test_portable_fast.py
python -B experiments/test_transfer_factors.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/paired_045.py --before $env:AIEDA_065 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project66" --detail
python -B experiments/acceptance_stages.py output/v0.66.0/project66 --detail
python -B experiments/contract_051.py --results output/v0.66.0 --out "$run/contract-archive.json"
python -B experiments/test_phase_package.py output/v0.66.0/project66/peers/12/cold/initial
```

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。上版首次预检曾因宿主对另一站点的 Git 参数而拒绝，保留该记录。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

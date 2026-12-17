# v0.71.0 公开十题复验与接口成本

**正式 L3 保持 6/10，定向通过待复验 0。** 第 15 题在冻结输入下完成 67 网连通和 11 个探点，两个输入电容和 470 pF 稳压去耦均有显式顶层路径。异网净距与同网铜缝均达到 104 µm，名义下限无额外余量。M09、M10、M11 缺叠层与装配证据，ADC 精度超限，保持 FAIL。其余九题修订不变。

## 逐题结果

[冻结需求](../examples/acceptance/public.json) · [分级规则](acceptance-stages-060.md) · [原合同](acceptance-v1.md) · [公开分母](../output/v0.71.0/current_public.json) · [重建与失败分析](project-071.md)

|公开需求|L1|L2|L3|L4|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.71.0/project71/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.71.0/project71/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.71.0/project71/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|[4 多路 DC-DC](../output/v0.71.0/project71/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.71.0/project71/peers/5/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|[6 CAN 与 RS-485](../output/v0.71.0/project71/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[9 高密度 BGA 数字](../output/v0.71.0/project71/peers/9/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[11 高速存储](../output/v0.71.0/project71/peers/11/contract.json)|FAIL|FAIL|FAIL|FAIL|FAIL|
|[12 三相功率](../output/v0.71.0/project71/peers/12/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[15 高密度综合](../output/v0.71.0/project71/peers/15/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|累计通过|9/10|9/10|6/10|0/10|0/10|

未分级 0，各级通过集合不变。原合同 FAIL 3、UNKNOWN 6、UNSUPPORTED 1。封存题仅做完整性与工具自检。无投产、实物或认证结论。

- 第 5 题的 M09 通过，M10 和 M11 缺定位柱配合及装配后测试证据。压力温升 79.226 K，超过 30 K。
- 第 9 题的 [M09](../output/v0.71.0/project71/peers/9/contract.json) 缺内层残铜要求、孔位与镀层、阻焊套准依据。电热压力样本 38.245 K，超过 30 K，实际负载上界仍缺。保留原版 63.462 K 的压力记录。两版的叠层、工艺与布线不同，不能单独归因于扇出。独立 [ERC](../output/v0.71.0/project71/peers/9/electrical.json) 和[工艺复核](../output/v0.71.0/project71/peers/9/negative.json)保留 27 个电气反例、24 个基本制造反例和 63 个附加反例。
- 第 11 题仍无可重开的工程。两次冷启动的完整阻断内容只允许顶层计时变化，另按[前阶段摘要](../output/v0.69.0/independent/first-stage.json)核对搜索、步数和物理换线。27 个变异和 17 个历史负例均被拒绝。相对上版，严格合格仍为 80/110，物理连通 87/110，配长 66 对合格、6 对超差、18 对未测，投影中断仍为 842 段。
- 第 15 题叠层适用性和混合装配未证，ADC 误差约 1.965% 超出 1%。继续保留原失败。

## 日常和验收成本

[逐次证据索引](../output/v0.71.0/validation.json)采用 o200k_base。下表每格依次为调用次数、请求/响应字节、输入/输出 Token 和累计秒数。详情包括两次独立冷启动。第 11 题没有可重开的工程，MCP 缺测。缺测不按零成本估算。
|公开需求|CLI 简报|MCP 整板简报|CLI 详情|
|---|---|---|---|
|1|1 · 908/824 · 312/310 · 4.582|1 · 1020/1264 · 345/455 · 4.684|2 · 1844/11430 · 632/4770 · 9.088|
|2|1 · 920/1518 · 302/473 · 141.246|1 · 1032/2020 · 335/618 · 138.634|2 · 1868/430330 · 612/161500 · 409.866|
|3|1 · 837/810 · 279/298 · 1.730|1 · 949/1250 · 312/448 · 1.701|2 · 1702/12676 · 566/5052 · 3.850|
|4|1 · 869/990 · 289/331 · 0.245|1 · 981/1443 · 322/478 · 0.234|2 · 1766/13035 · 586/5267 · 1.897|
|5|1 · 846/1034 · 283/361 · 9.545|1 · 958/1494 · 316/512 · 9.624|2 · 1720/16450 · 574/6154 · 22.236|
|6|1 · 861/1120 · 282/370 · 22.228|1 · 973/1583 · 315/524 · 21.461|2 · 1750/43160 · 572/16498 · 47.595|
|9|1 · 879/1080 · 290/372 · 8.810|1 · 991/1542 · 323/528 · 8.651|2 · 1786/13434 · 588/5516 · 18.976|
|11|1 · 919/1799 · 298/609 · 7.091|缺测|2 · 1866/1768054 · 604/666268 · 14.606|
|12|1 · 915/1084 · 302/354 · 1.429|1 · 1027/1546 · 335/506 · 1.407|2 · 1858/14830 · 612/6010 · 2.963|
|15|1 · 923/1572 · 310/572 · 13.309|1 · 1035/2071 · 343/723 · 13.388|2 · 1874/19602 · 628/7980 · 30.898|
|本轮合计|10 · 8877/11831 · 2947/4050 · 210.214|9 · 8966/14213 · 2946/4792 · 199.782|20 · 18034/2343001 · 5974/885015 · 561.974|
|上轮合计|10 · 8877/11835 · 2947/4021 · 473.704|9 · 8966/14219 · 2946/4772 · 565.257|20 · 18034/2343939 · 5974/885254 · 676.491|

相同的 10 题默认 CLI 响应合计 11835 → 11831 B、4021 → 4050 Token，累计耗时 473.704 → 210.214 秒。其中混合接口为 1572 → 1572 B、543 → 572 Token、46.300 → 13.309 秒，高速存储为 1800 → 1799 B、609 → 609 Token、16.024 → 7.091 秒。按单次均值，CLI 简报相对详情减少的字节和 Token 比例分别为混合接口 83.96%、85.66%、高速存储 99.80%、99.82%。生成简报仍需实际求解。本轮 Windows 在正式门槛内沿用两个独立的 8 逻辑处理器预算组。耗时受同机其他进程影响。需求解析 MCP 另计 10 次，输入/输出 4316/12604 B、1447/4148 Token，共 62.073 秒。

## 通用能力与专用改动

共用 `hardware_project`、原理图、板级搜索、热模型、测试接入、制造输出和回读。沿用原有整板入口。探针搜索、避空、支路和同网铜缝复用既有几何、计费与验证。带多接口的 BGA 模块负责应用触发和角色映射。按[改动清单](../output/v0.71.0/independent/change-scope.json)记录维护范围。

|范围|文件数|增加行|删除行|适用边界|
|---|---:|---:|---:|---|
|几何与制造数据|12|89|23|非镀孔避空和共同消费方|
|通用布线|6|645|8|同网缝、直连与改道|
|通用测试接入|1|269|5|同网阻挡前缀和出发路径|
|混合接口模块|5|339|6|引脚资源、候选筛选及去耦要求|
|通用复核|8|408|14|几何、制造、接入和动作回放|
|混合接口复核|3|410|17|角色表、顶层路径、PTH 关系与来源|
|版本|2|2|2|清单和锁文件|

## 复现性与计算成本

Windows x64 程序 25,139,200 B，增加 53,248 B，SHA-256 为 `906d887e5f24afdb941b5cfd823212605547d61424afe47767b8327cfeaa2de7`。从隔离目录核对 1,184 个输入后重建，[二进制对照](../output/v0.71.0/rebuild.json)中 COFF 时间、调试时间和 PDB GUID 共差 20 字节，其他字节一致。两程序各运行 30 项[电源重开对照](../output/v0.71.0/independent/controls.json)。[隔离程序](../output/v0.71.0/independent/isolated-replay.json)与正式程序的第 15 题 38 个交付文件相同，第 11 题铜记录及阻断相同。四层 MCU 的两次冷启动交付与 v0.70.0 的 25 个文件逐字节一致。另核对主板物理复核目录中同名的 [请求和响应](../output/v0.71.0/independent/physical-comparison.json)共 242 份，均与上版逐字节一致。摘要和报告重新绑定本次运行。

锁定依赖离线执行 Debug 与 Release，各通过 703 项，默认忽略的 `legacy_gate_ablation` 分别补跑。另执行 112 项 Python 单测、工艺脚本及封存完整性自检。未对封存内容做任何设计或评分。

[电热测量](../output/v0.71.0/independent/rail-crossover.json)比较 v0.70.0 和 v0.71.0。保留[逐文件摘要](../output/v0.71.0/independent/rail-anchors.json)，两个版本的汇总和网格索引不同，设计、请求和参考响应相同。使用已绑定的 v0.67.0 归档输入重跑，每组三轮交替、共 18 个独立进程，计入程序启动及 JSON。三组均为 200 µm，响应逐字节一致。P95 取最近秩，本轮只有三次，等于最大值。各例末次残差不超过 9.77 × 10⁻¹¹，不能代表板级模型误差。

|工况|P50 ms 旧 → 新|P95 ms 旧 → 新|P50 变化 s|P50 变化率|
|---|---:|---:|---:|---:|
|slices-detail|9827.661 → 10673.350|12771.663 → 11295.794|+0.846|+8.61%|
|plane-detail|13528.631 → 12784.591|16372.143 → 15733.044|-0.744|-5.50%|
|fine|14018.991 → 16323.321|14217.816 → 18166.974|+2.304|+16.44%|

分片和精细工况的中位耗时分别增加约 8.6% 和 16.4%，平面工况减少约 5.5%。三轮数据不足以判断变化是否稳定。这里对照的是锁定板图与电热请求的响应字节和数值收敛，未验证真实材料、负载或整板温度。

[配对计时](../output/v0.71.0/paired.json)使用上版和本版，在 35 块板、两档预算各跑三轮，210 对几何摘要一致。表中为三轮整组耗时中位数和单次最大工作集。观测包含主机抖动，不作普遍提速承诺。CANNLab 固定主机连接失败，未取得本版 ARM64 回执。

|预算|整组搜索 ms 旧 → 新|整组冷调用 ms 旧 → 新|工作集峰值 B 旧 → 新|
|---:|---:|---:|---:|
|1200|796.411 → 792.609|1410.825 → 1387.461|28,033,024 → 28,073,984|
|20000|1385.770 → 1376.886|2011.896 → 1995.415|28,131,328 → 28,127,232|

[独立压力组](../output/v0.71.0/validation.json)分预算汇总。此处的 35 板回归不能替代公开工程。

|每网预算|整板|连通网|展开|长度 µm|过孔|搜索 ms|采样峰值 B|
|---:|---:|---:|---:|---:|---:|---:|---:|
|1200|35/35|6220/6220|1851716|39773102|6236|1551.494|39,641,088|
|20000|35/35|6220/6220|2665069|39516822|6248|2767.109|39,694,336|

[正式验收](../output/v0.71.0/independent/peak.json)用时 3209.295 秒，前版 3801.539 秒。[调度阶段](../output/v0.71.0/release_schedule.json)优先安排耗时较长的任务，独立复核在依赖就绪后开始。各组时间有重叠，不能相加。采样进程树工作集和峰值 3,784,122,368 B，可重复计共享页。单题预算由独立记录判定。耗时不含编译、打包与回下载，未达到 15 至 30 分钟的迭代目标。

|阶段|v0.70.0 秒|v0.71.0 秒|
|---|---:|---:|
|primary|2989.208|2461.855|
|peers|1135.484|648.306|
|history|936.754|938.902|
|features|1057.712|1023.039|
|delivery|870.734|851.964|
|matrices|1091.321|1026.209|
|precision|707.650|685.747|
|ports|67.760|60.642|
|legacy_field|414.475|389.198|
|调度阶段墙钟|3163.607|2613.476|
|整套门槛墙钟|3801.539|3209.295|

按两次详细 CLI 和一次默认 CLI 的原始成本记录，以及整板 MCP 与后续局部查询合计，拆分其他板组的耗时。第 11 题没有 MCP 记录。CLI 与 MCP 记录不包含各板独立审查、反例及文件处理。每题三次 CLI 和各次 MCP 调用在各自组内取样，组间有其他并行工作，计时变化不能直接归因于单个改动。

|题号|CLI 墙钟秒 旧 → 新|CLI 进程 CPU 秒 旧 → 新|MCP 逐次耗时合计秒 旧 → 新|
|---:|---:|---:|---:|
|1|19.10 → 13.67|16.80 → 13.42|11.39 → 4.68|
|3|7.80 → 5.58|6.94 → 5.17|4.03 → 1.70|
|4|1.09 → 2.14|1.02 → 0.75|0.61 → 0.23|
|5|44.26 → 31.78|40.52 → 31.03|21.74 → 9.62|
|6|101.58 → 69.82|93.02 → 68.48|52.43 → 21.46|
|9|42.10 → 27.79|37.98 → 27.41|20.88 → 8.65|
|11|49.10 → 21.70|39.55 → 21.47|缺测|
|12|6.21 → 4.39|5.89 → 4.31|3.40 → 1.41|
|15|152.67 → 44.21|126.36 → 43.42|25.74 → 13.39|
|合计|423.92 → 221.08|368.06 → 215.47|140.23 → 61.15|

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。正式复跑使用隔离的 CPython 3.13.3 虚拟环境，关闭系统和用户级 site-packages，核对[分发包版本](../output/v0.71.0/independent/python.json)，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_070`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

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
$run = "build/s71$env:AIEDA_RELEASE_RUN"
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
python -B experiments/test_usb_bus.py
python -B experiments/test_reference_bridge.py
python -B experiments/test_interface_erc_062.py
python -B experiments/test_acceptance_stages.py
python -B experiments/test_probe_counts.py
python -B experiments/test_process.py
python -B experiments/test_release_workers.py
python -B experiments/test_rail_archive.py
python -B experiments/test_port_fit.py
python -B experiments/test_portable_fast.py
python -B experiments/test_transfer_factors.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/paired_045.py --before $env:AIEDA_070 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/refined_coupon_056.py $env:AIEDA_070 --sensitivity --round-lands
python -B experiments/refined_coupon_056.py $env:AIEDA_EXE --sensitivity --round-lands
python -B experiments/rail_perf_050.py --archive output/v0.67.0/project67 --reference $env:AIEDA_070 --candidate $env:AIEDA_EXE --repeat 3 --out "$run/rail-crossover"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project71" --detail
python -B experiments/acceptance_stages.py output/v0.71.0/project71 --detail
python -B experiments/contract_051.py --results output/v0.71.0 --out "$run/contract-archive.json"
$w = Get-Content -Raw -Encoding UTF8 output/v0.69.0/independent/first-stage.json | ConvertFrom-Json
python -B experiments/test_ddr_witness.py output/v0.68.0/project68/peers/11/cold/initial output/v0.71.0/project71/peers/11/cold/initial --prefix-sha256 $w.sha256
python -B experiments/test_phase_package.py output/v0.71.0/project71/peers/12/cold/initial
```

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。上版首次预检曾因宿主对另一站点的 Git 参数而拒绝，保留该记录。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

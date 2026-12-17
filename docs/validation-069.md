# v0.69.0 公开十题复验与接口成本

**正式 L3 保持 6/10，定向通过待复验 0。** 第 11 题的严格合格网数从 78 增至 80，物理连通从 85 增至 87。尚有 23 个实质开路和 6 对已知超差。其余九题的工程修订未变。下一步核对大直径普通贯孔适用的多层工艺，优先解决第 9 题，同时保留第 5、15 题的装配与工艺限制。

## 逐题结果

[冻结需求](../examples/acceptance/public.json) · [分级规则](acceptance-stages-060.md) · [原合同](acceptance-v1.md) · [公开分母](../output/v0.69.0/current_public.json) · [重建与失败分析](project-069.md)

|公开需求|L1|L2|L3|L4|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.69.0/project69/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.69.0/project69/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.69.0/project69/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|[4 多路 DC-DC](../output/v0.69.0/project69/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.69.0/project69/peers/5/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|[6 CAN 与 RS-485](../output/v0.69.0/project69/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[9 高密度 BGA 数字](../output/v0.69.0/project69/peers/9/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[11 高速存储](../output/v0.69.0/project69/peers/11/contract.json)|FAIL|FAIL|FAIL|FAIL|FAIL|
|[12 三相功率](../output/v0.69.0/project69/peers/12/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[15 高密度综合](../output/v0.69.0/project69/peers/15/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|累计通过|9/10|9/10|6/10|0/10|0/10|

未分级 0，各级通过集合不变。原合同 FAIL 3、UNKNOWN 6、UNSUPPORTED 1。封存题仅做完整性与工具自检。无投产、实物或认证结论。

- 第 5 题的 M09 通过，M10 和 M11 缺定位柱配合及装配后测试证据。压力温升 79.226 K，超过 30 K。
- 第 9 题的 [M09](../output/v0.69.0/project69/peers/9/contract.json) 缺内层残铜要求、孔镀与孔位、阻焊套准依据。封装、探点、钻孔和开窗的名义筛查不能补齐这些证据。电热压力样本温升 63.462 K，实际负载上界仍缺。
- 第 11 题仍无可重开的工程。两次冷启动的完整阻断内容只允许顶层计时变化，另按[前阶段摘要](../output/v0.69.0/independent/first-stage.json)核对搜索、步数和物理换线。27 个变异和 17 个历史负例均被拒绝。新增两条严格合格连接同时增加 8 段投影中断、1 个远地孔，不能由连通推断时序或回流合格。
- 第 15 题叠层适用性和混合装配未证，ADC 误差约 1.965% 超出 1%。继续保留原失败。

## 日常和验收成本

[逐次证据索引](../output/v0.69.0/validation.json)采用 o200k_base。下表每格依次为调用次数、请求/响应字节、输入/输出 Token 和累计秒数。详情包括两次独立冷启动。第 11 题没有可重开的工程，MCP 缺测。缺测不按零成本估算。
|公开需求|CLI 简报|MCP 整板简报|CLI 详情|
|---|---|---|---|
|1|1 · 908/824 · 312/310 · 5.238|1 · 1020/1264 · 345/455 · 5.104|2 · 1844/11430 · 632/4770 · 9.532|
|2|1 · 920/1518 · 302/473 · 164.333|1 · 1032/2020 · 335/618 · 151.047|2 · 1868/430330 · 612/161500 · 527.725|
|3|1 · 837/810 · 279/298 · 1.845|1 · 949/1250 · 312/448 · 1.861|2 · 1702/12676 · 566/5052 · 3.803|
|4|1 · 869/990 · 289/331 · 0.282|1 · 981/1443 · 322/478 · 0.262|2 · 1766/13034 · 586/5266 · 0.536|
|5|1 · 846/1035 · 283/361 · 11.664|1 · 958/1496 · 316/512 · 11.680|2 · 1720/16449 · 574/6154 · 20.104|
|6|1 · 861/1120 · 282/370 · 27.094|1 · 973/1583 · 315/524 · 30.997|2 · 1750/43160 · 572/16498 · 50.414|
|9|1 · 879/1080 · 290/375 · 10.439|1 · 991/1541 · 323/529 · 9.242|2 · 1786/13430 · 588/5544 · 17.349|
|11|1 · 919/1799 · 298/609 · 7.875|缺测|2 · 1866/1768054 · 604/666268 · 15.366|
|12|1 · 915/1084 · 302/354 · 1.554|1 · 1027/1546 · 335/506 · 1.534|2 · 1858/14830 · 612/6010 · 3.284|
|15|1 · 923/1572 · 310/543 · 27.804|1 · 1035/2071 · 343/703 · 28.684|2 · 1874/20538 · 628/8220 · 49.687|
|本轮合计|10 · 8877/11832 · 2947/4024 · 258.128|9 · 8966/14214 · 2946/4773 · 240.411|20 · 18034/2343931 · 5974/885282 · 697.799|
|上轮合计|10 · 8877/11830 · 2947/4021 · 217.441|9 · 8966/14212 · 2946/4773 · 206.856|20 · 18034/2336127 · 5974/882152 · 730.837|

相同的 10 题默认 CLI 响应合计 11830 → 11832 B、4021 → 4024 Token，累计耗时 217.441 → 258.128 秒。其中八层数字为 1079 → 1080 B、375 → 375 Token、7.839 → 10.439 秒，高速存储为 1799 → 1799 B、606 → 609 Token、6.794 → 7.875 秒。按单次均值，CLI 简报相对详情减少的字节和 Token 比例分别为八层数字 83.92%、86.47%、高速存储 99.80%、99.82%。生成简报仍需实际求解。本轮 Windows 在正式门槛内沿用两个独立的 8 逻辑处理器预算组。另有空闲优先级、单逻辑处理器的隔离开发任务在部分时段运行，主机时长含资源竞争，不能把变化全部归因于算法。需求解析 MCP 另计 10 次，输入/输出 4316/12602 B、1447/4146 Token，共 69.544 秒。

## 通用能力与专用改动

共用 `hardware_project`、原理图、板级搜索、热模型、测试接入、制造输出和回读。没有增加单题入口、板型专用内核或元件表。按[改动清单](../output/v0.69.0/independent/change-scope.json)记录维护范围。

|范围|文件数|增加行|删除行|适用边界|
|---|---:|---:|---:|---|
|通用布线|4|753|1|固定端点的异面路径与局部撤换|
|通用数值|2|89|40|电热求解的稀疏邻接表|
|独立复核|5|805|32|换线重建、重试费用、冷启动阻断、变异检验|
|版本|2|2|2|清单和锁文件|

## 复现性与计算成本

Windows x64 程序 24,977,408 B，增加 72,192 B，SHA-256 为 `c772c1657128695b90b2c563fd53936eec92a99c6b34837d6be5a88eb18f7158`。从隔离目录核对 1,176 个输入后重建，[二进制对照](../output/v0.69.0/rebuild.json)中 COFF 时间、调试时间和 PDB GUID 共差 24 字节，其他字节一致。两程序各运行 30 项[电源重开对照](../output/v0.69.0/independent/controls.json)。[隔离程序](../output/v0.69.0/independent/isolated-replay.json)与正式程序的第 11 题铜记录及阻断相同。四层 MCU 的两次冷启动交付与 v0.68.0 的 25 个文件逐字节一致。

锁定依赖离线执行 Debug 与 Release，各通过 678 项，默认忽略的 `legacy_gate_ablation` 分别补跑。另执行 106 项 Python 单测、工艺脚本及封存完整性自检。未对封存内容做任何设计或评分。

[电热测量](../output/v0.69.0/independent/rail-crossover.json)比较 v0.68.0 和 v0.69.0。首次指定 v0.68.0 归档时，冻结脚本拒绝了 `exposure/summary.json`。保留[逐文件摘要](../output/v0.69.0/independent/rail-anchors.json)，两个版本的汇总和网格索引不同，设计、请求和参考响应相同。使用已绑定的 v0.67.0 归档输入重跑，每组三轮交替、共 18 个独立进程，计入程序启动及 JSON。三组均为 200 µm，响应逐字节一致。P95 取最近秩，本轮只有三次，等于最大值。各例末次残差不超过 9.77 × 10⁻¹¹，不能代表板级模型误差。

|工况|P50 ms 旧 → 新|P95 ms 旧 → 新|
|---|---:|---:|
|slices-detail|10629.487 → 9406.171|11250.798 → 9572.989|
|plane-detail|12801.491 → 11613.912|13036.295 → 11694.693|
|fine|14822.067 → 12760.428|15048.743 → 13172.199|

[稀疏迭代](../output/v0.69.0/independent/kernel.json)复用列索引，按原顺序合并系数。每邻项的三个数组合计从 32 B 降到 20 B，未计行偏移、其他工作向量与分配开销。小算例曾慢 0.62%。[复用实验](../output/v0.69.0/independent/reuse-study.json)仅命中 4/24，未合入跨工况缓存。

[配对计时](../output/v0.69.0/paired.json)使用上版和本版，在 35 块板、两档预算各跑三轮，210 对几何摘要一致。表中为三轮整组耗时中位数和单次最大工作集。观测包含主机抖动，不作普遍提速承诺。CANNLab 固定主机连接失败，未取得本版 ARM64 回执。

|预算|整组搜索 ms 旧 → 新|整组冷调用 ms 旧 → 新|工作集峰值 B 旧 → 新|
|---:|---:|---:|---:|
|1200|784.852 → 787.268|1380.488 → 1375.473|27,910,144 → 27,852,800|
|20000|1330.235 → 1339.719|1900.015 → 1913.724|27,852,800 → 27,873,280|

[独立压力组](../output/v0.69.0/validation.json)分预算汇总。此处的 35 板回归不能替代公开工程。

|每网预算|整板|连通网|展开|长度 µm|过孔|搜索 ms|采样峰值 B|
|---:|---:|---:|---:|---:|---:|---:|---:|
|1200|35/35|6220/6220|1851716|39773102|6236|1489.102|39,374,848|
|20000|35/35|6220/6220|2665069|39516822|6248|2808.919|39,444,480|

[正式验收](../output/v0.69.0/independent/peak.json)用时 3700.929 秒，前版 3316.942 秒。[调度阶段](../output/v0.69.0/release_schedule.json) 2982.293 秒，主板组 2982.244 秒，其他板组 706.852 秒，部分时间重叠。采样进程树工作集和峰值 3,873,099,776 B，可重复计共享页。单题预算由独立记录判定。耗时不含打包与回下载，未达到 15 至 30 分钟的迭代目标。

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。正式复跑使用隔离的 CPython 3.13.3 虚拟环境，关闭系统和用户级 site-packages，核对[分发包版本](../output/v0.69.0/independent/python.json)，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_068`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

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
$run = "build/s69$env:AIEDA_RELEASE_RUN"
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
python -B experiments/test_process.py
python -B experiments/test_release_workers.py
python -B experiments/test_rail_archive.py
python -B experiments/test_port_fit.py
python -B experiments/test_portable_fast.py
python -B experiments/test_transfer_factors.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/paired_045.py --before $env:AIEDA_068 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/refined_coupon_056.py $env:AIEDA_068 --sensitivity --round-lands
python -B experiments/refined_coupon_056.py $env:AIEDA_EXE --sensitivity --round-lands
python -B experiments/rail_perf_050.py --archive output/v0.67.0/project67 --reference $env:AIEDA_068 --candidate $env:AIEDA_EXE --repeat 3 --out "$run/rail-crossover"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project69" --detail
python -B experiments/acceptance_stages.py output/v0.69.0/project69 --detail
python -B experiments/contract_051.py --results output/v0.69.0 --out "$run/contract-archive.json"
$w = Get-Content -Raw -Encoding UTF8 output/v0.69.0/independent/first-stage.json | ConvertFrom-Json
python -B experiments/test_ddr_witness.py output/v0.68.0/project68/peers/11/cold/initial output/v0.69.0/project69/peers/11/cold/initial --prefix-sha256 $w.sha256
python -B experiments/test_phase_package.py output/v0.69.0/project69/peers/12/cold/initial
```

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。上版首次预检曾因宿主对另一站点的 Git 参数而拒绝，保留该记录。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

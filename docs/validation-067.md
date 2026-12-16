# v0.67.0 公开十题复验与接口成本

**正式 L3 保持 6/10，定向通过待复验 0。** 第 5 题双向 USB 的制造工艺复核通过。定位配合、测试接入的装配前提缺少证据。下一板型为第 9 题八层 BGA，先复核内层、孔盘和阻焊条件，再检查布线和覆铜变化。第 15 题压合与混合装配未证，第 11 题仍有开路和配长失败。

## 逐题结果

[冻结需求](../examples/acceptance/public.json) · [分级规则](acceptance-stages-060.md) · [原合同](acceptance-v1.md) · [公开分母](../output/v0.67.0/current_public.json) · [重建命令与失效边界](project-067.md)

|公开需求|L1|L2|L3|L4|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.67.0/project67/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.67.0/project67/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.67.0/project67/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|[4 多路 DC-DC](../output/v0.67.0/project67/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.67.0/project67/peers/5/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|[6 CAN 与 RS-485](../output/v0.67.0/project67/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[9 高密度 BGA 数字](../output/v0.67.0/project67/peers/9/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[11 高速存储](../output/v0.67.0/project67/peers/11/contract.json)|FAIL|FAIL|FAIL|FAIL|FAIL|
|[12 三相功率](../output/v0.67.0/project67/peers/12/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[15 高密度综合](../output/v0.67.0/project67/peers/15/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|累计通过|9/10|9/10|6/10|0/10|0/10|

未分级 0，L1 至 L3 的已通过集合没有缩小。原合同 FAIL 3、UNKNOWN 6、UNSUPPORTED 1。第 5 题更换器件与供电方案，M09 从 UNKNOWN 到 PASS，M10 和 M11 从 PASS 退至 UNKNOWN，M05 从 UNKNOWN 变为 FAIL，原合同由 UNSUPPORTED 变为 FAIL。不能移植旧装配结论。其余已出包工程的修订与上一版一致，仍做了本版重建。保留双层采集旧修订温升约 38.15 K、六层三相板插针缩孔干涉、综合板 ADC 误差约 1.965% 等反例。L4 与原合同均为 0/10，未进行打样、实测、投产放行或认证。

### 第 5 题 · 四层 USB · `4fea554a`

[原先方案](../output/v0.66.0/project66/peers/5/contract.json)缺少可追溯薄板压合条件。现用贴片插座、桥接芯片内部稳压输出和三条单通道保护支路。两种插向均追踪至实际引脚。M09 核对四层叠层、孔压、阻焊与残铜，最小异网间隙余量只有 2 µm。M10 缺少定位柱全深度包络与孔距联合偏差，M11 因而保留装配阻断。90 mA 输入预算工况的热筛查超出 30 K 限值约 49.226 K。缺失的供货额定、电流范围、钳位、封装、通道模型及硬件测试不能由简化电路代替。

[本版控制](../output/v0.67.0/project67/peers/5/negative.json)拦截 21 项工程扰动、21 项热工况扰动和 65 项附加工艺扰动。来源、电气与制造检查另列 19、36、24 项拒绝，口径有交叠，不合计。修订和铜路径摘要分别绑定。几何合格但探针操作记录、回流铜桥、前次搜索或供电工况遭替换时也应拒绝。

### 第 11 题 · 高速存储

两次均在预算内返回 `geometry_blocked`。详细结果仍含全部 25 个物理开路网、34 个严格失败网与 90 对配长规则的核对依据。默认简报保留数量、首项、最大偏差与完整问题列表摘要，避免重复传送所有网名。物理连通 85/110，严格 76/110。没有 CAM。开发期另发现 9 网逐网错误文字低报最差偏差，正式判定仍依据完整列表，修复与复验另行记录。
## 日常和验收成本

[逐次证据索引](../output/v0.67.0/validation.json)采用 o200k_base。下表每格依次为调用次数、请求/响应字节、输入/输出 Token 和累计秒数。详情包括两次独立冷启动。第 11 题没有可重开的工程，MCP 缺测。缺测不按零成本估算。
|公开需求|CLI 简报|MCP 整板简报|CLI 详情|
|---|---|---|---|
|1|1 · 908/824 · 312/310 · 4.542|1 · 1020/1264 · 345/455 · 4.368|2 · 1844/11430 · 632/4770 · 9.207|
|2|1 · 920/1518 · 302/473 · 144.262|1 · 1032/2020 · 335/618 · 136.839|2 · 1868/430330 · 612/161500 · 587.694|
|3|1 · 837/810 · 279/298 · 1.697|1 · 949/1250 · 312/448 · 1.634|2 · 1702/12676 · 566/5052 · 3.624|
|4|1 · 869/990 · 289/331 · 0.241|1 · 981/1443 · 322/478 · 0.232|2 · 1766/13034 · 586/5266 · 0.513|
|5|1 · 846/1035 · 283/361 · 10.758|1 · 958/1494 · 316/512 · 9.193|2 · 1720/16450 · 574/6154 · 22.224|
|6|1 · 861/1120 · 282/370 · 27.586|1 · 973/1583 · 315/524 · 26.807|2 · 1750/43160 · 572/16498 · 70.638|
|9|1 · 879/1042 · 290/362 · 7.049|1 · 991/1500 · 323/508 · 8.640|2 · 1786/13270 · 588/5460 · 13.977|
|11|1 · 919/1789 · 298/605 · 6.835|缺测|2 · 1866/1755532 · 604/661370 · 12.516|
|12|1 · 915/1084 · 302/354 · 1.511|1 · 1027/1546 · 335/506 · 1.545|2 · 1858/14830 · 612/6010 · 3.096|
|15|1 · 923/1572 · 310/543 · 25.279|1 · 1035/2071 · 343/703 · 25.159|2 · 1874/20538 · 628/8220 · 47.451|
|本轮合计|10 · 8877/11784 · 2947/4007 · 229.761|9 · 8966/14171 · 2946/4752 · 214.417|20 · 18034/2331250 · 5974/880300 · 770.940|
|上轮合计|10 · 8877/12142 · 2947/4273 · 260.765|9 · 8966/13866 · 2946/4671 · 242.484|20 · 18034/2337448 · 5974/882792 · 855.840|

相同的 10 题默认 CLI 响应合计 12142 → 11784 B、4273 → 4007 Token，累计耗时 260.765 → 229.761 秒。其中 USB 为 754 → 1035 B、289 → 361 Token、32.488 → 10.758 秒，高速存储为 2428 → 1789 B、943 → 605 Token、6.739 → 6.835 秒。增加 USB 的热阻断信息会占用上下文，压缩高速存储的开路与配长问题表仅影响简报。按单次均值，CLI 简报相对详情减少的字节和 Token 比例分别为 USB 87.42%、88.27%、高速存储 99.80%、99.82%。生成简报仍需实际求解。需求解析 MCP 另计 10 次，输入/输出 4316/12602 B、1447/4148 Token，共 72.902 秒。

## 通用能力与专用改动

复用 `hardware_project`、原理图、布局与布线、回流铜桥、探点、制造输出与独立复核。USB 引脚拓扑和供电工况由器件册、模型与约束限定。过孔预留、地铜连接、孔压和窄缝检查与其他板型共用。未更改公开题、预算和盲测分母。五道封存题仅检查隔离与完整性。没有在需求中指定料号、坐标或走线。

[增量范围](../output/v0.67.0/independent/change-scope.json)对比 v0.66.0，包含测试与格式改动，不计归档与文档。Rust 通用部分 16 文件 +427/−39，USB 9 文件 +1076/−86。器件数据 2 文件 +760/−5，验证与编排 23 文件 +2433/−180，版本 2 文件 +2/−2。独立复核仍占较大维护量。

## 复现性与计算成本

Windows x64 程序 24,739,328 B，增加 155,648 B，SHA-256 为 `61069b476c2dab8f549ab16b2ce9d7eab6a3b628bc51187baaf9c44cd25535b3`。从另一目录核对 1168 个输入后重建，[二进制对照](../output/v0.67.0/rebuild.json)中 COFF 时间、调试时间和 PDB GUID 共差 24 字节，其他字节相同。两程序各运行 30 项电源重开反例，结果与冻结基准相同。隔离构建和正式程序分别重建第 5、11 题，核对前者的修订与交付回执、后者的铜记录与阻断。

格式、静态检查及 Clippy 通过。锁定依赖离线执行 Debug 与 Release，各通过 643 项，包含历史重放。默认忽略的 `legacy_gate_ablation` 在两个配置分别单独运行。另做 98 项 Python 单元测试与工艺回归。主流程中 76 项的组合测试有 3 项依赖可选原厂 PDF，初次缺少原件目录而跳过。随后分别核验两份 Knowles 原件摘要，单独运行原件读回、摘要篡改和电压条件篡改，三项全部通过。[补测记录](../output/v0.67.0/independent/mlcc-optional.json)不改变本轮选型或评分。保留[第一次重开失败及第二次历史回归失败](../output/v0.67.0/independent/development.json)。全局切换浮点解析方式会改变 v0.13 的封存摘要，最终版本只稳定计算所得的 USB 反馈功耗。另一次[历史 USB 回归](../output/v0.67.0/independent/usb-compatibility.json)的输入相同，新出线策略导致无候选，交付作业首先报错，随后终止该批残余作业。用显式焊盘出口策略修复后，要求旧链路重现热超限，当前板独立复算。

[配对计时](../output/v0.67.0/paired.json)使用上版和本版，在 35 块板、两档预算各跑三轮，210 对几何摘要一致。表中为三轮整组耗时中位数和单次最大工作集。观测包含主机抖动，不作普遍提速承诺。CANNLab 固定主机连接失败，未取得本版 ARM64 回执。

|预算|整组搜索 ms 旧 → 新|整组冷调用 ms 旧 → 新|工作集峰值 B 旧 → 新|
|---:|---:|---:|---:|
|1200|760.648 → 761.649|1354.417 → 1357.605|27,656,192 → 27,664,384|
|20000|1295.773 → 1300.527|1892.616 → 1880.426|27,680,768 → 27,635,712|

[独立压力组](../output/v0.67.0/validation.json)分预算汇总。此处的 35 板回归不能替代公开工程。

|每网预算|整板|连通网|展开|长度 µm|过孔|搜索 ms|采样峰值 B|
|---:|---:|---:|---:|---:|---:|---:|---:|
|1200|35/35|6220/6220|1851716|39773102|6236|1583.046|38,539,264|
|20000|35/35|6220/6220|2665069|39516822|6248|2730.228|38,641,664|

[正式验收](../output/v0.67.0/independent/peak.json)用时 3398.237 秒，前版 3604.850 秒。[调度阶段](../output/v0.67.0/release_schedule.json) 2830.607 秒，主板组 2830.565 秒，其他板组 661.060 秒，部分时间重叠。采样进程树工作集和峰值 3,944,194,048 B，可重复计共享页。单题预算由独立记录判定。耗时不含打包与回下载，未达到 15 至 30 分钟的迭代目标。

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。正式复跑使用隔离的 CPython 3.13.3 虚拟环境，关闭系统和用户级 site-packages，核对[分发包版本](../output/v0.67.0/independent/python.json)，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_066`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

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
$run = "build/s67$env:AIEDA_RELEASE_RUN"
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
python -B experiments/test_port_fit.py
python -B experiments/test_portable_fast.py
python -B experiments/test_transfer_factors.py
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/paired_045.py --before $env:AIEDA_066 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project67" --detail
python -B experiments/acceptance_stages.py output/v0.67.0/project67 --detail
python -B experiments/contract_051.py --results output/v0.67.0 --out "$run/contract-archive.json"
python -B experiments/test_phase_package.py output/v0.67.0/project67/peers/12/cold/initial
```

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。上版首次预检曾因宿主对另一站点的 Git 参数而拒绝，保留该记录。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

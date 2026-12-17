# v0.68.0 公开十题复验与接口成本

**正式 L3 保持 6/10，定向通过待复验 0。** 第 9 题八层 BGA 更换工艺重新扇出，制造缺证 5 项变为 3 项，热压力样本退化。第 11 题高速存储严格合格网净增 2 条，物理开路仍有 25 个。下一轮优先在原预算内恢复异面连接，同时为第 5 题寻找有完整装配资料的 USB 接口，继续核对第 9、15 题共用的八层制造条件。

## 逐题结果

[冻结需求](../examples/acceptance/public.json) · [分级规则](acceptance-stages-060.md) · [原合同](acceptance-v1.md) · [公开分母](../output/v0.68.0/current_public.json) · [重建与已知限制](project-068.md)

|公开需求|L1|L2|L3|L4|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.68.0/project68/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.68.0/project68/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.68.0/project68/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|[4 多路 DC-DC](../output/v0.68.0/project68/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.68.0/project68/peers/5/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|[6 CAN 与 RS-485](../output/v0.68.0/project68/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[9 高密度 BGA 数字](../output/v0.68.0/project68/peers/9/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[11 高速存储](../output/v0.68.0/project68/peers/11/contract.json)|FAIL|FAIL|FAIL|FAIL|FAIL|
|[12 三相功率](../output/v0.68.0/project68/peers/12/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[15 高密度综合](../output/v0.68.0/project68/peers/15/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|
|累计通过|9/10|9/10|6/10|0/10|0/10|

未分级 0，L1 至 L3 的通过集合不变。原合同 FAIL 3、UNKNOWN 6、UNSUPPORTED 1。第 5 题的 M09 通过，M10 和 M11 尚缺定位柱配合及装配后测试证据，热压力温升 79.226 K。第 15 题叠层适用性和混合装配未证，ADC 误差约 1.965% 超出 1%。不跨修订拼合通过项。封存题只做完整性与工具自检。无投产、实物或认证结论。

### 第 9 题 · 八层数字 · `fa3b178b`

- 同一板图的 M10、M11、M14 通过。逐网、逐球、探点、钻孔及上下开窗均按新修订核对。M09 仍缺内层残铜要求、孔镀与孔偏、阻焊套准。工艺缺项 5 项中关闭 3 项，新开 1 项，剩 3 项。名义值和最坏保证分开登记。
- [错件与工艺反例](../output/v0.68.0/project68/peers/9/negative.json)覆盖 22 项工程输入、52 项制造输入和 6 项重开检查。旧版重开漏报热阻断，现按实际铜图的位置选择供电工况。嵌套层冲突、移除工况和以其他同厂页面冒充公差来源均不得使候选合格。
- 在归档的功耗压力样本下，温升从 22.621 K 增至 63.462 K，超过 30 K。缺少实际工况上界，M05 仍为 UNKNOWN。不同离散的电热研究单独留档，不改变此项。见[温升及网格边界](project-068.md#温升与网格)。

### 第 11 题 · 八层高速存储

- [独立核算](../output/v0.68.0/independent/ddr-witness.json)按每段铜、过孔连接与实际叠层重算。原有 40 对配长合格项全部保留，增加 26 对。超差从 32 对降至 6 对，另有 18 对未测。残桩总长减少 478 µm，DQ7 和 DQ3 局部增加。17 项反例覆盖图形、预算和判定。
- 严格合格从 76/110 到 78/110，实际连通仍为 85/110。两次冷启动均停在几何阻断，没有可重开修订。完整连接、时序与制造数据均未通过。

## 日常和验收成本

[逐次证据索引](../output/v0.68.0/validation.json)采用 o200k_base。下表每格依次为调用次数、请求/响应字节、输入/输出 Token 和累计秒数。详情包括两次独立冷启动。第 11 题没有可重开的工程，MCP 缺测。缺测不按零成本估算。
|公开需求|CLI 简报|MCP 整板简报|CLI 详情|
|---|---|---|---|
|1|1 · 908/824 · 312/310 · 4.196|1 · 1020/1264 · 345/455 · 4.232|2 · 1844/11430 · 632/4770 · 9.837|
|2|1 · 920/1518 · 302/473 · 140.279|1 · 1032/2020 · 335/618 · 136.211|2 · 1868/430330 · 612/161500 · 547.796|
|3|1 · 837/810 · 279/298 · 1.670|1 · 949/1250 · 312/448 · 1.660|2 · 1702/12676 · 566/5052 · 3.438|
|4|1 · 869/990 · 289/331 · 0.245|1 · 981/1443 · 322/478 · 0.235|2 · 1766/13034 · 586/5266 · 0.488|
|5|1 · 846/1034 · 283/361 · 9.106|1 · 958/1494 · 316/512 · 9.437|2 · 1720/16449 · 574/6154 · 20.755|
|6|1 · 861/1120 · 282/370 · 22.113|1 · 973/1583 · 315/524 · 21.954|2 · 1750/43160 · 572/16498 · 69.991|
|9|1 · 879/1079 · 290/375 · 7.839|1 · 991/1541 · 323/529 · 7.730|2 · 1786/13430 · 588/5544 · 15.352|
|11|1 · 919/1799 · 298/606 · 6.794|缺测|2 · 1866/1760250 · 604/663138 · 13.134|
|12|1 · 915/1084 · 302/354 · 1.478|1 · 1027/1546 · 335/506 · 1.447|2 · 1858/14830 · 612/6010 · 3.017|
|15|1 · 923/1572 · 310/543 · 23.721|1 · 1035/2071 · 343/703 · 23.950|2 · 1874/20538 · 628/8220 · 47.029|
|本轮合计|10 · 8877/11830 · 2947/4021 · 217.441|9 · 8966/14212 · 2946/4773 · 206.856|20 · 18034/2336127 · 5974/882152 · 730.837|
|上轮合计|10 · 8877/11784 · 2947/4007 · 229.761|9 · 8966/14171 · 2946/4752 · 214.417|20 · 18034/2331250 · 5974/880300 · 770.940|

相同的 10 题默认 CLI 响应合计 11784 → 11830 B、4007 → 4021 Token，累计耗时 229.761 → 217.441 秒。其中八层数字为 1042 → 1079 B、362 → 375 Token、7.049 → 7.839 秒，高速存储为 1789 → 1799 B、605 → 606 Token、6.835 → 6.794 秒。按单次均值，CLI 简报相对详情减少的字节和 Token 比例分别为八层数字 83.93%、86.47%、高速存储 99.80%、99.82%。生成简报仍需实际求解。需求解析 MCP 另计 10 次，输入/输出 4316/12600 B、1447/4146 Token，共 69.505 秒。

## 通用能力与专用改动

复用 `hardware_project`、原理图、扇出、规则布线、热模型、测试接入、制造文件及回读。按[改动清单](../output/v0.68.0/independent/change-scope.json)列出生产程序、验证器和发布工具的变化，代码量只用于评估维护负担。其余 8 道公开题的修订均未变。

|范围|文件数|增加行|删除行|适用边界|
|---|---:|---:|---:|---|
|共享 Rust|23|2330|124|配长、整链换层、通孔、掩膜、热源、局部几何筛选与重开|
|BGA|4|215|20|允许同域共孔的封装及工艺组合|
|高速存储|1|2|1|启用已有域的预算内时序优化|
|库数据|2|103|0|可选工艺卡和摘要|
|独立复核|19|1785|77|工艺、网格和长度核算、失效注入|
|发布调度|3|323|3|Windows 子进程退出和失败清理|
|版本|2|2|2|清单和锁文件|

## 复现性与计算成本

Windows x64 程序 24,905,216 B，增加 165,888 B，SHA-256 为 `dfd0f5dcc20b3118b59e5e6f0ed8075b628ef547c0837f697bab5c7383f7855e`。从另一目录核对 1174 个输入后重建，[二进制对照](../output/v0.68.0/rebuild.json)中 COFF 时间、调试时间和 PDB GUID 共差 20 字节，其他字节相同。两程序各运行 30 项电源重开反例，结果与冻结基准相同。隔离构建和正式程序分别重建第 9、11 题，核对前者的修订与交付回执、后者的铜记录与阻断。

格式、静态检查及 Clippy 通过。锁定依赖离线执行 Debug 与 Release，各通过 671 项。默认忽略的 `legacy_gate_ablation` 在两个配置下分别单独运行。另跑 102 项 Python 单测与工艺脚本，主流程中的 3 项可选 PDF 测试随归档解析测试补跑，7 项均通过。见[测试摘要](../output/v0.68.0/independent/controls.json)。发布调度按并行组持有 Windows 作业对象，工作进程失败时仅终止本次作业的后代。保留不足两组预算时的串行路径。

第一次正式验收在 2520.093 秒后停止。原合成试件把圆形焊盘一律视作不支持。新内核返回可计算的温度场且超温，旧断言报 `native negative curved`。保留[失败摘要与对照](../output/v0.68.0/independent/round-coupon.json)。只更新独立试件、验收调用和检查。原程序、依赖及测试输入摘要一致，重新使用已核实的构建和 Rust 测试记录，全部工程、冷启动及判定在新目录重跑。

历史程序仍复现旧 16 项拒绝。新版用原样例，沿圆弦积分重建热源，以 SciPy 解 7,344 节点的完整场，峰值温升 32.286107 K，超出 30 K。最大场差 6.782 × 10⁻⁷ K 以内。将等功率外接正方形伪作圆源时拒绝。16 项拒绝中另将圆源与不支持的精细面铜组合核为错误，其余 15 项与历史一致。试件误差仅适用于其几何与边界。

[电热对照](../output/v0.68.0/independent/rail-crossover.json)从 v0.67.0 MCU 工程回读三组 200 µm 输入。每组两版本交替各三次，18 个独立进程，原始响应与归档均一致。候选按行取保守边界，再按原序精确判断相交，未改变铜图或求解容差。三组独立调用的中位耗时分别为 9599.136 → 9351.067、11478.031 → 11214.033、13186.763 → 13106.655 ms。端到端改进幅度有限。

[配对计时](../output/v0.68.0/paired.json)使用上版和本版，在 35 块板、两档预算各跑三轮，210 对几何摘要一致。表中为三轮整组耗时中位数和单次最大工作集。观测包含主机抖动，不作普遍提速承诺。CANNLab 固定主机连接失败，未取得本版 ARM64 回执。

|预算|整组搜索 ms 旧 → 新|整组冷调用 ms 旧 → 新|工作集峰值 B 旧 → 新|
|---:|---:|---:|---:|
|1200|748.907 → 745.948|1294.935 → 1284.999|27,836,416 → 27,893,760|
|20000|1248.886 → 1266.499|1790.796 → 1809.669|27,820,032 → 27,873,280|

[独立压力组](../output/v0.68.0/validation.json)分预算汇总。此处的 35 板回归不能替代公开工程。

|每网预算|整板|连通网|展开|长度 µm|过孔|搜索 ms|采样峰值 B|
|---:|---:|---:|---:|---:|---:|---:|---:|
|1200|35/35|6220/6220|1851716|39773102|6236|1417.794|39,284,736|
|20000|35/35|6220/6220|2665069|39516822|6248|2360.945|39,206,912|

[正式验收](../output/v0.68.0/independent/peak.json)用时 3316.942 秒，前版 3398.237 秒。[调度阶段](../output/v0.68.0/release_schedule.json) 2762.829 秒，主板组 2762.783 秒，其他板组 659.305 秒，部分时间重叠。采样进程树工作集和峰值 4,072,296,448 B，可重复计共享页。单题预算由独立记录判定。耗时不含打包与回下载，未达到 15 至 30 分钟的迭代目标。

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。正式复跑使用隔离的 CPython 3.13.3 虚拟环境，关闭系统和用户级 site-packages，核对[分发包版本](../output/v0.68.0/independent/python.json)，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_067`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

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
$run = "build/s68$env:AIEDA_RELEASE_RUN"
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
python -B experiments/paired_045.py --before $env:AIEDA_067 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/refined_coupon_056.py $env:AIEDA_067 --sensitivity
python -B experiments/refined_coupon_056.py $env:AIEDA_EXE --sensitivity --round-lands
python -B experiments/rail_perf_050.py --archive output/v0.67.0/project67 --reference $env:AIEDA_067 --candidate $env:AIEDA_EXE --repeat 3 --out "$run/rail-crossover"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project68" --detail
python -B experiments/acceptance_stages.py output/v0.68.0/project68 --detail
python -B experiments/contract_051.py --results output/v0.68.0 --out "$run/contract-archive.json"
python -B experiments/test_ddr_witness.py output/v0.67.0/project67/peers/11/cold/initial output/v0.68.0/project68/peers/11/cold/initial
python -B experiments/test_phase_package.py output/v0.68.0/project68/peers/12/cold/initial
```

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。上版首次预检曾因宿主对另一站点的 Git 参数而拒绝，保留该记录。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

# v0.72.0 组合设计与公开十题复验

**正式 L3 6/10，定向通过待复验 0。** 下一块优先复核高速存储的同网铜、时钟角点和叠层。USB 的定位柱配合、BGA 的同厂工艺证据以及综合板的叠层与混装证据仍缺。L1、L2 均由 9/10 提到 10/10。完整修改和回滚 M12 由两题增加到三题。L4 与原合同均为 0/10。

[冻结输入](../examples/acceptance/public.json) · [分级规则](acceptance-stages-060.md) · [1.0 合同](acceptance-v1.md) · [原题分母](../output/v0.72.0/current_public.json) · [验收索引](../output/v0.72.0/validation.json)

## 十题共用同一程序

|公开需求|L1|L2|L3|L4|原合同|M12|
|---|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.72.0/project72/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|PASS|
|[2 四层 MCU](../output/v0.72.0/project72/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|PASS|
|[3 多通道精密 ADC](../output/v0.72.0/project72/peers/3/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|PASS|
|[4 多路 DC-DC](../output/v0.72.0/project72/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.72.0/project72/peers/5/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|UNKNOWN|
|[6 CAN 与 RS-485](../output/v0.72.0/project72/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[9 高密度 BGA 数字](../output/v0.72.0/project72/peers/9/contract.json)|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|UNKNOWN|
|[11 高速存储](../output/v0.72.0/project72/peers/11/contract.json)|PASS|PASS|FAIL|FAIL|FAIL|UNKNOWN|
|[12 三相功率](../output/v0.72.0/project72/peers/12/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|UNKNOWN|
|[15 高密度综合](../output/v0.72.0/project72/peers/15/contract.json)|PASS|PASS|UNKNOWN|FAIL|FAIL|UNKNOWN|
|通过|10/10|10/10|6/10|0/10|0/10|3/10|

未分级 0，已通过等级无退化。原合同 FAIL 3、UNKNOWN 7。第 1、11 题修订变化，其余八题修订相同。原始第 11 题的开路、超差和未测项见[前次证据](validation-071.md)。另行保留[历史基准合同](../output/v0.72.0/contract.json)的 FAIL，该合同不替代十题矩阵。未揭盲，生产、测量和认证均无结论。

|题号|同一修订的结果与剩余工作|
|---|---|
|5|[USB 的 M09 通过](../output/v0.72.0/project72/peers/5/manufacturing.json)。定位柱与孔的配合缺证，M10、M11 保持 UNKNOWN。压力温升 79.226 K，超过 30 K。|
|9|[BGA 的 M09](../output/v0.72.0/project72/peers/9/manufacturing.json) 缺对应工艺的内层残铜要求、孔位和镀层、阻焊套准证据。压力温升 38.245 K，实际负载上界仍缺。|
|11|[独立回读](../output/v0.72.0/project72/peers/11/manufacturing.json)确认 110 网连通，M10、M11 通过，M09 留下 18 条同网开缝记录、8 个封闭空腔及叠层缺证。[电气复算](../output/v0.72.0/project72/peers/11/electrical.json)中以 ±20 ppm 比例时钟计，快角为 400.008 MHz，周期 2.499950001 ns，较 2.5 ns 短约 0.05 ps。处理器和存储器的应用限制拦截 M02、M07。18 个测试接触点的几何通过不能弥补这些缺口。|
|15|[综合板的 67 网](../output/v0.72.0/project72/peers/15/manufacturing.json)保持连通。叠层、混装配合及装配后接入未证。ADC 误差约 1.965%，超过 1%。|

[高速总线研发记录](ddr-readback.md)和[早期独立传输矩阵](../output/v0.72.0/transfer52/winner.json)分别保留。后者的联合电源与参考网络连通，展开 909,550 次，总计 100 网连通、10 网开路，仍未合格。完整工程的 110/110 不能改写这个独立实验。

## 声明、修改和撤销

共用 `hardware_project`、本地库、层级原理图、网表、布线、测试接入及制造输出。AI 选择模块和实物器件，声明端口、负载、工艺和尺寸。接入范围见[目录与拓扑](catalog-projects.md)、[MCU 与采集和接口组合](composition-attached.md)、[电热工况](rail-screens.md)和[失败诊断](composition-diagnostics.md)。无适用模型时要保留未验证项。

|公开题|本次修改的网络|不变网络数|验证会话帧数|
|---|---|---:|---:|
|[1 模拟采集](../output/v0.72.0/project72/peers/1/edit.json)|F1、GND|11|25|
|[2 MCU](../output/v0.72.0/project72/contract.json)|GND、VCC|18|29|
|[3 精密采集](../output/v0.72.0/project72/peers/3/edit.json)|AIN1、GND|20|25|

三项均核对父子修订、拒绝路径、冷算与撤销后的设计及收据。帧数包含验收动作，和下表的日常调用分开计量。其他七题的 M12 证据不足。

## 工程调用与验收成本

用同一组十题，保留各次调用的 `cost.json` 和 `compact/mcp.json`。每格从左到右是调用数、请求/响应字节、输入/输出 Token 和累计秒数。按 `o200k_base` 计数。MCP 只计首个整板请求，CLI 详情为两次冷算。上版第 11 题没有 MCP，缺测不计零。

|题号|CLI 简报|MCP 整板简报|CLI 详情|
|---|---|---|---|
|1|1 · 908/824 · 312/302 · 6.162|1 · 1020/1264 · 345/447 · 6.782|2 · 1844/11430 · 632/4812 · 10.989|
|2|1 · 920/1518 · 302/473 · 292.004|1 · 1032/2020 · 335/618 · 451.041|2 · 1868/430330 · 612/161500 · 470.614|
|3|1 · 837/810 · 279/298 · 1.901|1 · 949/1250 · 312/448 · 2.120|2 · 1702/12676 · 566/5052 · 3.456|
|4|1 · 869/990 · 289/331 · 0.430|1 · 981/1443 · 322/478 · 0.315|2 · 1766/13034 · 586/5266 · 0.800|
|5|1 · 846/1035 · 283/361 · 16.026|1 · 958/1496 · 316/512 · 13.966|2 · 1720/16450 · 574/6154 · 20.792|
|6|1 · 861/1120 · 282/373 · 30.683|1 · 973/1583 · 315/530 · 38.650|2 · 1750/43160 · 572/16500 · 75.595|
|9|1 · 879/1081 · 290/370 · 17.165|1 · 991/1544 · 323/524 · 11.895|2 · 1786/13435 · 588/5512 · 19.808|
|11|1 · 919/2158 · 298/729 · 12.220|1 · 1031/2757 · 331/935 · 12.435|2 · 1866/22860 · 604/9134 · 27.376|
|12|1 · 915/1084 · 302/354 · 1.624|1 · 1027/1546 · 335/506 · 1.524|2 · 1858/14830 · 612/6010 · 3.054|
|15|1 · 923/1572 · 310/572 · 10.811|1 · 1035/2071 · 343/723 · 10.500|2 · 1874/19600 · 628/7980 · 18.673|
|本轮|10 · 8877/12192 · 2947/4163 · 389.026|10 · 9997/16974 · 3277/5721 · 549.228|20 · 18034/597805 · 5974/227920 · 651.158|
|上轮|10 · 8877/11831 · 2947/4050 · 210.214|9 · 8966/14213 · 2946/4792 · 199.782|20 · 18034/2343001 · 5974/885015 · 561.974|

同输入默认 CLI 响应增加 361 B、113 Token。第 11 题交付可重新打开的工程，简报由 1,799 B、609 Token 变为 2,158 B、729 Token。该题两次详情合计从 1,768,054 B 降到 22,860 B。仅对两版都有的九题，MCP 响应为 14,213 → 14,217 B、4,792 → 4,786 Token，耗时 199.782 → 536.793 秒。

本轮整板求解成本明显上升。第 2 题 CLI 简报耗时 141.246 → 292.004 秒，CPU 137.953 → 285.844 秒，MCP 首次调用 138.634 → 451.041 秒。该题简报字节与 Token 均未下降。[调度](../output/v0.72.0/release_schedule.json)在同机并行研发负载下运行，历史与矩阵并发上限 5/3 → 3/1，调度阶段墙钟 2,613.476 → 6,943.018 秒。上述变化不能直接归因于单一算法。各题仍按原限额验收。

## 同程序组合实验

锁定 [23 份输入](../examples/composition)和 353 份库数据，库摘要 `a5cfd743db1be0f3114cf6ad55254a95506828151d8e415852bf4b1accf9546a`。使用同一 CLI 生成二层采集、阻容网络、控制器、电源、四层多接口等设计。正式程序与空目标目录重建程序分别对全部输入独立生成并复核 [500 份交付文件](../output/v0.72.0/independent/composition.json)。文件内容逐字节一致。每次复核都检查 L2 连通、几何、CAM、M09、M10 和 M11，合计 276 项通过。

|程序|调用数|输入/输出 B|输入/输出 Token|生成秒|独立检查秒|
|---|---:|---:|---:|---:|---:|
|正式|23|30448/35537|10945/12462|84.282|14.51|
|重建|23|30448/35583|10945/12485|63.678|11.85|

简报包含计时，独立测量时有并行任务。以 [MCU 加 ADC 和双接口](../examples/composition/attached.json)为例，正式程序一次输入 1,725 B、613 Token，输出 1,536 B、496 Token，墙钟 26.334 秒，采样 CPU 80.094 秒，峰值驻留约 218 MiB，生成 26 份文件。设计、电气和生产结论按各自证据读取。上述六项数据检查没有覆盖全部额定和应用工况，组合实验不加到十题分母。

[补充重放索引](../output/v0.72.0/independent/replays.json)记录六批模块实验共 81 条复核记录和高速存储三种声明的 9 份包。计数含重复和修改。11 批早期实验由对应的历史判据重放。按当前判据重新审查早期包时，旧通孔成品孔径和盖油资料不足，保留原失败。12 条旧路径对应 9 份不同输入，按原输入重建后 7 份通过六项检查，2 份保留电热超限，最高温升分别约为 73.23 K、112.50 K。

## 代码和开销

从 v0.71 到本次验证输入，按[文件清单](../output/v0.72.0/independent/change-scope.json)分组，包含内嵌测试。板级和总线目录都含共用算法，不能把整组新增行视为某一板专用实现。行数用于定位维护负担。

|范围|文件|增加行|删除行|
|---|---:|---:|---:|
|通用 Rust 内核与结构化操作|80|14966|399|
|板级与接口|42|6511|382|
|总线与 DDR|39|8456|161|
|独立判据、验证脚本与测试|68|29292|395|
|库数据和相邻索引|23|1401|1|
|组合示例|23|2671|0|
|版本清单|2|3|3|

[压力板](../output/v0.72.0/validation.json)按每网 1,200 和 20,000 两档，各通过 35/35 板、6,220/6,220 网。分别展开 1,851,716 和 2,665,069 次，总线长 39,773,102 和 39,516,822 µm，过孔 6,236 和 6,248 个。[两程序配对](../output/v0.72.0/paired.json)按整组三轮计算，210 对均保留。

|每网预算|整组冷算中位秒 旧 → 新|搜索中位秒 旧 → 新|最大工作集 B 旧 → 新|
|---|---|---|---|
|1200|4.455 → 4.381|1.754 → 1.745|28,737,536 → 41,533,440|
|20000|4.722 → 5.008|2.689 → 2.780|28,749,824 → 41,492,480|

[单独电热复算](../output/v0.72.0/independent/rail-crossover.json)沿用 v0.67 的三个 200 µm 请求，每组三轮交替计时，含启动与 JSON。新旧响应字节相同。分片、平面和精细网格的旧版耗时中位数除以新版，分别为 1.098、0.981、1.190。[相同程序的前一轮](../output/v0.72.0/independent/rail-crossover-prior.json)为 0.984、0.800、0.608。并行负载变化大，不推断稳定加速。[旧版试片](../output/v0.72.0/independent/coupons/071.json)和[新版试片](../output/v0.72.0/independent/coupons/072.json)去除程序摘要后的五例结果一致。

## 构建和失败记录

Windows x64 程序 27,938,816 B，SHA-256 为 `4741a6c8be4fbaf89f2d08b30339078d95b1b510e9380efa5a56f4acc9eecb52`。[隔离重建](../output/v0.72.0/rebuild.json)在 COFF 时间、调试时间和 PDB GUID 上有 23 个字节差异，其余相同。Debug 和 Release 各通过 887 项，默认忽略的历史消融另行执行。[Python 单测](../output/v0.72.0/independent/checkers.json)共 120 项，另运行工艺复核、封存完整性检查及自检。固定回归 1,585 例无失败，保留原始故障样本和 1,080 组采样。

首轮完整验收在旧传输矩阵失败，随后修复前缀搜索。第二轮因新增诊断字段改变了拒绝反例的错误文本而被独立判据拦截。按代次精确匹配，旧版与新版的错误文本相互替换都会被拒绝。校验脚本变更后旧回放摘要也被拦截，本版用全新目录完整重算。首次补充工作进程测试在 Windows 清理时遇到文件占用，完整补测通过，保留并发清理风险。正式包未纳入后续开发分支。

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。正式复跑使用隔离的 CPython 3.13.3 虚拟环境，关闭系统和用户级 site-packages，核对[分发包版本](../output/v0.72.0/independent/python.json)，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_071`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:AIEDA_RELEASE_RUN = 'rerun'
$env:AIEDA_SPLIT_RELEASE = '1'
$env:AIEDA_TOTAL_WORKERS = '3'
$env:AIEDA_MATRIX_WORKERS = '1'
$run = "build/s72$env:AIEDA_RELEASE_RUN"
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
python -B -m unittest experiments.test_module_heat
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/paired_045.py --before $env:AIEDA_071 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/refined_coupon_056.py $env:AIEDA_071 --sensitivity --round-lands
python -B experiments/refined_coupon_056.py $env:AIEDA_EXE --sensitivity --round-lands
python -B experiments/rail_perf_050.py --archive output/v0.67.0/project67 --reference $env:AIEDA_071 --candidate $env:AIEDA_EXE --repeat 3 --out "$run/rail-crossover"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project72" --detail
python -B experiments/acceptance_stages.py output/v0.72.0/project72 --detail
python -B experiments/contract_051.py --results output/v0.72.0 --out "$run/contract-archive.json"
$w = Get-Content -Raw -Encoding UTF8 output/v0.69.0/independent/first-stage.json | ConvertFrom-Json
python -B experiments/test_ddr_witness.py output/v0.68.0/project68/peers/11/cold/initial output/v0.71.0/project71/peers/11/cold/initial --prefix-sha256 $w.sha256
python -B experiments/test_phase_package.py output/v0.72.0/project72/peers/12/cold/initial
python -B experiments/ddr_contacts.py output/development/contacts
foreach ($suite in @('acquisition','diagnostics','nested','rail-shunts','terminals','thermal-copper')) {
    python -B experiments/composition.py --modules --two-layer --audit "output/composition-modules/$suite"
}
```

`test_ddr_witness.py` 将早期阻断记录对照到 v0.71。当前完整工程由本轮十题矩阵和分级复核。补充模块复核和接触点回放读各自的历史实验目录。

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

# AI-EDA v0.64.0 工程与性能验证

[验收合同](acceptance-v1.md) · [分级判据](acceptance-stages-060.md) · [本轮接口](project-064.md) · [上轮](validation-063.md) · [十题原合同](../output/v0.64.0/current_public.json)

## 公开题分级

公开组正式 L3 由 4/10 增至 5/10。本轮新增双路降压板，已通过的双通道采集板、四层 MCU、精密采集和 CAN 与 RS-485 板均保持 L3。USB 板仍为 L2，缺可追溯的混合孔薄板叠层组合。第 9、11、12、15 题未分级。原合同 0/10，11、12、15 仍为 FAIL。第 9 题的预研不计入本版。五道独立盲题继续封存。

无实物阶段，L3 表示同版设计和制造数据已通过独立复核。整板电气合格、生产放行、实测和认证均无通过结论。

|原题与证据|L1 设计|L2 连通|L3 制造数据|L4 整板离线|原合同|
|---|---|---|---|---|---|
|[1 两层模拟采集](../output/v0.64.0/project64/peers/1/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[2 四层 MCU](../output/v0.64.0/project64/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[3 多通道精密 ADC](../output/v0.64.0/project64/peers/3/contract.json)|PASS|PASS|PASS|UNSUPPORTED|UNSUPPORTED|
|[4 多路 DC-DC](../output/v0.64.0/project64/peers/4/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|[5 USB 差分](../output/v0.64.0/project64/peers/5/contract.json)|PASS|PASS|UNKNOWN|UNSUPPORTED|UNSUPPORTED|
|[6 CAN 与 RS-485](../output/v0.64.0/project64/peers/6/contract.json)|PASS|PASS|PASS|UNKNOWN|UNKNOWN|
|9 高密度 BGA 数字|未分级|未分级|未分级|未分级|UNKNOWN|
|11 高速存储|未分级|未分级|未分级|未分级|FAIL|
|12 三相功率|未分级|未分级|未分级|未分级|FAIL|
|15 高密度综合|未分级|未分级|未分级|未分级|FAIL|
|累计通过|6/10|6/10|5/10|0/10|0/10|

原合同中 3 项 FAIL、5 项 UNKNOWN、2 项 UNSUPPORTED。第 3、5 题的 M12 缺修改和回滚重放。保留第 1 题旧板约 38.15 K 温升以及第 5、6 题热反例。第 2 题仍缺负载、时钟与外部连接条件。[历史合同](../output/v0.64.0/contract.json)的 M07 超限没有改判。

原题双冷启动每次按 8 个逻辑核、8,192 MiB、1,800 秒复核，零人工编辑。文件数含工程回执。各份结论只用同一修订和铜图的证据。上版已分级的 1、2、3、5、6 题逐一比较首次工程目录，含回执全部逐字节一致。

|题号|修订前八位|两次墙钟 s|两次进程峰值 B|每次文件数|
|---|---|---:|---:|---:|
|[1](../output/v0.64.0/project64/peers/1/cold/cold.json)|`ea355ca9`|4.818 / 5.063|34,820,096 / 34,140,160|22|
|[2](../output/v0.64.0/project64/cold/cold.json)|`85b73d59`|325.476 / 269.000|137,621,504 / 143,609,856|25|
|[3](../output/v0.64.0/project64/peers/3/cold/cold.json)|`b7c339cf`|1.729 / 1.773|47,554,560 / 47,316,992|24|
|[4](../output/v0.64.0/project64/peers/4/cold/cold.json)|`ad04948d`|0.249 / 0.252|13,787,136 / 13,709,312|24|
|[5](../output/v0.64.0/project64/peers/5/cold/cold.json)|`e2d924ec`|28.901 / 28.676|62,312,448 / 62,083,072|24|
|[6](../output/v0.64.0/project64/peers/6/cold/cold.json)|`ff205d64`|47.052 / 38.808|109,387,776 / 109,285,376|24|

## 双路降压板

[冻结需求](../output/v0.64.0/project64/peers/4/cold/initial/input.json)保留原尺寸、层数、性能与资源约束。实现见[工程入口与证据边界](project-064.md)。两路变换器的开关节点、电感后输出、自举与反馈分别核对，输入与地共用。两路输入、输出和开关网络从实际焊盘连接关系识别。不会把开关端当作稳压输出。

- [最终工程](../output/v0.64.0/project64/peers/4/cold/initial/package)有 23 件、60 个端子、10 网。两页原理图、14 份制造文件，25 个过孔和 12 个通孔引脚。按实装引脚、导线、孔壁和层铜重建连通关系。12 个电容的接入单列核对。
- [开发记录](../output/v0.64.0/independent/buck/history.json)保留 9 次试验和原始摘要。首次供电主干搜索仍有 SWA 开路，后续方案连通。最早的连通板有 4 条同网窄缝，外层铜面积相对差 81.403%。第 3 次外层相对差降至 0.265%，仍有 2 条窄缝。第 4 次在未提交的短支路上重新寻找同层路径，外层相对差为 0.258%，未检出开口窄缝或封闭空腔。此后修正读回与拒绝逻辑，开发结果单独保留。
- [同修订制造复核](../output/v0.64.0/project64/peers/4/manufacturing.json)使用四层 35 µm 铜与可追溯的介质，名义过孔刀径、成孔、焊盘直径依次为 390、350、650 µm。最小线宽和异网铜距为 200 µm。GND、VIN、OUTA、OUTB 均可接触。按两轴各偏 50 µm、刀径增加 75 µm，最差探针钻孔避让在 VIN，余量 136.789 µm。OUTA 的接触窗口压力余量仅 40 µm。
- 方针边长按 640 µm，孔径名义 1,020 µm。仅按截面对角线作名义比较时有余量。若成品孔径再减 76 µm，轴向各偏 50 µm，则所需直径比可用直径多约 102.518 µm。该附加压力不属于冻结的名义门槛，方针装配没有实物保证。孔环余量与插入余量不同。
- [电气复核](../output/v0.64.0/project64/peers/4/electrical.json)给出同时满载功率 7.64 W。按 80% 效率目标反推，可容许的总损耗为 1.91 W。该值是上限。23 件实装器件仍缺完整应用额定证据。未取得全负载纹波、稳定性、效率及温升的完整证明。工程保留 `structure_only`、`upstream`。
- [拒绝测试](../output/v0.64.0/project64/peers/4/negative.json)验证改写反馈、调换端子、删除上游阻断与移用旧版本回执等情形。开发时 26 项扩展复开检查曾分别漏检 24、19、9 项，改进后全部检出。新增外接端口检查再暴露 4 项问题。独立读取最终工程时同时核对设计、请求、布线、测试接入、制造清单和回执摘要，阻止同板标识下混用不同铜图。

## 使用成本

原有硬件简报 MCP 共 10 次，请求和响应分别为 4316 / 12602 B、1447 / 4148 Token。总耗时 76.22869 秒。下表单列各项整板操作的累计值。Token 采用 o200k_base。

|题号|操作|调用次数|请求/响应 B|输入/输出 Token|耗时 s|
|---|---|---:|---:|---:|---:|
|1|默认整板 CLI|1|908 / 824|312 / 310|4.37248|
|1|详细验收 CLI|2|1844 / 11430|632 / 4770|9.88179|
|1|默认整板 MCP|1|1020 / 1264|345 / 455|4.27565|
|1|读取回执与 BOM|2|683 / 7767|276 / 3382|0.00041|
|1|错误读取被拒|1|320 / 278|129 / 70|0.00009|
|1|修改审计 MCP|25|7499 / 306248|2687 / 127459|4.86934|
|1|修改冷算 CLI|1|1175 / 654|429 / 247|4.76365|
|2|默认整板 CLI|1|920 / 1518|302 / 473|152.26123|
|2|详细验收 CLI|2|1868 / 430330|612 / 161500|594.47631|
|2|默认整板 MCP|1|1032 / 2020|335 / 618|147.59407|
|2|读取回执与 BOM|8|2763 / 284930|1056 / 116893|0.00233|
|2|错误读取被拒|1|320 / 278|123 / 70|0.00015|
|2|修改审计 MCP|29|8677 / 1278026|3096 / 498094|237.57360|
|2|修改冷算 CLI|1|1188 / 651|419 / 262|217.79269|
|3|默认整板 CLI|1|837 / 810|279 / 298|1.68693|
|3|详细验收 CLI|2|1702 / 12676|566 / 5052|3.50152|
|3|默认整板 MCP|1|949 / 1250|312 / 448|1.79293|
|3|读取回执与 BOM|2|683 / 9018|286 / 3898|0.00023|
|3|错误读取被拒|1|320 / 278|134 / 70|0.00014|
|4|默认整板 CLI|1|869 / 990|289 / 331|0.23779|
|4|详细验收 CLI|2|1766 / 13034|586 / 5266|0.50119|
|4|默认整板 MCP|1|981 / 1443|322 / 478|0.23070|
|4|读取回执与 BOM|2|683 / 8637|264 / 3727|0.00031|
|4|错误读取被拒|1|320 / 278|123 / 70|0.00016|
|5|默认整板 CLI|1|846 / 754|283 / 289|28.69097|
|5|详细验收 CLI|2|1720 / 22648|574 / 8646|57.57729|
|5|默认整板 MCP|1|958 / 1189|316 / 431|28.29846|
|5|读取回执与 BOM|2|683 / 14332|274 / 6007|0.00020|
|5|错误读取被拒|1|320 / 278|128 / 70|0.00010|
|6|默认整板 CLI|1|861 / 1120|282 / 370|23.65045|
|6|详细验收 CLI|2|1750 / 43160|572 / 16498|85.85981|
|6|默认整板 MCP|1|973 / 1583|315 / 524|24.28257|
|6|读取回执与 BOM|2|683 / 27672|276 / 11468|0.00031|
|6|错误读取被拒|1|320 / 278|129 / 70|0.00010|

- 第 1 题默认 CLI 每次的响应字节较详细调用均值减少 85.58%，输出 Token 减少 87.00%。上版同题默认 CLI 的响应为 824 B、310 Token，耗时 4.31254 秒。
- 第 2 题默认 CLI 每次的响应字节较详细调用均值减少 99.29%，输出 Token 减少 99.41%。上版同题默认 CLI 的响应为 1518 B、473 Token，耗时 154.31775 秒。
- 第 3 题默认 CLI 每次的响应字节较详细调用均值减少 87.22%，输出 Token 减少 88.20%。上版同题默认 CLI 的响应为 810 B、298 Token，耗时 1.71007 秒。
- 第 4 题默认 CLI 每次的响应字节较详细调用均值减少 84.81%，输出 Token 减少 87.43%。上版未测同题整板调用。
- 第 5 题默认 CLI 每次的响应字节较详细调用均值减少 93.34%，输出 Token 减少 93.31%。上版同题默认 CLI 的响应为 754 B、289 Token，耗时 29.22173 秒。
- 第 6 题默认 CLI 每次的响应字节较详细调用均值减少 94.81%，输出 Token 减少 95.51%。上版同题默认 CLI 的响应为 1120 B、370 Token，耗时 25.59836 秒。

## 跨平台复算

[CANNLab 同源工程](../output/v0.64.0/independent/platform.json)只比较公开输入和输出。快照 `274bcffa`，标准 ARM64 程序 `962787e8`。第 4、3、1、6 题的四进程批次墙钟 25.292 秒，累计 CPU 34.681 秒，核对 90 个条目。第 2、5 题使用下一组同一标准程序的输出。第 4、6 题保留上游阻断，批命令以非零码结束。六题 Windows 与 ARM64 的修订、design.json 和 CAM 一致。下表按每份回执的条目进行逐字节比较，回执本身另列。跨平台差异保留在证据中，分级只采用 Windows 复核。

|题号|一致条目|回执一致|不同文件及字段数量和最大绝对差|
|---|---:|---|---|
|1|20/21|否|source.json 共 5 处，9.99e-16|
|2|24/24|是|无|
|3|23/23|是|无|
|4|23/23|是|无|
|5|21/23|否|review.json 共 109 处，9.95e-14、source.json 共 654 处，3.05e-10|
|6|23/23|是|无|

[编译对照一](../output/v0.64.0/independent/compiler.json)与[编译对照二](../output/v0.64.0/independent/compile-thin.json)各为单作业双程序、六题共 12 个求解进程，最多分配 24 核。两组每组 137 项交付内容在同平台逐字节相同。标准编译 484.417 秒。优化级别 2、关闭 LTO 的构建 100.189 秒，求解批次 203.337 秒，平均使用 2.67 核。保留优化级别 3 与 ThinLTO，改为 32 个代码生成单元并提高编译并行度后构建 126.078 秒，较标准少 73.97%，求解批次 175.249 秒，平均使用 2.87 核。其中两程序最慢单题分别 175.233 与 175.247 秒。编译加速仅指该快照与环境，不能用于估计 Windows 验收提速。

## 维护成本与同机回归

Windows x64 发布程序为 24,074,752 B，比上版增加 170,496 B。SHA-256 为 `eeaaa17ae02feb9ef49afac93cbf2d65ca7a93419a8306250c3b4d26a9d17c41`。在隔离目标目录独立构建，核对 1,138 项源文件和构建输入后，[逐字节比较](../output/v0.64.0/rebuild.json)发现 24 字节不同，均在 COFF 时间戳、三处调试时间戳和 PDB GUID。可执行程序尚未做到逐字节可重复构建。

- Cargo 锁定依赖，离线执行格式检查、静态检查与 Clippy。Debug、Release 各 16 组，分别通过 589 项。默认忽略的 `legacy_gate_ablation` 各另行执行一次，保留两个算例的失败网络，四行 `search_us` 之外的数据完全相同。`reference_legacy_replay` 两种模式均通过。
- 按文件路径统计相对上版的维护成本，含测试。Rust 跨板与公共目录 14 文件 +367/−10 行，双降压目录 2 文件 +810/−32 行。焊盘数据与摘要 2 文件 +136 行。Python 供电审查 4 文件 +1,423 行，跨板复核 11 文件 +474/−116 行，验证调度、发布和相关测试 12 文件 +1,312/−47 行。无新增运行时依赖。代码行数不计入分级。
- 两版在相同 Windows 主机交错运行。每档预算、每版各 35 板、3 轮，逐对比较路由摘要，均相同。表中每轮使用同一组 35 板，耗时为 3 轮总耗时的中位数，峰值按单次调用取最大值。低预算略慢，高预算较快，见[逐次数据](../output/v0.64.0/paired.json)。

|预算|整组搜索 ms 旧 → 新|整组冷调用 ms 旧 → 新|进程工作集峰值 B 旧 → 新|
|---:|---:|---:|---:|
|1,200|819.251 → 821.912|1,462.140 → 1,466.073|28,139,520 → 28,135,424|
|20,000|1,455.164 → 1,399.561|2,093.951 → 2,027.216|28,094,464 → 28,106,752|

## 发布验证用时

[分组运行](../output/v0.64.0/release_schedule.json)从开始到最后一组结束共 2947.399 秒，上轮为 5497.565 秒。按上轮为基数，墙钟缩短率为 46.39%。本轮新增第 4 题，两轮工作量不相同。两档 35 板均为 6,220/6,220 网连通。[完整证据清单](../output/v0.64.0/validation.json)独立绑定各工程和探针反例。

[verify 整体测量](../output/v0.64.0/independent/peak.json)包括以上各组、最终交叉复核及环境和证据摘要，耗时 3452.038 秒。约每秒采样一次，同时在场进程最多 22 个，工作集总和峰值 4,027,572,224 B，主机可用内存最低 9,803,051,008 B。采样可能遗漏瞬时峰值，也可能重复计入共享页。该数字与按单次工程单独测量的预算分列。编译、另行复核、归档和便携包验证另计。仅完整验收已超过 30 分钟，未达到 15 至 30 分钟迭代目标。

|验证组|相对开始 s|用时 s|逻辑核范围|
|---|---:|---:|---|
|primary|0.023|2947.355|0–7|
|history|0.023|1025.159|8–15|
|features|0.023|1206.414|8–15|
|delivery|0.024|952.070|8–15|
|matrices|1025.182|1089.116|8–15|
|precision|1025.182|736.311|8–15|
|ports|1206.437|50.386|8–15|
|legacy_field|1256.823|503.671|8–15|
|peers|2114.298|371.727|8–15|

## 复跑

开发验证在 Windows x64 仓库根目录执行。便携包仅供离线使用，不内置 Cargo、历史程序、独立数值库或测试工具。使用已配置的 CPython 验收环境，保留断言，按原工程准备 Gerbonara、Shapely、SciPy 和本地分词表。配置各个历史版本的 `AIEDA_0xx`、`AIEDA_PREVIOUS`、`AIEDA22` 及历史回放路径。对比版使用 `AIEDA_063`。选择全新目录后缀，保留失败目录。当前主干必须对应待验证源码，不要复用旧引擎或切换版本。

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
$run = "build/s64$env:AIEDA_RELEASE_RUN"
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
python -B experiments/holdout_v1.py check
python -B experiments/holdout_v1.py self-test
python -B experiments/paired_045.py --before $env:AIEDA_063 --current $env:AIEDA_EXE --out "$run/paired.json"
python -B experiments/release_058.py --current all
python -B experiments/contract_051.py --results "$run/results" --out "$run/results/contract.json"
python -B experiments/acceptance_stages.py "$run/results/project64" --detail
python -B experiments/acceptance_stages.py output/v0.64.0/project64 --detail
```

正式发布在尚未建标签时以 `python -B experiments/deliver.py verify` 替代上面的 `release_058.py --current all` 一行。两者会执行同一套完整验收。标签存在时只用上面的回归路径。仓库、索引、对象库和额外 Git 配置均须没有环境覆盖。首次预检曾因宿主对另一站点的 Git 参数而拒绝，保留该记录。仅在独立命令环境排除逐项核实的无关站点配置，环境摘要和 Git 保护逻辑不变。

先比对归档、核实待提交路径并审查完整索引，再用 `deliver.py package --tree <已审查的树> --notes <说明文件>` 在本机复核解压运行、程序和 ZIP。发布动作单独执行 `deliver.py publish --tree <同一棵树> --sha256 <release-locked.json 的 SHA-256>`。仅对已审查提交、源文件与依赖摘要、验收证据和便携包完全一致的重试复用打包结果。输入漂移或证据缺失时停止并使用新目录重新验证。没有跨版免测，也没有从 ARM64 结果补发 Windows 结论。

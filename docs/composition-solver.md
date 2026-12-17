# 多工况电热复核的并发预算与冷算对照

[上轮](composition-timing.md)把匹配预览的提交缩短到一秒内，打开设计和生成预览时仍要重新求解全部工况。这次针对这两步做开发实验，继续使用 `hardware_project`、原有的 MCP 调用、局部布线与制造复核。沿用四层组合板的原始设计声明、器件数据、判据和工艺约束。

## 日常编辑

同一台 Windows 主机，先测 `7ab6580`，再测候选。每份程序各按四路加 CAN、双路的顺序运行一次。每次使用一个新的 MCP 进程，依次打开、按网络选件、预览、读取父修订、提交、撤销、检查恢复、关闭。局部预算为 3,000，四路板从 CTX 选出 line_R，双路从 VIN 选出 C1，各向右移动 100 µm。8 次调用共用原有简报，没有索取计时详情。表中为客户端管道实测秒数。

| 组合与程序 | 打开 | 预览 | 提交 | 8 次合计 | 整轮降幅 | 请求 B / Token | 回复 B / Token |
|---|---:|---:|---:|---:|---:|---:|---:|
| [四路加 CAN，基线](../output/composition-solver/previous/assigned/daily.json) | 90.248 | 68.947 | 0.684 | 159.884 | | 3,391 / 1,244 | 10,571 / 3,859 |
| [四路加 CAN，最终](../output/composition-solver/current/assigned/daily.json) | 47.407 | 20.108 | 0.384 | 67.903 | 57.53% | 3,391 / 1,244 | 10,568 / 3,859 |
| [双路，基线](../output/composition-solver/previous/dual/daily.json) | 37.254 | 24.285 | 0.466 | 62.010 | | 2,868 / 1,051 | 11,038 / 4,101 |
| [双路，最终](../output/composition-solver/current/dual/daily.json) | 20.840 | 7.053 | 0.339 | 28.235 | 54.47% | 2,868 / 1,051 | 11,030 / 4,097 |

各版本的输入字节数、移动步骤、预览差异、子修订与回执均相同。回复长度会随计时数字变化。B 和 Token 均含 JSON-RPC 封装与换行，按本机 `o200k_base` 计数，未计模型费用。日常调用没有采样 CPU 和内存。两轮日常测量与构建、Rust 回归和详细验收分开执行。单次运行会受主机负载影响。

## 并发度的选择

用[同一份四路加 CAN 的板源](../output/composition-process/assigned/package/design.json)和夹具做 `fabrication_review`，以 `detail:true` 保留全部工况数值，禁用修复。每条在独立 CLI 进程里运行，只改 `source.common.budget.logical_cpus`。这个测试跳过重新布局布线，和上表的打开时间口径不同。按 8、4、2、1 的顺序测候选，再以原预算 8 测旧程序。每个候选单独测一轮，测量时未并发运行其他求解任务。

| 程序 | 逻辑 CPU 预算 | 秒 | CPU 秒 | 平均占用核数 | 峰值工作集 MiB |
|---|---:|---:|---:|---:|---:|
| 首次试验 | 8 | 33.539 | 263.19 | 7.85 | 543.2 |
| 首次试验 | 4 | 20.440 | 79.70 | 3.90 | 280.9 |
| 首次试验 | 2 | 31.703 | 62.56 | 1.97 | 149.0 |
| 首次试验 | 1 | 58.719 | 57.83 | 0.98 | 82.8 |
| 基线，与首次试验对照 | 8 | 59.563 | 58.88 | 0.99 | 82.9 |
| 最终候选 | 8 | 20.031 | 78.78 | 3.93 | 280.4 |
| 最终候选 | 4 | 19.827 | 77.84 | 3.93 | 280.0 |
| 最终候选 | 2 | 31.497 | 61.47 | 1.95 | 149.0 |
| 最终候选 | 1 | 58.415 | 58.00 | 0.99 | 83.0 |
| 基线，与最终候选对照 | 8 | 58.919 | 58.16 | 0.99 | 82.9 |

[首次试验](../output/composition-solver/trial/scaling.json)允许同时计算 8 个工况。与 4 个同时求解相比，8 个用时增加了 13.10 秒，峰值工作集增加约 262 MiB。[最终候选](../output/composition-solver/scaling.json)将通用上限收为 4，因此预算 8 和 4 都最多使用 4 个工作线程。没有测试所有主机和网格尺寸，未确定变慢的硬件原因。保留第一次试验的[四路](../output/composition-solver/trial/current/assigned/daily.json)和[双路](../output/composition-solver/trial/current/dual/daily.json)日常记录，两轮共用同一组旧程序日常对照。

CPU 时间和 Windows 进程峰值工作集由 psutil 每 25 ms 采样，平均占用核数为采样 CPU 秒除以经过秒数。最终候选在原预算下较对应基线少等待 38.89 秒，代价是增加 20.63 CPU 秒和约 197.5 MiB 峰值工作集。两轮共 10 次完整回复的 SHA-256 均为 `8e628d49dbd929855bd4f85f71037653c0b91b051a85ab5812828b407b6a4f30`。每次请求 195,711 B / 77,909 Token，回复 150,060 B / 57,831 Token。比较在进程退出后直接核对完整标准输出，仓库只保存摘要。

另用[20 K 上限的双路加 CAN 声明](../output/composition-process/limit20/input.json)运行详细 `hardware_project`。两条高温工况温升达到 25.318 和 25.330 K。基线与候选均返回 `power_or_thermal`，制造输出被拦截，没有写文件，独立复核 UNKNOWN。复核对象与[原失败记录](../output/composition-process/limit20/detail.json)相同。最终轮基线 40.205 秒，请求 1,342 B / 472 Token，回复 474,172 B / 180,986 Token。候选 24.963 秒，请求 1,342 B / 472 Token，回复 474,172 B / 180,986 Token。首次试验的热反例与 Rust 构建有重叠，未用其耗时计算提速。

## 哪些计算可以并行

- [制造复核](../src/hdi/fabrication.rs)在完成探点、连通和输入检查后，把多工况列表交给[现有电热求解器的调度代码](../src/hdi/physics/rail/batch.rs)。线程数取工况数、主机可用并行度、声明逻辑 CPU 数、每 1,024 MiB 内存预算允许一个线程、上限 4 中的最小值。至少使用调用线程。内存配额用于控制并发，实际进程工作集仍需监测。
- 缺少 CPU 或内存预算、包含 refined 热模型、[线程局部任务计量](../src/job/budget.rs)启用时走串行路径，保留工作量扣减、停止请求和原有错误顺序。命中预览复用条件的提交不为该批工况创建求解线程。
- 将连续工况分组，调用线程负责第一组。各组独立复用相容的几何与热算子，每个工况重新构造电流激励和温度初值。单工况的矩阵计算、浮点运算次序、收敛与误差阈值不变。按输入顺序执行后续判据和错误返回。并行时较晚的工况可能已计算，即使较早的工况最终导致拒绝。
- `review_move` 请求增加 `"profile":true` 才会显示 `rail_workers`、`rail_phases_us` 和原有计时。未将运行计时或线程数写入设计、制造包或回执。

## 分段计时和独立回读

[四路加 CAN](../output/composition-solver/bound/assigned/edit/summary.json)和[双路](../output/composition-solver/bound/dual/edit/summary.json)各执行一次带计时的预览和提交，撤销回原修订后再重发相同提交，最后再次撤销。另起进程运行 `review_replay`。两个详细验收项目并行，部分与 Rust 回归时间重叠，下面的绝对时间不能用于计算日常提速。

| 组合 | 操作 | 线程 | 求解 / 复用 | 电热墙钟秒 | 请求秒 | 各工况累计秒 |
|---|---|---:|---:|---:|---:|---:|
| 四路加 CAN | 预览 | 4 | 8 / 0 | 45.498 | 46.010 | 181.177 |
| 四路加 CAN | 匹配提交 | 0 | 0 / 8 | 0.003 | 0.469 | 0.000 |
| 四路加 CAN | 撤销后重提 | 4 | 8 / 0 | 20.431 | 20.816 | 81.269 |
| 双路 | 预览 | 4 | 4 / 0 | 8.161 | 8.675 | 32.054 |
| 双路 | 匹配提交 | 0 | 0 / 4 | 0.002 | 0.429 | 0.000 |
| 双路 | 撤销后重提 | 4 | 4 / 0 | 18.036 | 18.711 | 71.517 |

| 组合 | 操作 | 电网构建 % | 热算子 % | 电气 % | 其中 PCG 占总量 % | 热求解 % | 反馈 % | 更新 % |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 四路加 CAN | 预览 | 0.13 | 0.14 | 85.87 | 84.46 | 13.82 | 0.00 | 0.04 |
| 四路加 CAN | 撤销后重提 | 0.23 | 0.21 | 89.15 | 87.53 | 10.36 | 0.00 | 0.04 |
| 双路 | 预览 | 0.55 | 0.61 | 85.39 | 83.52 | 13.40 | 0.00 | 0.06 |
| 双路 | 撤销后重提 | 0.35 | 0.39 | 82.28 | 80.54 | 16.91 | 0.00 | 0.05 |

`phases_us.power` 为此次请求中电热求解与判据实际占用的墙钟时间。一个工况的 `rail_us` 包含构图、数值计算、更新与收尾，多个工况可以重叠。明细按各自耗时累计后除以工况耗时总和。电气列包括组装导体矩阵、建立预条件器、迭代和损耗回算，PCG 只统计其中[预条件共轭梯度迭代](../src/physics/grid.rs)的耗时。热算子列为初始化或装入缓存，热求解含每轮固定热矩阵的求解。反馈列统计热源映射，更新列含收敛检查及结果生成。分段按微秒截尾，允许显示 0。匹配提交时求解线程数为 0，没有逐工况计时行。

在这两组预览和重提中，PCG 占各工况累计耗时的 80.54% 至 87.53%。下一步可优先测每次迭代中稀疏矩阵乘法和预条件器应用各占多少。保留当前浮点次序、残差门槛和完整结果对照。

| 子修订 | 物料与网络 | 局部变化 | 同修订回读 |
|---|---|---|---|
| [四路加 CAN，c4578dfb](../output/composition-process/assigned/edit/cold/receipt.json) | 64 件、41 网，4 颗 ADS7866IDBVR，1 颗 TCAN332DR | CTX 增长 141 µm、VCC 增长 41 µm，另 39 网未改 | [26 个文件，M09、M10、M11 通过](../output/composition-impact/bound/assigned/edited-independent.json) |
| [双路，4c3167b9](../output/composition-process/dual/edit/cold/receipt.json) | 46 件、29 网，2 颗 ADS7866IDBVR | VIN 增长 100 µm、GND 增长 41 µm，另 27 网未改 | [25 个文件，M09、M10、M11 通过](../output/composition-impact/bound/dual/edited-independent.json) |

两次提交和 CLI 冷算得到同一子修订及回执，CLI 各重新求解 8、4 个工况，均无复用。两次撤销均恢复父修订。逐文件核对设计、可编辑原理图、BOM、PCB、CAM 和回执，两个子包与历史归档相同。按原有独立判据回读，各拒绝 24 个制造反例。重新生成的独立报告与链接所指存档逐字节相同，摘要见[本次汇总](../output/composition-solver/summary.json)。交互简报继续显示独立复核 UNKNOWN。

### 详细验收开销

| 组合 | MCP 次数 | 请求 B / Token | 回复 B / Token | 管道秒 | CLI 冷算请求 B / Token | CLI 冷算回复 B / Token | 冷算秒 | 验收总秒 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 四路加 CAN | 23 | 8,531 / 3,138 | 151,600 / 61,922 | 138.836 | 1,799 / 668 | 888 / 380 | 72.802 | 215.888 |
| 双路 | 23 | 7,481 / 2,751 | 134,752 / 52,938 | 52.843 | 1,280 / 466 | 888 / 372 | 56.938 | 117.473 |

验收总秒涵盖 MCP 交互、一次 CLI 冷算、检查和 Python 回读。CLI 和管道按各自字节流计数。板级检查时间没有拆分，另行复查报告的开销没有并入日常调用。

[预览失效控制](../output/composition-solver/guards.json)沿用旧 SAR 板和原测试。预览被替换、缺目标修订、目标错误后重试均重新求解 4 个工况，匹配最新预览的提交复用 4 个。独立库副本把 ML23 最小线宽由 86 µm 调高到 87 µm 时，提交被 `E_HDI footprints changed` 拒绝。恢复后重新求解，未改原库。27 次调用合计请求 7,671 B / 2,996 Token，回复 85,471 B / 34,219 Token，管道耗时 7.243 秒。

## 复现

使用与[上一阶段](composition-process.md)相同的开发构建参数、锁定依赖和 Python 离线环境。首次试验与最终候选的生产代码差异为线程数上限，从 8 改成 4。三个构建使用 338 个库 JSON，组合摘要均为 `0cb2d35499398521c317a3ee86ab5daba3f727e7edfea805118aecca0c00aa92`。开发构建没有打包发布。

| 可执行程序 | SHA-256 |
|---|---|
| [基线 7ab6580](../output/composition-solver/previous/freeze.json) | `7cbb01f3cd74ad29ef6a27e562d0f547375684fb2417fcc4a77c8ec36e2d9ed7` |
| [首次试验，最多 8 线程](../output/composition-solver/trial/current/freeze.json) | `0025099f2537b887ef6fccbf38acaaa83b401db25ae0cab4a0ed2aaa045aae20` |
| [最终候选，最多 4 线程](../output/composition-solver/current/freeze.json) | `57bea6a4b87537909eb2508fb6ea8aeeeb575734d87ff0026629e0d5d3ffe388` |

[原有组合验证脚本](../experiments/composition.py)在 `--edit-impact --profile` 基础上增加 `--scaling`，用一个新目录依次测日常流程、预算和详细验收。下例以本地保留的基线程序作对照。异机需先用同一构建参数从 `7ab6580` 构建基线，再把 `--before` 指向该副本。没有基线时可去掉 `--before` 和 `--scaling`，单独重放两块板的编辑与独立复核。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:CARGO_PROFILE_RELEASE_LTO = 'false'
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS = '64'
$env:CARGO_PROFILE_RELEASE_INCREMENTAL = 'true'
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL = '2'
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
cargo build --locked --offline --release --target-dir target/composition --jobs 4
$exe = 'target/composition/release/aieda.exe'
python -B experiments/composition.py --edit-impact --profile --scaling --exe $exe --before build/edit-timing/pass.exe --out build/recheck-solver
python -B experiments/composition.py --audit-edit build/recheck-solver/bound/assigned
python -B experiments/composition.py --audit-edit build/recheck-solver/bound/dual
```

以下命令在相同的 Python 环境中检查存档、输入和回执，不启动求解器。

```powershell
@'
from composition import Path, check_scaling, checked_edits, read
root = Path("output/composition-solver")
assert checked_edits(root, Path("output/composition-process"), profile=True) == read(root / "summary.json")
check_scaling(root / "trial", read(root / "trial/scaling.json"))
'@ | python -B -
```

相对 `7ab6580`，通用 Rust 实现 +225/−16 行，测试及仅测试使用的辅助代码 +103/−6 行，既有 Python 验证脚本 +149/−7 行，板型专用求解代码增加 0 行。格式检查、全目标 Clippy、组合脚本 Ruff 和旧客户端 Ruff F 类检查通过。Rust 回归 720 项通过，0 失败，按原设置忽略 `legacy_gate_ablation` 1 项。回归覆盖混合负载、网格变化、极性错误、非法热源、不收敛以及非均分的工况分组。四路 9 项和双路 10 项简报篡改检查均检出异常。

## 验收范围

本轮是两块开发板的通用性能实验，未新增公开板型或变更分级。[冻结十题](validation-071.md)保持 L1、L2 各 9/10，L3 为 6/10，定向通过待复验 0，完整修改回滚证据仍仅有两块公开板。L4 和原合同均为 0/10。USB、BGA、综合板的制造缺证，DDR 未连通、历史失败及 UNKNOWN 均保留。未启封盲题，未做实物或认证试验。

同程序冷算和独立制造回读不能确认热模型精度。保留[热源分配反例](composition-diagnostics.md)，仍缺独立热求解、封装接触参数和实测数据。CAN 差分阻抗、回流连续性与偏斜也未验证。

# 局部移动提交的电热复算与复用

在 [局部编辑差异实验](composition-impact.md) 的 `2183bf4` 基础上，沿用原有 `hardware_project` 声明、`review_move` 和制造复核流程。复用发生在同一会话的一次预览与随后的匹配提交之间。设计、BOM、可编辑原理图、PCB 与 CAM 不增加缓存字段。

## 串行实测

在同一台 Windows 主机先运行旧程序，再运行新程序。每份程序依次完成四路加 CAN 和双路两组操作。每组运行一次，使用相同的 MCP 客户端、输入、网络选择、位移、局部预算、目标修订和调用顺序。8 次调用涵盖打开项目、按网选件、预览、检查当前修订、提交、撤销、检查恢复及关闭。未同时运行本轮其他求解、构建或测试。下表为 MCP 管道耗时，单位为秒。

| 组合与程序 | 打开 | 预览 | 提交 | 8 次合计 | 整轮降幅 |
|---|---:|---:|---:|---:|---:|
| [四路 ADC 加 CAN，旧](../output/composition-timing/previous/assigned/daily.json) | 87.088 | 60.169 | 60.571 | 207.832 | |
| [四路 ADC 加 CAN，新](../output/composition-timing/current/assigned/daily.json) | 86.673 | 60.322 | 0.392 | 147.391 | 29.08% |
| [双路 ADC，旧](../output/composition-timing/previous/dual/daily.json) | 34.084 | 21.079 | 20.831 | 75.998 | |
| [双路 ADC，新](../output/composition-timing/current/dual/daily.json) | 34.511 | 20.846 | 0.364 | 55.723 | 26.68% |

四路板从 CTX 选择 line_R，双路板从 VIN 选择 C1，两者各向右移动 100 µm。提交响应中分别显示 8 和 4 个工况复用。两次预览均从头求解。打开和预览仍占绝大部分时间。单组耗时受主机负载影响，不能外推为所有板型的速度。上次实验测量期间有其他求解同时运行，未用它的耗时作分母。

| 组合 | 两版请求 B / Token | 旧版回复 B / Token | 新版回复 B / Token |
|---|---:|---:|---:|
| 四路加 CAN | 3,391 / 1,244 | 10,486 / 3,833 | 10,564 / 3,857 |
| 双路 | 2,868 / 1,051 | 10,952 / 4,073 | 11,032 / 4,097 |

以上统计含 JSON-RPC 封装和换行。Token 由 `o200k_base` 统计，未测模型账单。日常回复在预览与提交时提供工况计数，两组各多了 24 个回复 Token。计时明细只在指定 `profile` 时返回。

## 复用条件

现有 `review_move` 接口不需要增加操作。先发带 `preview:true` 的相对移动请求，再提交预览返回的 `next`。这个动作包含父修订、位移、预算和 `expected` 目标修订。执行完之后用提交的 `next` 可以撤销。用法和[上轮的位移示例](composition-impact.md)相同。

[会话分支](../src/hdi/bundle/branch.rs)只暂存最近一次成功预览的电热求解结果。每个分支最多保留一批，沿用每批 1 到 8 个工况的限制。没有将求解结果写入历史、请求或撤销状态。进入下一次实际移动计算时取走该批结果。新的预览会替换旧预览，撤销或关闭会话会清空它。查询不会消耗预览。无目标修订的直接提交仍然求解。

[制造复核](../src/hdi/fabrication/edit.rs)在下列条件同时满足时才会复用整批结果。

1. 父修订、完整移动步骤及目标修订与预览一致。重新检查器件库和电气来源，再执行局部布线、夹具和探点检查。
2. 将本次实际制造复核请求、探点检查后的板键与全部走线一起求 SHA-256。板键由板源、已解析工艺和引脚几何生成。复核请求包含夹具、工况顺序、负载和限值。无需用舍入后的温升或网长推测输入相同。
3. 摘要与预览匹配，工况数一致，每条结果均属于当前板、已收敛且通过原求解判据。任何一条不符合就重新求解整批。非法输入、失效父修订和未通过的工程检查依旧拒绝。

复用只覆盖 `physics::rail::case_auditor` 计算的多工况结果。稳压与组合供电判据、旁路和时钟约束、CAM、可编辑原理图、BOM、回执和目标修订检查仍按新候选执行。其他单工况路径、不同编辑、普通制造复核及另一进程不共享这批结果。CLI `review_replay` 从原始声明和有序移动重新计算，检查复用计数为零。

日常移动的 `rail_cases.solved` 和 `rail_cases.reused` 表示这批工况的求解和复用次数。需要分析某一次移动时，在该次请求顶层加 `"profile":true`。提交也要计时，可给预览返回的 `next` 顶层加同一选项。计时不会进入设计、回执或制造文件。

## 独立冷算与分段计时

每块板都经过预览、匹配提交、另起进程冷算和撤销。接着在已恢复的父修订上原样重发相同的提交请求，此时已没有预览可用。最后再次撤销。下表取自[四路加 CAN 会话](../output/composition-timing/bound/assigned/edit/summary.json)和[双路会话](../output/composition-timing/bound/dual/edit/summary.json)。两组详细验收并行运行，部分时间与 Rust 回归重叠。表中单位为毫秒，用于定位计算开销，日常速度对照单独串行测量。

| 组合 | 操作 | 板源 | 局部 | 复核准备 | 探点与几何 | 电热与判据 | CAM | 打包 | 请求总计 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 四路加 CAN | 预览 | 137.74 | 7.37 | 171.89 | 17.29 | 70,394.91 | 4.53 | 209.84 | 70,948.09 |
| 四路加 CAN | 匹配提交 | 145.59 | 7.25 | 146.09 | 9.56 | 3.62 | 5.52 | 153.61 | 473.02 |
| 四路加 CAN | 撤销后重提 | 111.50 | 6.43 | 172.06 | 12.64 | 60,736.27 | 4.62 | 138.45 | 61,183.02 |
| 双路 | 预览 | 135.13 | 4.50 | 128.93 | 9.41 | 24,175.45 | 3.04 | 146.92 | 24,604.76 |
| 双路 | 匹配提交 | 129.28 | 4.59 | 126.53 | 8.30 | 2.10 | 2.61 | 151.22 | 425.58 |
| 双路 | 撤销后重提 | 115.82 | 4.96 | 126.78 | 9.36 | 23,830.34 | 4.82 | 176.83 | 24,269.67 |

分段时间见 `phases_us`。板源一栏包括当前修订和电气约束检查。复核准备包括新候选与制造复核请求的构建，探点一栏包括夹具、引脚和板级校验。打包包括再次生成制造文件、核对清单、原理图与差异计算。请求总计为内核的 `elapsed_us`，还包含解析和状态切换。每个工况的 `rail_us` 已包含在电热一栏内，低于 1 µs 可能记为 0。

撤销后重提时，电热求解占请求时间的 99.26% 和 98.16%。四路板的冷算从头求解 8 个工况，双路板求解 4 个，复用数均为零。两次提交和冷算的回执摘要一致，两次撤销均恢复父包。与历史同修订子包逐文件比对，[四路加 CAN](../output/composition-process/assigned/edit/cold/receipt.json) 26 个文件、[双路](../output/composition-process/dual/edit/cold/receipt.json) 25 个文件的内容完全相同，均含回执。

[现有验收流程](../experiments/branch_048.py)保留独立几何和制造回读，M09、M10、M11 均通过。每板均拒绝 24 个制造反例，另检出四路 9 个和双路 10 个被篡改的简报。已重新生成[四路独立报告](../output/composition-impact/bound/assigned/edited-independent.json)和[双路独立报告](../output/composition-impact/bound/dual/edited-independent.json)。本次生成的字节与历史报告完全相同，按[汇总](../output/composition-timing/summary.json)中的 `peer_sha256` 复用存档。交互会话本身的独立复核状态始终为 UNKNOWN。

| 详细验收 | MCP 次数 | 请求 B / Token | 回复 B / Token | 管道秒 | 冷算秒 | 验收总秒 |
|---|---:|---:|---:|---:|---:|---:|
| 四路加 CAN | 23 | 8,531 / 3,138 | 148,873 / 61,105 | 231.862 | 184.585 | 420.765 |
| 双路 | 23 | 7,481 / 2,751 | 133,307 / 52,499 | 87.371 | 65.076 | 156.951 |

详细验收比上轮按摘要核对多两次调用，分别用于撤销后重提和再次撤销。总耗时含一次 CLI 冷算、板级检查和 Python 复验。冷算字节与 Token 见汇总中的 `cli`，板级检查未单独计量。

## 失效反例

[旧 SAR 板的单独控制实验](../output/composition-timing/guards.json)复用[原有步骤](../output/composition-impact/compat/sar/summary.json)。保持位移不变，仅把预算加一生成另一预览，物理设计摘要一致，候选修订不同。随后提交较早的请求时重算 4 个工况。省略 `expected` 和错误目标被拒后重试也分别重算 4 个工况。唯有匹配最新预览的提交复用 4 个工况。外部传入求解结果、假批次或错误类型的计时参数均被拒绝。

另通过 `AIEDA_LIBRARY` 指向独立副本，在预览与提交之间将 ML23 最小线宽从 86 改为 87 µm，同时更新副本的摘要。提交返回 `E_HDI footprints changed`，没有改写父修订。恢复原库后重新求解 4 个工况，回执与原板相同。原始器件库未改动。失效与库变更检查共 27 次 MCP 调用，请求 7,671 B / 2,996 Token，回复 85,474 B / 34,221 Token，管道耗时 8.006 秒，含一次完整设计读取。

## 复验与边界

使用[前轮开发构建和 Python 环境](composition-process.md)。[组合脚本](../experiments/composition.py)的 `--edit-impact --profile` 先串行执行日常编辑，再单独检查预览失效条件，最后并行复验不同组合。每次指定一个新目录。`--before` 需要支持带目标修订的旧程序，可省略旧版对照。冻结后两边的 338 份库 JSON 组合摘要均为 `0cb2d35499398521c317a3ee86ab5daba3f727e7edfea805118aecca0c00aa92`。

| 程序 | SHA-256 |
|---|---|
| [旧版](../output/composition-timing/previous/freeze.json) | `ad2669710e911302ea8631665615e81972dcc16eea566205d27ab622fcddf22f` |
| [本轮](../output/composition-timing/current/freeze.json) | `7cbb01f3cd74ad29ef6a27e562d0f547375684fb2417fcc4a77c8ec36e2d9ed7` |

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$exe = 'target/composition/release/aieda.exe'
python -B experiments/composition.py --edit-impact --profile --exe $exe --before build/edit-impact/impact.exe --out build/recheck-timing
python -B experiments/composition.py --audit-edit build/recheck-timing/bound/assigned
python -B experiments/composition.py --audit-edit build/recheck-timing/bound/dual
```

以下命令仅复核仓库中的统计、回执、差异和篡改反例，不重新求解。

```powershell
@'
from composition import Path, checked_edits, read
root = Path("output/composition-timing")
assert checked_edits(root, Path("output/composition-process"), profile=True) == read(root / "summary.json")
'@ | python -B -
```

相对 `2183bf4`，通用 Rust 实现 +173/−14 行，Rust 测试 +106 行，既有 Python 复验脚本 +270/−19 行。板型专用求解代码没有增加。Rust 测试 718 项通过、0 失败，依原设置忽略 `legacy_gate_ablation` 1 项。格式、Clippy 全目标、组合脚本 Ruff 和历史客户端的 Ruff F 类检查通过。

本轮保留电热模型的[热源分配反例](composition-diagnostics.md)。分段计时和同程序冷算不能证明模型准确，仍缺独立热求解、封装热接触与实物验证。未放宽任何制造判据或历史预算，未单独测量峰值内存。这两块开发板不计入[冻结十题](validation-071.md)。正式 L3 为 6/10，只有两块公开板有完整修改回滚证据，L4 为 0/10。USB、BGA、综合板的制造缺证，DDR 未连通、历史失败与 UNKNOWN 均保留。盲题未启封，未做实物或认证验收，未更新主分支或标签。

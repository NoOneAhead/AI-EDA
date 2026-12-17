# 用局部差异审查 PCB 移动

本轮在 `f27cade` 上扩展现有 [review 分支](../src/hdi/bundle/branch.rs)，沿用 `hardware_project` 声明、局部布线、全板制造复核、原理图和 CAM 输出。AI 可以按网络挑选器件，预览实际铜图和约束变化，确认目标修订后提交，再撤销。器件库、模块、布线策略和板型分支均未修改。便携版 0.71.0 不含此开发功能。

## 一次实际操作

使用 MCP 的 `inspect` 工具，`topic` 为 `hdi`。以下查询在同一进程内执行，完整返回值见[四路采集加 CAN 的实测记录](../output/composition-impact/current/assigned/daily.json)。

1. 把[已有声明](../output/composition-process/assigned/input.json)放进 `{"op":"review_open","package":…}`。程序重新求解并生成父包，返回 `revision`、`design_sha256`、`receipt_sha256` 和 CAM 清单摘要。修订号由设计内容确定，回执摘要覆盖原始序列化字节。
2. 从 CAN 模块的 TXD 绑定得到 CTX。发出 `{"op":"review_read","revision":"<父修订>","net":"CTX"}`。每页最多 24 件，按板源顺序列出位号、料号、位置、本网引脚、绑定项数和固定规则。继续读取时带上同一修订、网络和 `offset`，值取自 `selection.next_offset`。固定规则只是初筛，孔位、保护网及其他限制仍由移动校验处理。
3. 选中查询结果中有两个绑定项的器件。下例中的位号来自这次查询，移动量是请求中的相对位移。内核重新计算引脚位置、局部走线、整板约束与制造输出。

```json
{
  "op": "review_move",
  "preview": true,
  "step": {
    "from": "dddeb45bef76baf3b48c601d548bb86c8e5a4888faff7d7f901aebe949896a99",
    "shifts": [{"id": "line_R", "delta_um": [100, 0]}],
    "budget": 3000
  }
}
```

4. 预览的 `head` 仍是父修订，`revision` 指向候选。读取 `impact` 中的器件、网络、规则、旁路和时钟链路、工况及文件差异。需要提交时执行返回的 `next`。它携带原步骤和 `expected`。内核重新计算，目标修订不匹配时拒绝写入。可再比较预览和提交的回执摘要。旧客户端仍可省略 `expected` 直接提交，此时会返回差异。
5. 带预期修订提交后，回复省略重复的差异。需要回看时用 `{"op":"review_read","revision":"<子修订>","changes_from":"<父修订>"}`。当前修订只保留与直接父修订的差异。按文件读取仍用 `file`，如 `review.json` 或 `cam/L1.gbr`。文件、网络和差异选择器互斥。
6. 执行提交回复的 `next` 可撤销一步。对比恢复后的设计和回执摘要，再以父修订调用 `review_close`。预览、拒绝和只读查询不改变当前修订。会话关闭后用原声明和有序步骤走 `review_replay` 冷算。

## 对照结果

[同一冻结程序](../output/composition-impact/summary.json)分别运行两种组合。以实际板源顺序选择器件，未给出绝对摆放坐标或走线。两次位移均为向右 100 µm，局部预算均为 3,000。网长按每段欧氏长度四舍五入到 µm 后求和。旁路上界另用顶层连通路径和逐段向上取整复算。

| 观察项 | [四路 ADC 加 CAN](../output/composition-impact/current/assigned/daily.json) | [双路 ADC](../output/composition-impact/current/dual/daily.json) |
|---|---|---|
| 选择器件 | CTX 上的 line_R | VIN 上的 C1 |
| 铜图变化 | CTX +141 µm，VCC +41 µm | GND +41 µm，VIN +100 µm |
| 保留网和旧线段 | 39/41，610/613 | 27/29，330/332 |
| 默认线宽，间距 | CTX 150 µm，VCC 250 µm，间距均 150 µm | 两网 250 µm，间距均 150 µm |
| 旁路和时钟约束 | 无链路数值变化 | C1.1 到 U1.1 中心距 1,532.36 → 1,545.36 µm，限 3,000 µm。路径上界 1,588 → 1,688 µm，限 4,000 µm |
| 已声明工况最大温升 | 8 组，25.53287 → 25.53264 K | 4 组，14.56172 → 14.56201 K |
| 最小热余量 | 4.46713 → 4.46736 K | 15.43828 → 15.43799 K |

- **可用产物**　两次编辑都没有开路，夹具、探点、规则、逻辑原理图和 BOM 保持一致。位置信息和修订绑定会使原理图文件及图页的字节变化。两组冷算子包分别与[四路加 CAN](../output/composition-process/assigned/edit/cold/receipt.json)和[双路](../output/composition-process/dual/edit/cold/receipt.json)历史包的回执逐字节一致，归档复用这些原始文件。撤销后回到相同父修订。
- **独立复核**　会话始终标明 `independent_review: UNKNOWN`。另行核对父子修订、实际器件和走线、冷算包、可编辑原理图、制造文件、铜图与几何。[四路加 CAN 记录](../output/composition-impact/bound/assigned/edited-independent.json)和[双路记录](../output/composition-impact/bound/dual/edited-independent.json)在各自子修订上均通过 M09、M10、M11。每次制造复验保留 24 个拒绝反例。
- **工程风险**　温升仅核对同一制造复核中全部工况的极值。缺测时返回空值。电热模型未做独立求解或实测，保留[热源分配反例](composition-diagnostics.md)。两板的 `schematic_held` 均为真，主控驱动、参考源、ADC 动态误差、启动与时序仍待验证。CAN 的外部终端、时序和 EMC 也待验证。
- **拒绝与回滚**　双路会话另做 15 次调用。14 次错误输入被拒绝，含不存在的网、越界页、混用选择器、过期修订、空目标、错误的有效长度目标、重放提交及重复撤销。一次合法回看和预览差异相同。另对四路与双路的简报各做 9 和 10 次篡改，独立脚本全部检出，字段见汇总中的 `rejected_summaries`。

## 成本分开计量

所有 MCP 数值含 JSON-RPC 封装与换行。Token 用 `o200k_base` 统计，不能据此推断模型账单。管道耗时从写请求到读完整行，另列冷算和验收总耗时。多进程复验有重叠，单次耗时受并行负载影响，不据此推断速度提升。沿用原预算声明，未单独采样编辑会话峰值内存。

### 日常编辑

四路对照使用同一声明、同一 MCP 客户端、同一相对位移、同一预算和相同父子修订。两边都打开、按网络选件、预览、核对当前修订、提交、撤销、再核对并关闭。旧版读取前后两份完整设计和两份回执取得差异。新版用一次网络查询和预览差异替代这四次读取。日常费用不含详细验收、独立解析或冷算。

| 会话 | 调用 | 请求 B / Token | 回复 B / Token | 管道秒 |
|---|---:|---:|---:|---:|
| [四路加 CAN，旧版](../output/composition-impact/previous/assigned/daily.json) | 11 | 4,019 / 1,457 | 645,184 / 269,754 | 390.336 |
| [四路加 CAN，新版](../output/composition-impact/current/assigned/daily.json) | 8 | 3,391 / 1,244 | 10,492 / 3,833 | 399.883 |
| [双路，新版](../output/composition-impact/current/dual/daily.json) | 8 | 2,873 / 1,051 | 10,963 / 4,075 | 149.408 |
| 双路会话内另计的异常及回看 | 15 | 4,187 / 1,677 | 6,877 / 1,993 | 41.999 |

四路加 CAN 的日常回复 Token 减少 **98.58%**，耗时增加 9.55 秒。新会话的打开、预览、提交分别用 160.38、145.80、93.70 秒，局部布线只占提交中的 11.8 毫秒。下一步可对 `fabrication_review` 内部各阶段分别计时，先定位全板复核的计算开销。当前没有复用预览的求解结果。

### 详细验收

保留原 25 次请求对照。两版同一声明下，调用序列、请求字节数和拒绝结果相同。新版增加修订摘要、动作与差异，按原方式调用会多用 1,658 个回复 Token。旧版四次完整设计读取占 459,627 个 Token。

[按摘要核对](../experiments/branch_048.py)要求本地有已归档父包和新进程重算的子包。先比对原始回执的 SHA-256，再检查清单内全部文件和设计摘要。预览、提交、差异回看都要匹配同一冷算子包，预览后的当前修订和撤销后的包都要匹配原父包。验证脚本仍从 MCP 实读制造清单、首层 Gerber 和第一页原理图，与冷算结果比对。缺文件或摘要不符时终止。常规文件读取另有完整对照。

| 详细流程 | MCP 次数 | 请求 B / Token | 回复 B / Token | 管道秒 | 冷算秒 | 验收总秒 |
|---|---:|---:|---:|---:|---:|---:|
| [四路加 CAN，旧版原流程](../output/composition-impact/previous/assigned/edit/summary.json) | 25 | 8,755 / 3,167 | 1,337,872 / 564,470 | 214.480 | 153.006 | 374.817 |
| [四路加 CAN，新版原流程](../output/composition-impact/current/assigned/edit/summary.json) | 25 | 8,755 / 3,167 | 1,342,828 / 566,128 | 401.435 | 168.240 | 576.814 |
| [四路加 CAN，新版按摘要核对](../output/composition-impact/bound/assigned/edit/summary.json) | 21 | 7,921 / 2,900 | 145,690 / 59,893 | 355.559 | 159.745 | 520.835 |
| [双路，新版按摘要核对](../output/composition-impact/bound/dual/edit/summary.json) | 21 | 6,875 / 2,513 | 130,204 / 51,328 | 175.959 | 89.287 | 270.236 |

相对旧版原流程，四路按摘要验收的回复 Token 减少 **89.39%**。其中 54,293 个 Token 来自保留的三次文件实读。表中总耗时包含一次 CLI 冷算、板级 `check` 与 Python 独立回读。各次冷算单独的请求及回复字节与 Token 见[汇总](../output/composition-impact/summary.json)中的 `cli`。`check` 的字节和 Token 未单独采样。

## 复验方法

基线程序 SHA-256 为 `027ef86fc66b12587ed5a461f426d7b14083e3520c1282a83d255f723a280422`，新程序为 `ad2669710e911302ea8631665615e81972dcc16eea566205d27ab622fcddf22f`。两边 338 份库 JSON 的组合摘要均为 `0cb2d35499398521c317a3ee86ab5daba3f727e7edfea805118aecca0c00aa92`。运行前后再次计算摘要。

在仓库根目录使用[原开发构建与 Python 环境](composition-process.md)。`--before` 指向保留的旧程序，没有时可省略旧版对照。每次用新目录。`--edit-impact` 复用[现有组合复验脚本](../experiments/composition.py)和[同一 MCP 客户端](../experiments/branch_048.py)。会话各自重新生成板子，归档中的成功声明和父包用于输入与比对。并行任务只写各自的结果。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = 'build/gerberparser;build/em19/independent;experiments'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$exe = 'target/composition/release/aieda.exe'
python -B experiments/composition.py --edit-impact --exe $exe --before build/diagnostics/view.exe --out build/recheck-impact
python -B experiments/composition.py --audit-edit build/recheck-impact/bound/assigned
python -B experiments/composition.py --audit-edit build/recheck-impact/bound/dual
python -B experiments/branch_048.py --quick --exe $exe --out build/recheck-impact/compat
```

只检查仓库内的简报、统计和篡改反例时，可在同一 Python 环境执行下面的命令。它核对[归档记录](../output/composition-impact/summary.json)和上一轮的原始文件。它不会重新求解或重新执行制造验收。每种组合只保存一份完全相同的独立复核报告。

```powershell
@'
from composition import Path, checked_edits, read
root = Path("output/composition-impact")
assert checked_edits(root, Path("output/composition-process")) == read(root / "summary.json")
'@ | python -B -
```

[旧 SAR 采集板回归](../output/composition-impact/compat/sar/summary.json)沿用默认 25 次 MCP 调用，修改两网，保留 11/13 网，冷算和撤销通过。该板未提供的热余量返回空值。Rust 全套测试 715 项通过，0 项失败，`legacy_gate_ablation` 依旧忽略 1 项。相对 `f27cade`，通用 Rust 接口和差异投影 +202/−8 行，Rust 测试 +87 行，Python 复验脚本 +503/−35 行。无板型专用求解代码增量。

本轮只计开发实验。[正式十题](validation-071.md)的 L3 仍为 6/10，只有两块公开板保留了完整修改回滚证据，L4 为 0/10。USB、BGA 和综合板的制造缺证，DDR 未连通、历史预算和 UNKNOWN 继续保留。盲题未启封。没有实物或认证结论，也未合并主分支、发版或更新标签。

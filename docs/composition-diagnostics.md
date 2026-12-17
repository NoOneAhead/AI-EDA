# 组合项目的失败诊断按需读取

沿用 `hardware_project` 和同一 MCP 会话的 `project_read`。程序只保存本次受阻候选的端口、焊盘和已算出的电热工况。AI 可以自己选择改绑哪个端口，或继续索取有疑问的网络。成功时的原理图、PCB、BOM、制造包和编辑链没有改格式。

这是 [工艺约束与 CAN 组合复验](composition-process.md) 的后续开发实验。基线为 `1d7c4d5`，不计入冻结十题。[正式验收](validation-071.md)仍为 L3 6/10，公开板中两块有完整修改回滚证据，L4 为 0/10。保留 USB、BGA、综合板的制造缺证和 DDR 未连通结论，未启封盲题，也未做实物或认证验收。

## 如何读取失败

1. 在 MCP 会话里提交[四路采集加 CAN 的原声明](../output/composition-diagnostics/input.json)。读取[失败简报](../output/composition-diagnostics/blocked.json)的 `open`、`risk` 和 `next`。简报仍为 `blocked`，`artifacts` 为空，独立复核状态为 UNKNOWN。没有输出目录或伪造的板级收据。
2. 直接执行 `next` 可读所有已登记的控制器端口。也可以从声明里取出主控的片选网络，在 `next.diagnostic.nets` 传入它们的名称。本轮的[实际读取请求](../output/composition-diagnostics/read.json)返回[四网的 12 个焊盘](../output/composition-diagnostics/details.json)。每个焊盘的值为 `[[x_um,y_um],layer]`。只看某一条非控制器网络也可指定其名称，此时 `roles` 可为空。
3. 对电热超限，按[热限简报](../output/composition-diagnostics/limited.json)的 `next` 读取[各工况的温升和热点](../output/composition-diagnostics/power.json)。`rise_k` 表示温升，热点第三项是温度。未接通时没有已求解的热工况，索取该视图会被拒绝。
4. CLI 不跨进程保存候选。需要网络信息时可在原请求顶层添加 `"diagnostic":{"view":"ports","nets":["CS1","CS2","CS3","CS4"]}`。也可以按需使用 `"diagnostic":{"view":"power"}`。这两个选项只在受阻时返回投影。未指定时，[默认回复](../output/composition-diagnostics/default/blocked.json)给出可合并回原请求的 `next.retry_patch`，再次执行会重算。完整历史仍可单独用 `detail:true` 取得，不能和 `diagnostic` 同时传入。

[诊断实现](../src/hdi/bundle/diagnostic.rs)复用板源编译器的实际焊盘。摘要绑定原始请求摘要、候选板、铜图、阻断项、端口、焊盘与热工况。诊断和[成功交付包](../src/hdi/bundle/readonly.rs)各有一条只读记录。新的受阻候选替换诊断，不覆盖已保存的成功包。成功保存新包时旧诊断失效。读取成功只表示取到了数据，`project_status` 仍为 `blocked`。每次最多选择 16 个不同的网络，序列化投影上限 32 KiB，摘要输入上限 256 KiB。支持范围为带 `brief.instances` 的结构化组合项目，有可校验的板源和端口时才提供诊断。当前未提供任意历史分支、走线或区域查询。

## 冻结程序与重试

同一台 Windows 主机、同一组 338 份库文件，库摘要 `0cb2d35499398521c317a3ee86ab5daba3f727e7edfea805118aecca0c00aa92`。

| 程序 | SHA-256 |
|---|---|
| [前一轮](../output/composition-diagnostics/previous/metrics.json) | `4242cd770bd399712166640ea0e35a42f7a4431c7a49de7153931ccb063d6686` |
| [本轮](../output/composition-diagnostics/freeze.json) | `027ef86fc66b12587ed5a461f426d7b14083e3520c1282a83d255f723a280422` |

旧程序的失败分支只给出 `detail:true` 重试提示。原有会话只存成功项目，索取失败细节需要再次计算。[详细记录](../output/composition-diagnostics/previous/details.json)里选中的 SPI2 候选有 40/41 网连通，SDATA 开路。

新程序的重试决策只用原声明和指定焊盘，不读取旧排名或成功板的坐标。复验脚本分别从两条路径对片选分配打分，按三端最小生成树的总长排序。重试后才用独立器件库还原失败布局，核对每个焊盘、角色和[全部 24 个排列](../output/composition-diagnostics/selection.json)。两轮的[重试声明](../output/composition-diagnostics/assigned/input.json)逐项相同，仅交换主控 CS1 与 CS3 的绑定。尺寸、层数、额定负载、目标速率和工艺约束均不变。

### MCP 调用实测

下表为同一 MCP 管道的请求和响应，均含 JSON-RPC 封装。B 和 Token 分别表示字节数和 `o200k_base` 计数，不代表模型实际计费。两轮使用相同首个请求和最后的重试声明，第二次调用执行各自的诊断路径。测量期间有并行工作，耗时只反映本次运行。

| 调用 | 请求 B / Token | 回复 B / Token | 秒 |
|---|---:|---:|---:|
| 旧 · 首次失败 | 1,654 / 586 | 600 / 157 | 59.384 |
| 旧 · 重新求解并索取详情 | 1,668 / 590 | 920,991 / 335,442 | 65.058 |
| 旧 · 改绑重试 | 1,654 / 586 | 1,873 / 628 | 118.422 |
| **旧 · 合计 3 次** | **4,976 / 1,762** | **923,464 / 336,227** | **242.864** |
| 新 · 首次失败 | 1,654 / 586 | 717 / 206 | 58.841 |
| 新 · 读取四条片选网 | 283 / 102 | 1,316 / 498 | 0.00160 |
| 新 · 改绑重试 | 1,654 / 586 | 1,873 / 628 | 130.749 |
| **新 · 合计 3 次** | **3,591 / 1,274** | **3,906 / 1,332** | **189.592** |

[本轮管道记录](../output/composition-diagnostics/metrics.json)中，默认失败回复多 49 Token，完整重试流程少 334,895 个回复 Token，降幅 99.60%。最主要的变化是省去一次重复设计和整份历史传输。最后一次布局布线仍消耗约 131 秒。

### CLI 和拒绝对照

- [默认 CLI 对照](../output/composition-diagnostics/default/metrics.json)首次调用输入 1,542 B / 553 Token，输出 437 B / 112 Token，用时 55.95 秒。原样执行下一步，输入 1,572 B / 560 Token，输出 1,988 B / 819 Token，用时 50.53 秒，[取回全部八个端口](../output/composition-diagnostics/default/all.json)。
- [预选四网](../output/composition-diagnostics/inline.json)只需一次 CLI 调用，输入 1,605 B / 575 Token，输出 1,272 B / 495 Token，用时 58.65 秒。回传的投影与 MCP 逐字段相等。
- 另做 13 次 MCP 控制调用，含 8 次预期拒绝。旧摘要、错误修订、混用收据和诊断、未知或重复网络、未支持的视图都被拒绝。将双路 CAN 允许温升收紧至 20 K 后，两项超限，程序拒绝出包。读到的四个工况与[完整诊断](../output/composition-process/limit20/detail.json)逐项一致，上次成功包的收据仍可读。
- 另用[无 CAN 的双路排针板](../output/composition-diagnostics/header12/input.json)把两个片选网改名为 `BANK_A`、`BANK_B`，把温升上限设为 12 K。[按需读取](../output/composition-diagnostics/header12/reads.json)分别取回热工况、两个改名网络、单独的模拟输入 IN1 和默认全部端口，回复依次为 443、347、230 和 533 Token。实际焊盘和两项超限都与[详细复验](../output/composition-diagnostics/header12/detail.json)一致。

## 板级复核和回滚

- [本轮结果](../output/composition-diagnostics/summary.json)的父修订为 `dddeb45bef76`，四路加 CAN 的 64 个器件、229 个端子、41 条网络全部按原设计实现。MCP 与 CLI 的收据摘要一致。独立回读的连通、几何、CAM、M09、M10、M11 均通过。图纸仍为 `sheet_held`，不能据此放行。
- [本轮 CLI 简报](../output/composition-diagnostics/assigned/answer.json)使用本机生成路径。首算一次，输入 1,542 B / 553 Token，输出 1,268 B / 411 Token，用时 131.48 秒。详细冷算一次，输入 1,556 B / 557 Token，输出 26,159 B / 9,759 Token，用时 107.51 秒。25 个文件与收据逐字节一致，独立回读另用 4.98 秒。保留单请求 1,800 秒、8,192 MiB、8 逻辑处理器、零人工改板的原预算。脚本核对 CLI 耗时与采样内存，未强制绑核。
- [定向编辑](../output/composition-diagnostics/assigned/transaction.json)移动 TXD 上拉电阻 100 µm，子修订为 `c4578dfbc01c`。只有 CTX、VCC 改动，保留 39/41 网、610/613 条旧线段，未移动过孔。单独进程重放后，MCP 撤销恢复了父设计和收据。子修订的 M09、M10、M11 均通过。
- [编辑验收](../output/composition-diagnostics/assigned/edit/summary.json)含 25 次 MCP 调用，输入 8,755 B / 3,167 Token，输出 1,337,880 B / 564,470 Token，用时 249.05 秒。局部几何操作 6.43 毫秒。另有一次 CLI 冷重放，输入 1,799 B / 668 Token，输出 653 B / 276 Token，用时 151.82 秒。这里含完整设计、预览和撤销读回。下一步可把编辑影响范围与验收全量读取分开。

已逐文件比对两轮父子修订，全部交付物、收据及独立回读内容均与既有归档一致，直接复用[父包](../output/composition-process/assigned/package/receipt.json)、[父包复核](../output/composition-process/assigned/independent.json)、[子包](../output/composition-process/assigned/edit/cold/receipt.json)和[子包复核](../output/composition-process/assigned/edited-independent.json)。

## 热源分配反例

上一轮均分热量和集中到供电脚两个假设得到相反结论。本次用原有 `rail_audit` 做区间复算，分别选双路和四路 CAN 板在均分模型下温升最高的那一个工况，两者均为 45 °C 环境下的第 2 通道。只改变收发器和 TXD 上拉各自的热源分配，每只器件的总功耗、负载电流、板源和铜图保持不变。

设权重为 w，保留原各引脚热量的 1−w，再把该器件总热量的 w 加到其电源脚。w 为 0 时维持均分，为 1 时全部集中。收发器有六个已连接引脚，其电源脚最终占比为 (1−w)/6+w。表中的 w 不是通信占空比，也不是测得的封装热分配参数。

| 设计 | w = 0 | w = 0.53125 | w = 0.546875 | w = 1 |
|---|---:|---:|---:|---:|
| [双路 CAN](../output/composition-diagnostics/can-heat.json) | 25.331 K | 29.945 K | 30.381 K | 43.045 K |
| [四路 CAN](../output/composition-diagnostics/assigned-heat.json) | 25.533 K | 29.915 K | 30.353 K | 43.034 K |

每块板各求解两个端点和六个二分点。[双路重算](../output/composition-diagnostics/repeat/can-heat.json)和[四路重算](../output/composition-diagnostics/repeat/assigned-heat.json)中，除耗时外每一行都与前次一致。两块板都在表中相邻的两个中间权重间跨过 30 K。这只能定位一处模型判定变化。初算 16 次共 134.16 秒，另起进程重复 16 次共 123.86 秒，逐次字节和 Token 见原始记录。没有使用独立热求解器，未证明网格收敛，也未取得封装热接触、结温或实板证据。工程风险继续保留。

## 复现

在仓库根目录使用[上轮开发构建和 Python 环境](composition-process.md)编译。旧程序只用于成本对照，缺少时可去掉 `--before`。每次使用新目录。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$env:PYTHONUTF8 = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$exe = 'target/composition/release/aieda.exe'
python -B experiments/composition.py --diagnostics --exe $exe --before build/composition2/process3.exe --out build/recheck-diagnostics
python -B experiments/composition.py --audit build/recheck-diagnostics/assigned/package
python -B experiments/composition.py --audit-edit build/recheck-diagnostics/assigned
```

`--diagnostics` 是[同一复验脚本](../experiments/composition.py)的定向模式，执行 MCP 对照、单次 CLI 预选、实际重试、热限和错误请求、独立回读、冷算及 TXD 编辑回滚。普通 `--with-can` 遇到开路时会先尝试新的投影，旧程序的完整历史格式仍可复现。排针板和热分配试验是附加试验。以下命令可逐步复算。

```powershell
& $exe hdi output/composition-diagnostics/header12/input.json
$env:PYTHONPATH = 'experiments'
@'
from pathlib import Path
from composition import hardware_037, save, thermal_bracket
exe = Path("target/composition/release/aieda.exe").resolve()
for name in ("can", "assigned"):
    folder = Path("output/composition-process") / name / "package"
    report = thermal_bracket(exe, folder, hardware_037.tokenizer())
    save(Path("build/recheck-diagnostics") / f"{name}-heat.json", report)
'@ | python -B -
```

独立判据、版图算法、器件与工艺库均未改动。相对 `1d7c4d5`，通用 Rust 接口和诊断 +246/−4 行，Rust 测试 +124 行，既有 Python 复验脚本 +297/−27 行。未增加板型专用求解代码。全套 Rust 测试 712 项通过、0 项失败，`legacy_gate_ablation` 依原设置忽略 1 项。格式、Clippy 全目标和 Ruff 检查通过。未更新主分支、版本号、标签或便携包。

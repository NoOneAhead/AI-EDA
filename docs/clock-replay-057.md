# 公开四层 MCU 时钟联合复核

本入口复核给定的当前公开第 2 题工程包，同时保留 v0.50.0 至 v0.56.0 的历史清单，一次运行复核 [M07 判据沿革](clock-semantics-057.md)、[接口拓扑](clock-topology-057.md)和 [M06 振荡器与晶体替换空间](xtal-boundary-057.md)。它不触发设计生成，不借用不同版本的通过项，不修改合同、注册表或成绩。返回成功只说明归档证据、数值计算与异常检测一致。当前正式包的工程、M06、M07 均为 **UNKNOWN**。

## 绑定当前工程包

当前包通过 `--package` 显式给定。推荐同时传入同一轮独立冷启动回执记录的 SHA-256。验证时传回相同参数。省略摘要仍检查包内一致性，但不能独立证明包的来源。命令示例选用正式公开包，后续只需替换路径和对应冷启动摘要。

```powershell
$pkg = "output/v0.56.0/project56/cold/initial/package"
$receipt = "eadc427243572b709357873d0afee3127aaa7b24e1399ba2212e51424b4aab39"
python -B experiments/clock_replay_057.py --package $pkg --expect-receipt $receipt --out current-clock.json
python -B experiments/clock_replay_057.py --package $pkg --expect-receipt $receipt --verify current-clock.json
```

对应 Python 为 `run(package, expected_receipt)`。只支持本轮已复核的 F072 及未证实装配工况。实现校验执行策略、原始题面和工况、完整包清单、入口与工况摘要、最终原理图和布局、原生信号结果、候选与实装的一致性及证据等级。未知模型或新证据需另审，不能回退到历史包取值。输出不可写入输入包或受保护历史版本。

ClockArchive/2 的 result.basis.archive 保存 v0.56 正式门槛和分数，result.basis.subject 来自给定包，result.history.published 保留七版旧记录，result.history.current、result.crystal 和 result.topology 仅计算当前输入。在 explicit_package 模式下，summary.project 为空，M06、M07 只反映本轮实装证据状态，硬失败和缺口见 topology.failures、violations 和 remaining。当前包不继承旧题分数。正式 v0.55 与 v0.56 有相同板号，实测软件重放分别绑定至 4c6de24f 和 85b73d59 两个不同修订，前者 matches_archive 为 false。

## 仅复核正式归档

在仓库根目录运行下列命令。生成模式只创建一个新文件，验证模式只读且重新计算所有结果。输出的父目录须已存在。无需环境变量、供应商 PDF、网络、历史可执行程序、临时工程或重新编译。

```powershell
python -B experiments/clock_replay_057.py --out clock-057.json
python -B experiments/clock_replay_057.py --verify clock-057.json
```

进程成功时标准输出为一行 JSON，包括 archive_reproduced、M06、M07、剩余条件、两类频率余量及复核摘要。失败返回非零。Python 接口为 `clock_replay_057.run()` 和 `verify(received, expected)`。调用端必须自己重新生成 expected。两次传入同一份外部文件不能证明真实性。

## 输入与依赖

- 冻结 `examples/acceptance/public.json` 和 `docs/acceptance-v1.md`，0.50 跟踪行另绑定 `docs/first-board-050.md`。历史范围为 `output/v0.50.0` 至 `output/v0.56.0` 七份公开归档。各版 validation.json 由内容摘要固定，核对 briefs/matrix.json 中的公开行。恢复包和自主原题分别处理，详见判据沿革。
- 归档基准由 `output/v0.56.0/validation.json` 经 current_public、project56/contract、cold 两次回执和 receipt 绑定到 `output/v0.56.0/project56/cold/initial/package`。核对 request、source、设计铜、网表、BOM、装配、制造清单和其他回执文件的摘要。使用已有审查数据，不代替完整 ERC、DRC 或 CAM 独立重跑。当前包另行核对，不会覆盖归档基准。
- 新增六份实验文件。clock_replay_057.py 负责组合、复核与重放，clock_semantics_057.py 负责历版绑定，clock_topology_057.py 独立计算主动电路和边沿条件，xtal_envelope_057.py 计算晶体模型，xtal_slot_057.py 搜索并复核位移，xtal_cards_057.json 保存五份原厂资料的来源和已复核数值。卡的规范化 SHA-256 为 `3332069d3a13fe3a3a0b75b2bd181ba108de545330061fcea6b5b1064a8bc0bf`。晶体资料、拓扑表和其他来源的文件摘要均留在结果中。默认 public_bytes_checked 为 false，表示本次离线运行没有重读原文。只有可选的原厂 PDF 再提取才用 PyMuPDF。
- 复用既有 clock_service_056、clock_feedback_053、clock_fitted_055 与 stack_parts_051，以及其加载的 cam_022、copper_graph_042、delivery_042、ether_parts_040、finish_051、harness_parts_044、library_022、mcu_evidence_048、probe_revision_043、rmii_parts_049。完整模块摘要在 result.basis.method_inputs。继续使用原有 library 的阻值、引脚、控制器、晶体与时序卡以及 src 下的时钟判据。没有新增运行库。测试环境为 Python 3.13.3、Shapely 2.1.2 和 NumPy 2.4.4，后两者来自原有复核链的间接依赖。
- 输入内容和验证程序应来自可信项目版本。回执的 result_sha256 是规范化 JSON 摘要，非数字签名。摘要涵盖程序和有关规则文件，程序或证据卡改版需重新输出，保留历史文件。没有假设跨平台浮点字符串或源码换行均完全一致。

## 结果与拒绝条件

`result.basis.archive` 保存正式 M06/M07 行、原始阻断编号和设计身份。三份结果的 identity 必须分别命中相同的 board、revision、request、source、routes、receipt 摘要。相同的 board 不足以跨修订共用审查证据。历史中的 0.55 与 0.56 给出了直接反例。

`result.history` 保留三个频率量的定义与符号。`result.topology` 核对目标、原件、计数、温区、电气负载及协议适用范围。`result.crystal` 保留六种交叉组合和自动重排的相对位移。仅实装组合有真实板上输入，所列替代仅为模型条件。默认确认物理测量缺失，不对可生产性、启动合格或 400 kHz 服务能力作新增承诺。

正式包修订前缀 85b73d59，归档工程和两项门槛均为 UNKNOWN。额定分频正偏余量 −22 Hz，稳态释放假设下的防超速余量 +6804.034 Hz，有限边沿触达余量 −23331.158 Hz，最快计数仅容纳 0.137492 ns 额外时间。缺证据仍包含实装负载与频率、起振和耗散、物理服务、绝对时钟误差、对端吸流与漏电、实装下降沿与滤波、协议时序八项。

七版逐项复核通过，16 项历史、10 项主动拓扑、18 项晶体及几何控制均按预期拒绝。另有 25 项联合反例，检查同板不同修订混用、错误工作点、错误来源、物料替换、安装状态、频率冒充、删去不利结果或重排见证。验证模式重新构造结果并逐字段比较，包括拒绝记录。测试时即使删去位移见证并重算 result_sha256，核对仍失败。两次独立进程生成的回执在同一环境逐字节一致。额外限制不允许读取任何 PDF 和其他构建临时目录，也不允许启动外部进程或联网，复算仍一致。

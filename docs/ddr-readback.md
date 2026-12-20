# 从总线连通到可回读的控制器工程

[完整分级记录](../output/development/contacts/original/contract.json)属于开发复验。冻结同一个 Windows 程序，SHA-256 为 `770b9a74acc464362e89893608b7dbc52c4a21b22689e65f76139f93799c3534`。使用公开第 11 题和两份单独收紧回流过孔距离的变体，保持原题的预算、零手改和 8 核上限。三次试验使用同一拓扑，不能算作三种板。跨板型见[器件和模块组合](catalog-projects.md)。

|同一程序|修订前缀|两次详细冷算，秒|简报秒|测试接入检查 / 120,000|
|---|---|---|---|---|
|[原题](../output/development/contacts/original/cold/cold.json)|8afb3d69c9d8|10.246、10.383|9.993|92,874|
|[时钟 1,789 µm](../output/development/contacts/single/trials.json)|c28f24a7e45c|11.76、11.46|10.81|92,874|
|[再收紧两个选通对到 1,132 µm](../output/development/contacts/triple/trials.json)|1e34d8181c41|11.66、12.37|12.05|92,914|

## 能交付什么

`hardware_project` 在自主布线与严格长度规则通过后沿用测试接入、原理图和制造输出接口，保留测试接入前的铜版与新增探针路径。自主选择使用现有库批准的 `DBV0005A-01` 封装修订。对探针加入后的板重新检查布线、差分参考、时差和阻抗。出包要求制造审查只剩上游阻断。返回 `ok=false`、`structure_only`，独立复核前状态为 UNKNOWN。CLI 简报给出制造回读命令，MCP 给出精确绑定收据的 `project_read`。单独重开设计仍拒绝放行。探针布线涉及的板级改动没有作为人工自由编辑能力计分。

- [可编辑原理图](../output/development/contacts/original/cold/initial/package/schematic.json)、13 页图、[网表和 PCB](../output/development/contacts/original/cold/initial/package/design.json)、[BOM](../output/development/contacts/original/cold/initial/package/cam/BOM.csv)、双面装配图和 [CAM](../output/development/contacts/original/cold/initial/package/cam/manifest.json) 已生成。173 个器件、825 脚、128 个显式未连脚，110 个网络。独立回读涵盖 489 个镀通孔，平面连通、90 项长度约束、几何、阻焊、钢网、装配、18 个测试接入和 95 个旁路元件的供电及回流路径。旁路路径核到首次进入平面，平面连续性由 CAM 检查补充。
- [原题开发复验](../output/development/contacts/original/origin.json) L1、L2 通过。M01、M10、M11、M13、M14 通过。M02、M07 因声明时钟条件存在明确冲突而失败，L3、L4 均失败。M03 至 M06、M08、M09、M12 仍为 UNKNOWN。没有验证该板的分支编辑和回滚。公版 v0.71 保持 L1、L2 各 9/10、L3 6/10、L4 0/10，原 DDR 未连通记录、盲题封存、实物和认证状态全部保留。
- [制造复核](../output/development/contacts/original/manufacturing.json) M09 仍有 `SAME_NET_VOID_REVIEW`、`ENCLOSED_SAME_NET_CAVITY`、`NO_REFERENCED_BUILDUP`。还需要复核同网空洞、取得有出处的叠层和加工窗口。同一组问题在两个变体中也存在。变体沿用带专用工艺约束的原题文字，默认公开题验收器拒绝计分。开发回读显式传入基准工程，校验只有已存在差分对的 `stitch` 改小、声明与实际板图一致、原工艺和执行收据未改。
- [电气复核](../output/development/contacts/original/electrical.json) 逐件登记应用额定缺口。在 800 MT/s、PLL 跟随 ±20 ppm 且不加抖动的声明下，快端达到 400.008 MHz，超过 MPU 的 400 MHz 上限，CL6/CWL5 的最小时钟周期也短约 0.050 ps。该条件下 U1 与 U2 不能通过，不能只用中心频率判合格。供电负载、启动、电源时序、热边界、眼图等缺证保留。调整速率属于另一份设计。
- [独立信号复算](../output/development/contacts/original/signal.json) 从最终线段、配对重叠、过孔和层别恢复有效路径。用独立稀疏直接解和 2、1、0.75 µm 三档网格复查 12 种单端、72 种差分截面。单端范围 47.81 至 83.27 Ω，差分范围 93.76 至 108.88 Ω。最细两档最大变化分别为 0.035、0.071 Ω 以内。原生筛查最坏时差 33.74 ps，独立解 34.08 ps，限值 25 ps。18 个数据和掩码信号中有 8 个阻抗超限、13 个时差超限，合计涉及 14 个。两个解使用同样的有限边界和三种相关角点。尚无叠层校准、串扰、封装、训练或实测依据。

## 探点、预算与历史失败

[历次诊断](../output/development/contacts/prior)保留直线 14/18、加一次折弯 14/18、按名称先后多折搜索 17/18，以及改名试探顺序的原始输出。改名试探仅用于定位根因。自动算法从既有表层铜多源搜索，先探测可达候选的最短距离，优先处理剩余延伸长度较少的网络。单条延伸上限 8 mm，探测、折弯与多折共用同一份候选预算。原题四个多折探点共检查 41,497 次，其中预估占 20,831 次。所有探针合计增加 40.070 mm 铜线，保留受保护信号和原线段。关闭 `allow_walk` 保留原来的搜索范围。

[首次完整接入](../output/development/contacts/prior/test1/fab-controls.json)仍因 UD 的 DBV5 与导入器件卡 DBV0005A 不一致而装配失败。[按批准封装修正](../output/development/contacts/prior/revised/fab-controls.json)后，附加压力下有 12 个探点余量为负。按每轴偏移 50 µm 和钻径增加 75 µm 在搜索中提前排除候选，保留 80 和 170 µm 两组搜索余量的对照。最终选择 170 µm，18 个接入点最小压力余量 35.42 µm，负余量为零。该压力只用于开发筛查。

- 一次 `power_access` 搜索中复用相同截面的场解。每个候选仍重新计算实际回流、路径、过孔和时差。最终冷算使用新的缓存。[旧新新旧](../output/development/contacts/ab/cost.json)四次输入各 316,279 B / 124,061 Token，输出各 5,579 B / 2,011 Token，输出字节一致。耗时依次为 16.913、2.779、2.834、17.723 秒。同机两次均值减少约 84%，未外推其他板型。
- [日常 CLI](../output/development/contacts/original/compact/cost.json)单次 919 B / 298 Token 输入，2,139 B / 713 Token 输出。上一阶段仅有连通证据时，同输入返回 1,966 B / 642 Token。[MCP 初次请求](../output/development/contacts/original/compact/mcp.json)单次 1,031 B / 331 Token 输入，2,757 B / 935 Token 输出，11.598 秒。另用三次调用检查越界拒绝、收据和 BOM。详细冷算每次 933 B / 302 Token 输入，11,413 和 11,411 B 输出，各 4,551 Token。独立原题分级约 29 秒，包含 CAM 重建与反例。另算场解约 46 秒。未计外部推理费用，早期单步诊断未测数值留空。
- 同程序三次原题收据和所有条目摘要一致。单独经 JSON 重开时，差分上限从 `100*1.1` 的浮点结果收紧至 110.0，差一个可表示间隔。重放仅允许该方向的一步收紧，记录实际值，所有链路结果、铜版和压力数据仍须相同。保留超限、断地、断电源、去耦错配、丢失阻断、移位探针以及混用铜版等反例。
- 相对 `93e2f9f8`，通用 Rust 含测试 +420/−41 行，工程包接入 +31/−1 行，DDR 族 +189/−21 行，Python 复核与重放 +1,097/−41 行。Rust 814 项通过，1 项历史消融依赖额外数据仍忽略。分级测试 30 项通过。复验三份历史总线记录及 v0.71 的 BGA 和综合板，维持原结果。

## 复现

在项目根目录和既有 Windows 验收环境执行。第一条只读验证归档。带 `--capture` 的命令在空目录重新运行，使用开发版程序，历史版本的对照需另传 `--compare`，并且旧程序必须支持同一压力输入。新构建的 SHA-256 单独记录。

```powershell
$env:PYTHONPATH = "build/gerberparser;build/em19/independent;experiments"
$env:OPENBLAS_NUM_THREADS = "1"
$env:OMP_NUM_THREADS = "1"
python -B experiments/ddr_contacts.py output/development/contacts

$env:CARGO_PROFILE_RELEASE_LTO = "false"
$env:CARGO_PROFILE_RELEASE_CODEGEN_UNITS = "64"
$env:CARGO_PROFILE_RELEASE_INCREMENTAL = "true"
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL = "2"
cargo build --locked --offline --release --jobs 4 --target-dir target/composition
python -B experiments/ddr_contacts.py build/contact-replay --capture target/composition/release/aieda.exe
python -B experiments/general_fab_061.py build/contact-replay/triple/initial/package build/triple-check.json --stitch-base build/contact-replay/original/cold/initial/package
```

## 迁移前的可比性

本节记录一次 Windows 候选验收失败及修复。开发程序 `b32e77d7` 在73 例矩阵的[一个分布式扇出案例](../output/development/transfer-prefix/request.json)触发原迁移验证器第 47 行。该例只比较平面迁移，未开启时序重调。出现差异时，总线增广已到第 18 轮。几何算法发现受阻的回接目标被包围，提前停止了 BA2 修复中的 GND 搜索。该轮实际展开从 210,008 变为 204,060，迁移阶段不再具有相同的出发点。

现在仅在显式允许重调、允许迁移、指定控制层且受保护网络全部连通时跳过这类已证实无效的搜索。没有修改比较脚本和预算。[原始数据及程序摘要](../output/development/transfer-prefix/report.json)保留两个程序的结果。

|模式|前置轮次一致|连通|展开|
|---|---:|---:|---:|
|[不开迁移](../output/development/transfer-prefix/baseline.json)|18/18|99/110|894,931|
|[原失败](../output/development/transfer-prefix/failed.json)|17/18|100/110|903,602|
|[修复后](../output/development/transfer-prefix/fixed.json)|18/18|100/110|909,550|

修复后[定向复验](../output/development/transfer-prefix/targeted.json)由 `271f904e` 完成，只增加一轮、14,619 次展开，新增 CKE。与失败记录比较，最终走线和 10 个未连网络相同。三种费用及结果篡改、三种铜图错误和六种非法输入都被检出。单次求解计 8.315 秒，CPU 正并发执行其他验证。上限 1,500,000，原始验证器未记录传输字节和 Token。通用总线实现 +7/−4 行，测试 +21/−4 行，板型专用改动 0。

这是受控搜索实验。公开第 11 题使用重调模式，另做两次冷算，仍为 110/110 且 41 份文件均与上方开发归档一致。独立判级保持 L2，L3、L4 未通过。原 [v0.52 迁移实验](ddr-transfer-052.md)和公开题历史保持不变。

```powershell
@'
import sys
sys.path.insert(0, "experiments")
from pathlib import Path
from common_024 import read, sha
from ddr_transfer_052 import audit, tamper
p = Path("output/development/transfer-prefix")
r = read(p / "report.json")
assert all(sha(p / k) == v for k, v in r["sha256"].items())
assert sha(Path("experiments/ddr_transfer_052.py")) == r["comparison_script"]
a, b, c = [read(p / (k + ".json")) for k in ("baseline", "failed", "fixed")]
try:
    audit(a, b)
except AssertionError:
    pass
else:
    raise AssertionError("prior regression disappeared")
assert audit(a, c) == r["transfer"]
assert tamper(a, c) == ["charges", "duplicate", "gain"]
assert b["routes"] == c["routes"] and b["open"] == c["open"]
assert c["diagnostic"]["rounds"][:-1] == a["diagnostic"]["rounds"]
print(c["connected"], c["nets"], c["expanded"] - a["expanded"])
'@ | python -B -
```

装有历史程序和原有测试依赖时，可在独立目录用 `experiments/ddr_transfer_052.py --baseline <增广矩阵目录> --exe <待测程序> --out <新目录> --names distributed-73-0` 从冻结的增广结果复算。完整验收仍需覆盖整个矩阵。
